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


# Mode-specific versions of a map are the same place: "Thunderhead Assault" and
# "Deadlock Sentry Defense" count as Thunderhead and Deadlock.
MAP_VARIANT_SUFFIXES = (" assault", " sentry defense")


def base_map(name):
    """'Thunderhead Assault' -> 'Thunderhead'; other names unchanged."""
    n = (name or "").strip()
    for suf in MAP_VARIANT_SUFFIXES:
        if n.lower().endswith(suf) and len(n) > len(suf):
            return n[:-len(suf)].strip()
    return n


def assault_mode(variant, playlist=None):
    """'Assault: Multibomb' / 'Assault: Single Bomb' / 'Assault: Neutral Bomb' for the Assault
    games Halo files as "Minigame" (same names as the records), else None."""
    import records_updater
    return records_updater.assault_mode(variant, playlist)


def game_names(m, mode, cat, playlist, variant):
    """(map, mode) as the catalog shows them: base map, and Assault by its real name."""
    if (cat or "").upper().endswith("MINIGAME"):
        mode = assault_mode(variant, playlist) or mode
    return base_map(m), mode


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
                "kind": RECORD_KINDS.get(kind, kind), "size": RECORD_SIZE.get(kind),
                "mode": r.get("mode"), "map": r.get("map"),
                "tier": r.get("tier"), "result": r.get("result"), "date": r.get("date"),
                "link": r.get("link") or ""})
    return out


def _img(k, art, suffix):
    return f"/maps/img/{urllib.parse.quote(k + suffix, safe='')}.webp?v={art.get('version') or 0}"


SIZES = ("4v4", "8v8", "12v12", "other")
FOUR_WORDS = ("quick play", "arena", "team slayer", "team snipers", "team swat", "4v4")
RECORD_SIZE = {"btb": "12v12", "heavies": "12v12", "squad": "8v8"}
OTHER_WORDS = ("ffa", "free for all", "doubles", "2v2", "infection", "firefight", "gruntpocalypse",
               "husky raid", "minigame")


def team_size(playlist=None, variant=None, biggest=None, teams=None, rivals_saved=False,
              category=None):
    """'12v12', '8v8', '4v4' or 'other' for a game. The playlist (or variant) says it when it can
    ('Big Team', 'Heavies' -> 12v12, 'Squad Battle' -> 8v8, 'Quick Play', 'Arena' -> 4v4; FFA, Doubles, Infection... ->
    other); otherwise the roster does (members + rivals): the biggest of two teams, with a little
    room for players joining in progress (3-5 -> 4v4, 6-10 -> 8v8, 11+ -> 12v12). Without a
    roster: 4v4 for a matchmade playlist, other for a custom game."""
    if variant and assault_mode(variant, playlist):
        category = None                  # Assault is a team mode, not an "other" minigame
    words = f"{playlist or ''} {variant or ''} {category or ''}".lower().replace("_", " ")
    if any(w in words for w in OTHER_WORDS):
        return "other"
    if any(w in words for w in ("big team", "btb", "heav")):
        return "12v12"
    if "squad" in words:
        return "8v8"
    if any(w in words for w in FOUR_WORDS):
        return "4v4"
    if not rivals_saved or not biggest or not teams:
        return "4v4" if playlist else "other"         # matchmade playlists are mostly 4v4
    if teams != 2:
        return "other"
    if biggest >= 11:
        return "12v12"
    if biggest >= 6:
        return "8v8"
    if biggest >= 3:
        return "4v4"
    return "other"


def _pair(acc, games, wins, losses, ties, last, cat):
    acc["games"] = acc.get("games", 0) + games
    acc["wins"] = acc.get("wins", 0) + wins
    acc["losses"] = acc.get("losses", 0) + losses
    acc["ties"] = acc.get("ties", 0) + ties
    acc["last"] = max(x for x in (acc.get("last"), _iso(last)) if x) if (acc.get("last") or last) else None
    acc["category"] = acc.get("category") or cat


