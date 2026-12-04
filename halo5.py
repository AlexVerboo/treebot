"""
Halo 5: Guardians archive (/halo5): where Trees in Space began.

Halo 5 is frozen, so the data is filled once by hand and the page only reads a snapshot:

    python halo5.py sync                 # service records + Spartan/emblem images (~3 min)
    python halo5.py history --minutes 100   # Trees' match histories, resumable (~2 h in total)
    python halo5.py snapshot             # rebuild site_snapshots['halo5'] (both steps do it too)

Database workflow tasks: halo5-sync, halo5-history. Key: HALO5_API_KEY (see halo5_probe.py;
never logged). Rate limit, backoff and the API host also come from halo5_probe.Halo5.

Names (weapons, medals, maps, modes) come from halo5_names.json: the official Metadata API
answers 401 (on Halo's side, even from the developer portal), and Halo 5 never changes.
The history only gives the day of each match (no time), so "Tree since" is a date.
"""

import argparse
import datetime as dt
import json
import os
import sys
import threading
import time
from collections import Counter
from urllib.parse import quote

import requests

import db
from halo5_probe import Halo5, KEY_VARS, PAGE, batches, h5_gamertag, mode_summary

SNAPSHOT_KEY = "halo5"
CACHE_TTL = 600
_cache = {}
_lock = threading.Lock()
_names = None
FAME_MIN_GAMES = 100     # K/D and win-rate superlatives need a real sample


def log(msg):
    print(f"[{dt.datetime.now(dt.timezone.utc):%H:%M:%S}] {msg}", flush=True)


def names():
    global _names
    if _names is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "halo5_names.json")
        with open(path, encoding="utf-8") as f:
            _names = json.load(f)
    return _names


def clear_cache():
    with _lock:
        _cache.clear()


# ==============================
# Sync: service records + images
# ==============================
def fetch_png(api, gamertag, kind):
    """PNG bytes of the Spartan render or emblem, or None. The API answers 302 to the image
    host; the image request carries no key."""
    params = {"size": 256, "crop": "full"} if kind == "spartan" else {"size": 128}
    r = api.get(f"/profile/h5/profiles/{quote(gamertag)}/{kind}", params, redirects=False)
    loc = r.headers.get("Location")
    if r.status_code not in (301, 302, 303, 307) or not loc:
        return None
    img = requests.get(loc, timeout=30)
    if img.status_code != 200 or not img.headers.get("Content-Type", "").startswith("image/"):
        return None
    return img.content


def sync(api, members, images=True):
    """members: [(xuid, gamertag)]. Returns (found, missing gamertags)."""
    by_q = {h5_gamertag(gt).lower(): (x, gt) for x, gt in members}
    queries = [h5_gamertag(gt) for _, gt in members if h5_gamertag(gt)]
    records = {}
    for mode, key in (("arena", "ArenaStats"), ("warzone", "WarzoneStat")):
        for chunk in batches(queries):
            data = api.json(f"/stats/h5/servicerecords/{mode}", {"players": ",".join(chunk)})
            for e in data.get("Results") or []:
                if e.get("ResultCode") != 0 or not e.get("Result"):
                    continue
                q = str(e.get("Id") or "").lower()
                res = e["Result"]
                rec = records.setdefault(q, {"gamertag": (res.get("PlayerId") or {}).get("Gamertag")})
                rec["sr"] = res.get("SpartanRank")
                rec[mode] = mode_summary(res.get(key), top_medals=3)
    found, missing = [], []
    for q, (xuid, gt) in by_q.items():
        rec = records.get(q)
        if not rec:
            missing.append(gt)
            continue
        h5gt = rec.get("gamertag") or h5_gamertag(gt)
        spartan = emblem = None
        if images:
            try:
                spartan, emblem = fetch_png(api, h5gt, "spartan"), fetch_png(api, h5gt, "emblem")
            except Exception as e:
                log(f"  images {h5gt}: {type(e).__name__}")
        db.h5_save_player(xuid, h5gt, rec.get("sr"), rec.get("arena"), rec.get("warzone"),
                          spartan, emblem)
        found.append(gt)
        log(f"  {h5gt}: SR {rec.get('sr')}, images {'ok' if spartan and emblem else 'partial'}")
    return found, missing


# ==============================
# History: every Tree's matches (id, day, map, mode, result), resumable
# ==============================
def page_rows(results):
    """History page -> [(match_id, day, map_id, map_variant_id, mode_id, result)]."""
    rows = []
    for m in results:
        mid = (m.get("Id") or {}).get("MatchId")
        raw = (m.get("MatchCompletedDate") or {}).get("ISO8601Date") or ""
        try:
            day = dt.datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
        except ValueError:
            continue
        if not mid:
            continue
        me = (m.get("Players") or [{}])[0]
        rows.append((mid, day, m.get("MapId"), (m.get("MapVariant") or {}).get("ResourceId"),
                     m.get("GameBaseVariantId"), me.get("Result")))
    return rows


