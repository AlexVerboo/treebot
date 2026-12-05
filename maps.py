"""
Maps & Modes (TreeBot v2.0): a catalog of every map and mode the group has played together.

One page, two tabs (/maps and /modes, same template). Everything is counted from the group
games (night_games: the nights' games with 2+ members on the same team), so it matches the
calendar and the recaps:
  - maps: a card per map with its picture, games, record and last night; tap it for the
    modes played there, the Trees who play it the most and best (K/D, MIN_TREE_GAMES+ games),
    the records of the Google Sheet and the clips / captures of TreesTV recorded on it;
  - modes: the same per mode, with a drawn icon per mode and its maps.

Pictures (fetch_art): the ingestion asks Halo for the metadata of the most played version of
each map without one (discovery_ugc.get_map: official name, description and the files of the
map) and keeps its hero picture as two small WebP images in the map_art table (migration 019),
served by /maps/img/<key>.webp. Maps without a picture (or before the first run) get a drawn
"tactical map" in the browser: same seed, same drawing, every time.

    python maps.py --preview           # prints the catalog (needs DATABASE_URL)
"""

import argparse
import io
import os
import sys
import threading
import time
import urllib.parse
from collections import defaultdict

import db

CACHE_TTL = 600                 # the data only changes after an ingestion
MIN_TREE_GAMES = 5              # games on a map / mode to be in its "best K/D" list
TOP_TREES = 5
MEDIA_PER_ITEM = 6
RECORD_KINDS = {"btb": "Big Team", "squad": "Squad Battle", "heavies": "Heavies"}
ART_LIMIT = int(os.getenv("MAP_ART_LIMIT", "60"))   # maps looked up per ingestion
IMAGE_BOX = (1280, 720)
THUMB_BOX = (480, 270)
IMAGE_HOSTS = (".halowaypoint.com", ".svc.halowaypoint.com")
PREFERRED = ("hero", "screenshot1", "thumbnail", "screenshot")   # picture names, best first
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def log(msg):
    print(msg, flush=True)


def key(name):
    """Map / mode key like the search and the calendar filters: 'Live Fire' -> 'livefire'."""
    return "".join((name or "").lower().split())


def slug(name):
    """URL fragment: 'Live Fire' -> 'live-fire'."""
    out = "".join(c if c.isalnum() else "-" for c in (name or "").lower())
    return "-".join(p for p in out.split("-") if p)


# ==============================
# Pictures from the Halo map metadata
# ==============================
def pick_image(paths):
    """The best picture among the map's files ('images/hero.jpg' first), or None."""
    pics = [p for p in paths or () if p.lower().endswith(IMAGE_EXT)]
    for word in PREFERRED:
        for p in pics:
            if word in p.lower().rsplit("/", 1)[-1]:
                return p
    return pics[0] if pics else None


def image_url(prefix, path):
    """Full URL of a file of the map, only on Halo's own hosts (the session carries the token)."""
    if not prefix or not path:
        return None
    url = urllib.parse.urljoin(prefix if prefix.endswith("/") else prefix + "/", path)
    host = urllib.parse.urlsplit(url).hostname or ""
    if urllib.parse.urlsplit(url).scheme != "https" or not host.endswith(IMAGE_HOSTS):
        return None
    return url


def to_webp(data):
    """(image, thumb, width, height): the picture as WebP, at most IMAGE_BOX and THUMB_BOX."""
    from PIL import Image, ImageOps
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    out = []
    for box, quality in ((IMAGE_BOX, 78), (THUMB_BOX, 72)):
        copy = img.copy()
        copy.thumbnail(box, Image.LANCZOS)
        buf = io.BytesIO()
        copy.save(buf, "WEBP", quality=quality, method=5)
        out.append((buf.getvalue(), copy.size))
    (big, size), (small, _) = out
    return big, small, size[0], size[1]