def build(rows, art=None, records=None, media_items=None, item=None):
    """The catalog JSON from db.catalog_rows() (pure: tested without a database).
    art: db.map_art_index(); records: {kind: [sheet rows]}; media_items: {id: db item dict};
    item: the gallery's JSON maker (clips.item).
    Every map and mode carries its totals plus "sizes": the same numbers (modes / maps, Trees)
    for each team size it was played in (team_size), so the page can filter by 4v4 / 8v8 / 12v12."""
    art = art or {}
    recs = _records(records)
    media_items = media_items or {}
    scopes = ("all",) + SIZES
    maps = {sc: {} for sc in scopes}
    modes = {sc: {} for sc in scopes}
    pairs = {sc: defaultdict(lambda: defaultdict(dict)) for sc in scopes}   # map -> mode -> n
    for (m, mode, cat, playlist, variant, biggest, teams, saved,
         games, wins, losses, ties, nights, first, last, secs) in rows["games"]:
        size = team_size(playlist, variant, biggest, teams, saved, cat)
        m, mode = game_names(m, mode, cat, playlist, variant)
        for sc in ("all", size):
            for table, name in ((maps[sc], m), (modes[sc], mode)):
                acc = table.setdefault(name, _blank(name))
                _add(acc, games, wins, losses, ties, first, last, secs)
                acc["nights"] += nights   # can count a night twice; compute() sets the exact one
            modes[sc][mode]["category"] = modes[sc][mode].get("category") or cat
            _pair(pairs[sc][m][mode], games, wins, losses, ties, last, cat)

    trees_by = {sc: {"map": defaultdict(list), "mode": defaultdict(list)} for sc in scopes}
    for (m, mode, cat, playlist, variant, biggest, teams, saved,
         gt, pic, games, wins, kills, deaths, assists) in rows["trees"]:
        size = team_size(playlist, variant, biggest, teams, saved, cat)
        m, mode = game_names(m, mode, cat, playlist, variant)
        for sc in ("all", size):
            trees_by[sc]["map"][m].append((gt, pic, games, wins, kills, deaths, assists))
            trees_by[sc]["mode"][mode].append((gt, pic, games, wins, kills, deaths, assists))

    media_by_map = defaultdict(list)
    for m, mid in rows.get("media", []):
        media_by_map[key(base_map(m))].append(mid)

    def media_for(ids):
        out = []
        for i in ids:
            if i in media_items and item:
                out.append(item(media_items[i]))
            if len(out) >= MEDIA_PER_ITEM:
                break
        return out

    def map_view(sc, name):
        p = pairs[sc][name]
        return _finish({**maps[sc][name], "trees": _trees(trees_by[sc]["map"][name]),
                        "modes": sorted(({"mode": md, **v, "win_pct": _pct(v["wins"], v["games"])}
                                         for md, v in p.items()),
                                        key=lambda x: (-x["games"], x["mode"]))})

    def mode_view(sc, name):
        on = [{"map": m, **pairs[sc][m][name],
               "win_pct": _pct(pairs[sc][m][name]["wins"], pairs[sc][m][name]["games"])}
              for m in pairs[sc] if name in pairs[sc][m]]
        return _finish({**modes[sc][name], "trees": _trees(trees_by[sc]["mode"][name]),
                        "maps": sorted(on, key=lambda x: (-x["games"], x["map"]))})

    def sizes(view, table, name):
        out = {sc: view(sc, name) for sc in SIZES if name in table[sc]}
        for v in out.values():
            v.pop("name", None)
            v.pop("nights", None)          # not exact per size
        return out

    out_maps = []
    for name in maps["all"]:
        k = key(name)
        a = art.get(k) or {}
        by_size = sizes(map_view, maps, name)
        out_maps.append({
            **map_view("all", name), "key": k, "slug": slug(name),
            "image": _img(k, a, "") if a.get("has_image") else None,
            "thumb": _img(k, a, "-thumb") if a.get("has_image") else None,
            "official_name": a.get("public_name"), "description": a.get("description"),
            "sizes": by_size, "size_list": list(by_size),
            "records": [r for (mk, _), rs in recs.items() if mk == k for r in rs],
            "media_count": len(media_by_map[k]), "media": media_for(media_by_map[k]),
        })

    out_modes = []
    for name in modes["all"]:
        k = key(name)
        by_size = sizes(mode_view, modes, name)
        out_modes.append({
            **mode_view("all", name), "key": k, "slug": slug(name),
            "sizes": by_size, "size_list": list(by_size),
            "records": [r for (_, dk), rs in recs.items() if dk == k for r in rs],
        })

    by_games = lambda x: (-x["games"], x["name"].lower())
    return {
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "maps": sorted(out_maps, key=by_games),
        "modes": sorted(out_modes, key=by_games),
        "totals": {"maps": len(out_maps), "modes": len(out_modes),
                   "games": sum(m["games"] for m in out_maps),
                   "with_art": sum(1 for m in out_maps if m["image"]),
                   "sizes": {sc: sum(m["sizes"][sc]["games"] for m in out_maps if sc in m["sizes"])
                             for sc in SIZES}},
        "sizes": list(SIZES),
        "min_tree_games": MIN_TREE_GAMES,
    }


def night_counts():
    """{("map"|"mode", name): distinct nights} straight from the database, with the same names
    as the catalog (game_names)."""
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ng.map, ng.mode, m.mode_category, m.playlist_name, m.variant_name, "
            "ng.night_date FROM night_games ng JOIN matches m ON m.match_id = ng.match_id "
            "WHERE ng.map IS NOT NULL AND ng.mode IS NOT NULL").fetchall()
    return nights_by_name(rows)


def nights_by_name(rows):
    """[(map, mode, category, playlist, variant, night_date)] -> {("map"|"mode", name): n}."""
    seen = defaultdict(set)
    for m, mode, cat, playlist, variant, night in rows:
        m, mode = game_names(m, mode, cat, playlist, variant)
        seen[("map", m)].add(night)
        seen[("mode", mode)].add(night)
    return {k: len(v) for k, v in seen.items()}


def empty():
    """The catalog without a database (the Records tab still works)."""
    return {"updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "maps": [], "modes": [],
            "totals": {"maps": 0, "modes": 0, "games": 0, "with_art": 0,
                       "sizes": {sc: 0 for sc in SIZES}},
            "sizes": list(SIZES), "min_tree_games": MIN_TREE_GAMES, "unavailable": True}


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
        by_map[key(base_map(m))].append(mid)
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