def history(api, members, minutes=100, clock=time.monotonic):
    """Pages each Tree's history from where it stopped, until done or out of time.
    Returns {"pages", "matches", "done", "left", "errors"}."""
    deadline = clock() + minutes * 60
    state = db.h5_scan_state([x for x, _ in members])
    out = {"pages": 0, "matches": 0, "done": 0, "left": 0, "errors": []}
    for xuid, gt in members:
        start, done = state.get(xuid, (0, False))
        if done:
            out["done"] += 1
            continue
        g = h5_gamertag(gt)
        log(f"{g}: from match {start}")
        try:
            while clock() < deadline:
                r = api.get(f"/stats/h5/players/{quote(g)}/matches", {"start": start, "count": PAGE})
                if r.status_code == 404:      # no Halo 5 history under this gamertag
                    db.h5_save_page(xuid, [], start, True)
                    log(f"  {g}: no Halo 5 history (404)")
                    break
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                results = r.json().get("Results") or []
                rows = page_rows(results)
                start += len(results)
                finished = len(results) < PAGE
                db.h5_save_page(xuid, rows, start, finished)
                out["pages"] += 1
                out["matches"] += len(rows)
                if finished:
                    log(f"  {g}: done, {start} matches")
                    break
            else:
                out["left"] += 1
                log(f"  {g}: out of time at match {start}; the next run carries on")
                continue
            out["done"] += 1
        except Exception as e:
            out["left"] += 1
            out["errors"].append(f"{g}: {e}")
            log(f"  {g}: {e}")
    return out


# ==============================
# Snapshot: everything the page shows
# ==============================
def _name(kind, ident, default=None):
    return names().get(kind, {}).get(str(ident or ""), default)


def _total(rec, key):
    return sum(((rec.get(m) or {}).get(key) or 0) for m in ("arena", "warzone"))


def build(raw):
    """raw: db.h5_archive() -> the page JSON (pure, tested without a database)."""
    since = {int(x): (d, n) for x, d, n in raw["since"]}
    tree = {int(r[0]): tuple(r[1:]) + (None,) * (4 - len(r)) for r in raw.get("tree") or []}
    trees = []
    for xuid, gt, h5gt, sr, arena, warzone, has_sp, has_em in raw["trees"]:
        arena, warzone = arena or {}, warzone or {}
        rec = {"arena": arena, "warzone": warzone}
        weapon = (arena.get("top_weapon") or {})
        medal = (arena.get("top_medals") or [{}])[0] if arena.get("top_medals") else {}
        day, together = since.get(int(xuid), (None, 0))
        tree_day, tree_era, tree_src = tree.get(int(xuid), (None, None, None))
        games = _total(rec, "games")
        kills, deaths = arena.get("kills") or 0, arena.get("deaths") or 0
        trees.append({
            "gamertag": gt, "h5_gamertag": h5gt, "spartan_rank": sr,
            "games": games, "wins": _total(rec, "wins"),
            "win_pct": arena.get("win_pct") or 0.0,
            "kd": round(kills / deaths, 2) if deaths else float(kills),
            "hours": round(_total(rec, "hours")), "kills": _total(rec, "kills"),
            "arena_games": arena.get("games") or 0, "warzone_hours": round(warzone.get("hours") or 0),
            "weapon": _name("weapons", weapon.get("id"), "—"),
            "medal": _name("medals", medal.get("id"), "—"),
            "since": day.isoformat() if day else None, "games_together": together,
            # when they joined (tree_since.py) vs. "since" = their first Halo 5 game with a Tree
            "tree_since": tree_day.isoformat() if tree_day else None, "tree_era": tree_era,
            "tree_since_manual": tree_src == "manual",
            "spartan": f"/halo5/img/{xuid}/spartan.png" if has_sp else None,
            "emblem": f"/halo5/img/{xuid}/emblem.png" if has_em else None,
            "player_url": "/player/" + quote(gt),
        })
    trees.sort(key=lambda t: (-t["hours"], t["gamertag"].lower()))

    maps = Counter()
    for variant, base, n in raw["maps"]:
        name = _name("map_variants", variant) or _name("maps", base)
        if name:
            maps[name] += n
    modes = Counter()
    for mode, n in raw["modes"]:
        name = _name("modes", mode)
        if name:
            modes[name] += n
    first, last, matches = raw["span"]
    gfirst, glast, ggames = raw["group_span"]
    total_trees, scanned = raw["scan"]
    return {
        "first_day": first.isoformat() if first else None,
        "last_day": last.isoformat() if last else None,
        "first_group_day": gfirst.isoformat() if gfirst else None,
        "years": [{"year": y, "group_games": n} for y, n in raw["years"]],
        "totals": {"trees": len(trees), "games": sum(t["games"] for t in trees),
                   "hours": sum(t["hours"] for t in trees),
                   "kills": sum(t["kills"] for t in trees), "group_games": ggames or 0},
        "fame": fame(trees),
        "trees": trees,
        "maps": [{"name": k, "games": n} for k, n in maps.most_common(5)],
        "modes": [{"name": k, "games": n} for k, n in modes.most_common(5)],
        "history": {"trees": total_trees, "done": scanned, "matches": matches or 0},
    }