def _attr(obj, *names):
    for n in names:
        obj = getattr(obj, n, None) if not isinstance(obj, dict) else obj.get(n)
        if obj is None:
            return None
    return obj


async def _download(session, url):
    resp = await session.get(url, headers={"Accept": "image/*"})
    try:
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status}")
        return await resp.read()
    finally:
        resp.release()


async def fetch_art(client, session=None, limit=ART_LIMIT):
    """Looks up the maps still without a picture and stores what Halo has. Returns how many
    pictures were saved. Never raises: the catalog draws its own art without them."""
    try:
        targets = db.map_art_targets(limit=limit)
    except Exception as e:                       # before migration 019
        log(f"Map art: skipped ({e!r})")
        return 0
    if not targets:
        return 0
    session = session or getattr(client.discovery_ugc, "_session", None)
    saved = 0
    for t in targets:
        base = {"key": t["key"], "name": t["name"], "asset_id": t["asset_id"],
                "version_id": t["version_id"]}
        try:
            meta = await (await client.discovery_ugc.get_map(t["asset_id"], t["version_id"])).parse()
            info = {"public_name": _attr(meta, "public_name"),
                    "description": (_attr(meta, "description") or "").strip() or None}
            prefix = _attr(meta, "files", "prefix")
            path = pick_image(_attr(meta, "files", "file_relative_paths") or ())
            url = image_url(prefix, path)
            if not url or session is None:
                db.save_map_art(**base, **info, error="no picture", give_up=True)
                log(f"Map art: {t['name']} has no picture")
                continue
            image, thumb, w, h = to_webp(await _download(session, url))
            db.save_map_art(**base, **info, image=image, thumb=thumb, width=w, height=h,
                            source_url=url)
            saved += 1
            log(f"Map art: {t['name']} ({len(image) // 1024} KB)")
        except Exception as e:
            log(f"Map art: {t['name']} failed: {e!r}")
            try:
                db.save_map_art(**base, error=repr(e)[:300])
            except Exception:
                pass
    if saved:
        clear_cache()
    return saved


# ==============================
# The catalog
# ==============================
def _pct(wins, games):
    return round(100 * wins / games) if games else None


def _kd(kills, deaths):
    return round(kills / deaths, 2) if deaths else float(kills)


def _iso(d):
    return d.isoformat() if hasattr(d, "isoformat") else d


def _blank(name):
    return {"name": name, "games": 0, "wins": 0, "losses": 0, "ties": 0, "nights": 0,
            "first": None, "last": None, "seconds": 0}


def _add(acc, games, wins, losses, ties, first, last, seconds):
    acc["games"] += games
    acc["wins"] += wins
    acc["losses"] += losses
    acc["ties"] += ties
    acc["seconds"] += int(seconds or 0)
    acc["first"] = min(x for x in (acc["first"], first) if x) if (acc["first"] or first) else None
    acc["last"] = max(x for x in (acc["last"], last) if x) if (acc["last"] or last) else None


def _trees(rows):
    """[(gamertag, gamerpic, games, wins, kills, deaths, assists)] of one map or mode ->
    {"regulars": most games, "best": best K/D with MIN_TREE_GAMES+ games}."""
    per = {}
    for gt, pic, games, wins, kills, deaths, assists in rows:
        p = per.setdefault(gt, {"gamertag": gt, "gamerpic": pic or "", "games": 0, "wins": 0,
                                "kills": 0, "deaths": 0, "assists": 0})
        p["games"] += games
        p["wins"] += wins
        p["kills"] += kills
        p["deaths"] += deaths
        p["assists"] += assists
    people = list(per.values())
    for p in people:
        p["kd"] = _kd(p["kills"], p["deaths"])
        p["win_pct"] = _pct(p["wins"], p["games"])
    regulars = sorted(people, key=lambda p: (-p["games"], p["gamertag"].lower()))[:TOP_TREES]
    best = sorted((p for p in people if p["games"] >= MIN_TREE_GAMES),
                  key=lambda p: (-p["kd"], -p["games"], p["gamertag"].lower()))[:TOP_TREES]
    return {"regulars": regulars, "best": best}


def _finish(acc):
    acc["win_pct"] = _pct(acc["wins"], acc["games"])
    acc["hours"] = round(acc["seconds"] / 3600, 1)
    acc["first"], acc["last"] = _iso(acc["first"]), _iso(acc["last"])
    acc.pop("seconds", None)
    return acc


def _records(sheet_records):
    """{(map key, mode key): [{kind, tier, value, date, match}]} from the sheet's records."""
    out = defaultdict(list)
    for kind, rows in (sheet_records or {}).items():
        for r in rows or []:
            if not isinstance(r, dict) or not r.get("map"):
                continue
            mode = r.get("mode") or ""
            mode = "capture the flag" if mode.strip().lower() == "ctf" else mode
            out[(key(r["map"]), key(mode))].append({
                "kind": RECORD_KINDS.get(kind, kind), "mode": r.get("mode"), "map": r.get("map"),
                "tier": r.get("tier"), "result": r.get("result"), "date": r.get("date"),
                "link": r.get("link") or ""})
    return out


def _img(k, art, suffix):
    return f"/maps/img/{urllib.parse.quote(k + suffix, safe='')}.webp?v={art.get('version') or 0}"


def build(rows, art=None, records=None, media_items=None, item=None):
    """The catalog JSON from db.catalog_rows() (pure: tested without a database).
    art: db.map_art_index(); records: {kind: [sheet rows]}; media_items: {id: db item dict};
    item: the gallery's JSON maker (clips.item)."""
    art = art or {}
    recs = _records(records)
    media_items = media_items or {}
    maps, modes = {}, {}
    pairs = defaultdict(lambda: defaultdict(dict))          # map -> mode -> numbers
    for (m, mode, cat, games, wins, losses, ties, nights, first, last, secs) in rows["games"]:
        for table, name in ((maps, m), (modes, mode)):
            acc = table.setdefault(name, _blank(name))
            _add(acc, games, wins, losses, ties, first, last, secs)
            acc.setdefault("_nights", 0)
            acc["_nights"] += nights      # can count a night twice; compute() sets the exact one
        modes[mode]["category"] = modes[mode].get("category") or cat
        pairs[m][mode] = {"games": games, "wins": wins, "losses": losses, "ties": ties,
                          "last": _iso(last), "category": cat}

    trees_by = {"map": defaultdict(list), "mode": defaultdict(list)}
    for (m, mode, gt, pic, games, wins, kills, deaths, assists) in rows["trees"]:
        trees_by["map"][m].append((gt, pic, games, wins, kills, deaths, assists))
        trees_by["mode"][mode].append((gt, pic, games, wins, kills, deaths, assists))

    media_by_map = defaultdict(list)
    for m, mid in rows.get("media", []):
        media_by_map[key(m)].append(mid)

    def media_for(ids):
        out = []
        for i in ids:
            if i in media_items and item:
                out.append(item(media_items[i]))
            if len(out) >= MEDIA_PER_ITEM:
                break
        return out

    out_maps = []
    for name, acc in maps.items():
        k = key(name)
        a = art.get(k) or {}
        breakdown = sorted(({"mode": md, **v, "win_pct": _pct(v["wins"], v["games"])}
                            for md, v in pairs[name].items()),
                           key=lambda x: (-x["games"], x["mode"]))
        acc["nights"] = acc.pop("_nights")
        out_maps.append(_finish({
            **acc, "key": k, "slug": slug(name),
            "image": _img(k, a, "") if a.get("has_image") else None,
            "thumb": _img(k, a, "-thumb") if a.get("has_image") else None,
            "official_name": a.get("public_name"), "description": a.get("description"),
            "modes": breakdown, "trees": _trees(trees_by["map"][name]),
            "records": [r for (mk, _), rs in recs.items() if mk == k for r in rs],
            "media_count": len(media_by_map[k]), "media": media_for(media_by_map[k]),
        }))

    out_modes = []
    mode_media = defaultdict(list)
    for m, mode_rows in pairs.items():
        for md in mode_rows:
            mode_media[md].extend(media_by_map[key(m)])
    for name, acc in modes.items():
        k = key(name)
        on_maps = sorted(({"map": m, **pairs[m][name], "win_pct": _pct(pairs[m][name]["wins"],
                                                                      pairs[m][name]["games"])}
                          for m in pairs if name in pairs[m]),
                         key=lambda x: (-x["games"], x["map"]))
        acc["nights"] = acc.pop("_nights")
        out_modes.append(_finish({
            **acc, "key": k, "slug": slug(name), "maps": on_maps,
            "trees": _trees(trees_by["mode"][name]),
            "records": [r for (_, dk), rs in recs.items() if dk == k for r in rs],
        }))

    by_games = lambda x: (-x["games"], x["name"].lower())
    return {
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "maps": sorted(out_maps, key=by_games),
        "modes": sorted(out_modes, key=by_games),
        "totals": {"maps": len(out_maps), "modes": len(out_modes),
                   "games": sum(m["games"] for m in out_maps),
                   "with_art": sum(1 for m in out_maps if m["image"])},
        "min_tree_games": MIN_TREE_GAMES,
    }