def fame(trees):
    """4-6 fun superlatives. Nothing negative; K/D and win rate need FAME_MIN_GAMES."""
    out = []
    if not trees:
        return out
    t = max(trees, key=lambda x: x["hours"])
    out.append({"title": "Most hours", "who": t["gamertag"], "stat": f"{t['hours']:,} h · {t['games']:,} games"})
    pool = [x for x in trees if x["arena_games"] >= FAME_MIN_GAMES]
    if pool:
        t = max(pool, key=lambda x: x["kd"])
        out.append({"title": "Best K/D", "who": t["gamertag"], "stat": f"{t['kd']:.2f} in Arena"})
        t = max(pool, key=lambda x: x["win_pct"])
        out.append({"title": "Best win rate", "who": t["gamertag"], "stat": f"{t['win_pct']}% of Arena games"})
    t = max(trees, key=lambda x: x["warzone_hours"])
    if t["warzone_hours"]:
        out.append({"title": "King of Warzone", "who": t["gamertag"], "stat": f"{t['warzone_hours']:,} h in Warzone"})
    top = max(x["spartan_rank"] or 0 for x in trees)
    if top:
        who = [x["gamertag"] for x in trees if x["spartan_rank"] == top]
        out.append({"title": "Max rank" if top >= 152 else "Highest rank", "who": " · ".join(who[:3]),
                    "stat": f"Spartan Rank {top}"})
    weapons = Counter(x["weapon"] for x in trees if x["weapon"] != "—")
    if weapons:
        w, n = weapons.most_common(1)[0]
        if n >= 2:
            out.append({"title": f"{w} club", "who": f"{n} Trees", "stat": f"{w} as top weapon"})
    return out[:6]


def rebuild():
    data = build(db.h5_archive())
    data["built_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    db.save_snapshot(SNAPSHOT_KEY, data)
    log(f"Snapshot: {data['totals']['trees']} Trees, {data['totals']['group_games']} group games, "
        f"history {data['history']['done']}/{data['history']['trees']} done")
    return data


# ==============================
# Web
# ==============================
def page_data():
    """(json, status) for /halo5 and /api/halo5: the stored snapshot, cached 10 minutes.
    404 = not built yet."""
    if not db.enabled():
        return None, 503
    try:
        with _lock:
            hit = _cache.get(SNAPSHOT_KEY)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1], 200
        data = db.get_snapshot(SNAPSHOT_KEY)
        if data is None:
            return None, 404
        with _lock:
            _cache[SNAPSHOT_KEY] = (time.time(), data)
        return data, 200
    except Exception as e:
        log(f"Halo 5 page failed: {e!r}")
        return None, 503


# ==============================
# CLI (Database workflow)
# ==============================
def main(argv):
    p = argparse.ArgumentParser(description="Halo 5 archive")
    p.add_argument("step", choices=["sync", "history", "snapshot"])
    p.add_argument("--minutes", type=float, default=100, help="history: time budget")
    p.add_argument("--no-images", action="store_true")
    args = p.parse_args(argv)
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    failed = False
    if args.step in ("sync", "history"):
        key = next((os.environ.get(v) for v in KEY_VARS if os.environ.get(v)), "")
        api = Halo5(key)
        members = db.h5_members()
        log(f"{len(members)} active Trees")
        if args.step == "sync":
            found, missing = sync(api, members, images=not args.no_images)
            log(f"Synced {len(found)}; no Halo 5 record: {', '.join(missing) or '-'}")
            failed = not found
        else:
            out = history(api, members, args.minutes)
            log(f"History: {out['pages']} pages, {out['matches']} rows, {out['done']} Trees done, "
                f"{out['left']} left, {len(out['errors'])} errors")
            failed = bool(out["errors"])
        log(f"{api.calls} API calls ({api.throttled} throttled)")
    if args.step == "history":
        import tree_since
        tree_since.refresh(rebuild_halo5=False)     # new matches can move the join dates
    rebuild()
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