def night_counts():
    """{("map"|"mode", name): distinct nights} straight from the database."""
    with db.connection() as conn:
        out = {}
        for col in ("map", "mode"):
            for name, n in conn.execute(
                    f"SELECT {col}, count(DISTINCT night_date) FROM night_games "
                    f"WHERE {col} IS NOT NULL GROUP BY {col}").fetchall():
                out[(col, name)] = n
    return out


_cache = {}
_lock = threading.Lock()


def clear_cache():
    with _lock:
        _cache.clear()


def _sheet_records():
    try:
        import sheets
        return {kind: sheets.get_records(kind) for kind in sheets.RECORD_SHEETS}
    except Exception as e:
        log(f"Catalog: records unavailable ({e!r})")
        return {}


def compute():
    import clips
    rows = db.catalog_rows()
    try:
        art = db.map_art_index()
    except Exception as e:                       # before migration 019
        log(f"Catalog: no map art ({e!r})")
        art = {}
    by_map = defaultdict(list)
    for m, mid in rows["media"]:
        by_map[key(m)].append(mid)
    wanted = {i for ids in by_map.values() for i in ids[:MEDIA_PER_ITEM]}
    try:
        items = {it["id"]: it for it in db.media_by_ids(wanted)}
    except Exception as e:
        log(f"Catalog: no media ({e!r})")
        items = {}
    data = build(rows, art, _sheet_records(), items, clips.item)
    counts = night_counts()
    for col, table in (("map", data["maps"]), ("mode", data["modes"])):
        for it in table:
            it["nights"] = counts.get((col, it["name"]), it["nights"])
    return data


def page_data():
    """(json, status) for /maps, /modes and /api/maps; cached CACHE_TTL seconds."""
    if not db.enabled():
        return None, 503
    with _lock:
        hit = _cache.get("page")
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1], 200
    try:
        data = compute()
    except Exception as e:
        log(f"Catalog failed: {e!r}")
        return None, 503
    with _lock:
        _cache["page"] = (time.time(), data)
    return data, 200


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--preview", action="store_true", help="print the catalog")
    args = p.parse_args(argv)
    data, status = page_data()
    if data is None:
        print(f"Catalog unavailable ({status})")
        return 1
    for m in data["maps"]:
        print(f"{m['name']:<22} {m['games']:>4} games  {m['wins']}-{m['losses']}-{m['ties']}"
              f"  {'picture' if m['image'] else 'drawn'}")
    print()
    for m in data["modes"]:
        print(f"{m['name']:<22} {m['games']:>4} games  {m['wins']}-{m['losses']}-{m['ties']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
