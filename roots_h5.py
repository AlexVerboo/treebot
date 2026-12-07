"""Trees Roots, chapter 1: the Halo 5 era (/roots, /roots/h5/<date>).

Read only from the database (h5_matches / h5_match_players filled by halo5-history, and
players.tree_since / tree_era from tree_since.py); the site never calls the Halo 5 API.

  - A group game = 2+ current Trees of the Halo 5 era (tree_era = 'Halo 5') in the same match.
    Halo 5 gives no teams, so the result comes from the Trees: all won = W, all lost = L, tied = T.
    Trees won AND lost = an infiltration: some of us sneaked onto the enemy team. It is counted
    on its own and kept out of the W-L record. DNF rows are ignored for the result.
  - By day (the Halo 5 history has no time of day), not by night.
  - The era ends with Halo Infinite's launch (15 Nov 2021): year by year 2015-2021 with the
    12-month strip (shaded by days with group games, in Halo 5 blue on the page). The odd group
    day in Halo 5 after that is listed apart as a "back to Halo 5" day, not part of the era.
  - When each Tree arrived: only Halo 5-era Trees, at their (approximate) tree_since; each one
    with the group games of that day. The launch week (27 Oct - 3 Nov 2015) is "since launch".
  - Into Infinite: who came from Halo 5 and who joined in Infinite (with "had played with Trees
    in Halo 5" when they had).

The chapter is precomputed into site_snapshots['roots_h5'] by rebuild(), which runs after every
Tree since refresh (tree_since.py) and the "tree-since" Database task. The day pages are read live
(one day is small) and cached.
"""

import datetime as dt
import threading
import time
from collections import Counter, defaultdict

import db

SNAPSHOT_KEY = "roots_h5"
LAUNCH = dt.date(2015, 10, 27)                  # Halo 5: Guardians
LAUNCH_WEEK_END = dt.date(2015, 11, 3)
INFINITE = dt.date(2021, 11, 15)
ARRIVAL_GAMES = 12                              # games listed under each arrival
CACHE_TTL = 600
WON, TIED, LOST = 3, 2, 1

_cache = {}
_lock = threading.Lock()


def log(msg):
    print(msg, flush=True)


def clear_cache():
    with _lock:
        _cache.clear()


def _iso(d):
    return d.isoformat() if d else None


# ==============================
# Pure helpers (tested without a database)
# ==============================
def outcome(results):
    """'W' | 'L' | 'T' | 'X' (infiltration: Trees on both sides) | None, from the Trees' result
    codes (0 DNF, 1 lost, 2 tied, 3 won)."""
    rs = {r for r in results if r in (WON, TIED, LOST)}
    if WON in rs and LOST in rs:
        return "X"
    if rs == {WON}:
        return "W"
    if rs == {LOST}:
        return "L"
    if TIED in rs:
        return "T"
    return None


def month_level(days):
    """Shade 0-4 of a month by days with group games (same steps as the Infinite strip)."""
    if days <= 0:
        return 0
    if days <= 3:
        return 1
    if days <= 8:
        return 2
    if days <= 14:
        return 3
    return 4


def _record(c):
    decided = c["W"] + c["L"] + c["T"]
    return {"wins": c["W"], "losses": c["L"], "ties": c["T"], "infiltrations": c["X"],
            "win_pct": round(100 * c["W"] / decided) if decided else None}


def game_row(g, names):
    """A group game for the page. g: {match_id, day, variant, base, mode, players: [(xuid, r)]}"""
    from halo5 import _name
    trees = sorted((names.get(x, x) for x, _ in g["players"]), key=str.lower)
    return {"map": _name("map_variants", g["variant"]) or _name("maps", g["base"]) or "Unknown map",
            "mode": _name("modes", g["mode"]) or "Unknown mode",
            "result": outcome(r for _, r in g["players"]), "trees": trees}


def years(games, last_year):
    """[{year, days, games, wins, losses, ties, infiltrations, win_pct, months}] 2015..last_year."""
    by_year = defaultdict(Counter)
    days_y, days_m, first_m = defaultdict(set), defaultdict(set), {}
    for g in games:
        d = g["day"]
        by_year[d.year]["games"] += 1
        res = outcome(r for _, r in g["players"])
        if res:
            by_year[d.year][res] += 1
        days_y[d.year].add(d)
        days_m[(d.year, d.month)].add(d)
        first_m[(d.year, d.month)] = min(first_m.get((d.year, d.month), d), d)
    out = []
    for y in range(LAUNCH.year, last_year + 1):
        c = by_year[y]
        months = []
        for m in range(1, 13):
            n = len(days_m.get((y, m), ()))
            months.append({"month": f"{y}-{m:02d}", "days": n, "level": month_level(n),
                           "first_day": _iso(first_m.get((y, m)))})
        out.append({"year": y, "days": len(days_y[y]), "games": c["games"], **_record(c),
                    "months": months})
    return out


def returns(games):
    """Group days in Halo 5 after Infinite's launch: [{day, games, wins, ...}] oldest first."""
    by_day = defaultdict(Counter)
    for g in games:
        by_day[g["day"]]["games"] += 1
        res = outcome(r for _, r in g["players"])
        if res:
            by_day[g["day"]][res] += 1
    return [{"day": d.isoformat(), "games": c["games"], **_record(c)}
            for d, c in sorted(by_day.items())]


def calendar_days(games):
    """{date iso: {games, wins, losses, ties, infiltrations, trees, level}} for every Halo 5 group
    day (era and later), for the calendar's Halo 5 color."""
    by_day = defaultdict(Counter)
    who = defaultdict(set)
    for g in games:
        c = by_day[g["day"]]
        c["games"] += 1
        res = outcome(r for _, r in g["players"])
        if res:
            c[res] += 1
        who[g["day"]].update(x for x, _ in g["players"])
    out = {}
    for d, c in sorted(by_day.items()):
        n = c["games"]
        out[d.isoformat()] = {"games": n, "wins": c["W"], "losses": c["L"], "ties": c["T"],
                              "infiltrations": c["X"], "trees": len(who[d]),
                              "level": 1 if n <= 2 else 2 if n <= 5 else 3 if n <= 9 else 4}
    return out


def build(games, trees, pics):
    """games: db.roots_h5_games() (oldest first); trees: db.roots_trees(); pics: db.gamerpics().
    Returns the chapter JSON."""
    key = lambda gt: "".join(gt.lower().split())
    names = {t["xuid"]: t["gamertag"] for t in trees}
    cal = calendar_days(games)
    later = [g for g in games if g["day"] >= INFINITE]
    games = [g for g in games if g["day"] < INFINITE]
    h5 = [t for t in trees if t["tree_era"] == "Halo 5" and t["tree_since"]]
    inf = [t for t in trees if t["tree_era"] == "Infinite" and t["tree_since"]]
    total = Counter()
    by_day = defaultdict(list)
    for g in games:
        total["games"] += 1
        res = outcome(r for _, r in g["players"])
        if res:
            total[res] += 1
        by_day[g["day"]].append(g)
    last = games[-1]["day"] if games else None
    first = games[0]["day"] if games else None

    def person(t):
        return {"gamertag": t["gamertag"], "gamerpic": pics.get(key(t["gamertag"]), ""),
                "tree_since": _iso(t["tree_since"]), "approx": t["source"] != "manual",
                "since_launch": t["tree_since"] <= LAUNCH_WEEK_END}

    arrivals = []
    for t in sorted(h5, key=lambda t: (t["tree_since"], t["gamertag"].lower())):
        day_games = by_day.get(t["tree_since"], [])
        mine = [g for g in day_games if any(x == t["xuid"] for x, _ in g["players"])]
        arrivals.append({**person(t), "day_games": len(mine),
                         "games": [game_row(g, names) for g in mine[:ARRIVAL_GAMES]]})
    joined_inf = [{**person(t), "had_h5": bool(t["first_h5"]),
                   "first_h5": _iso(t["first_h5"])}
                  for t in sorted(inf, key=lambda t: (t["tree_since"], t["gamertag"].lower()))]
    per_tree = defaultdict(lambda: defaultdict(set))       # gamertag -> year -> days
    for g in games:
        for x, _ in g["players"]:
            if x in names:
                per_tree[names[x]][g["day"].year].add(g["day"])
    span_years = (last.year - first.year + 1) if games else 0
    return {
        "first_day": _iso(first), "last_day": _iso(last), "years_played": span_years,
        "days": len(by_day), "games": total["games"], **_record(total),
        "years": years(games, INFINITE.year),
        "returns": returns(later),
        "days_by_tree": {gt: {str(y): len(ds) for y, ds in ys.items()}
                         for gt, ys in sorted(per_tree.items())},
        "arrivals": arrivals,
        "calendar_days": cal,
        "since_launch": sum(1 for a in arrivals if a["since_launch"]),
        "bridge": {"from_h5": [person(t)["gamertag"] for t in
                               sorted(h5, key=lambda t: t["gamertag"].lower())],
                   "joined_infinite": joined_inf},
        "launch": LAUNCH.isoformat(), "launch_week_end": LAUNCH_WEEK_END.isoformat(),
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


def day_page(day, games, trees):
    """/roots/h5/<day>: that day's group games, who played and the record."""
    names = {t["xuid"]: t["gamertag"] for t in trees}
    rows = [game_row(g, names) for g in games]
    c = Counter(r["result"] for r in rows if r["result"])
    who = Counter(t for r in rows for t in r["trees"])
    arrived = [t["gamertag"] for t in trees
               if t["tree_era"] == "Halo 5" and t["tree_since"] == day]
    return {"day": day.isoformat(), "games": len(rows),
            **_record(Counter({k: c.get(k, 0) for k in "WLTX"})),
            "trees": [{"gamertag": g, "games": n} for g, n in
                      sorted(who.items(), key=lambda kv: (-kv[1], kv[0].lower()))],
            "arrived": arrived, "matches": rows}


# ==============================
# With the database
# ==============================
def rebuild():
    data = build(db.roots_h5_games(), db.roots_trees(), _pics())
    db.save_snapshot(SNAPSHOT_KEY, data)
    clear_cache()
    log(f"Roots Halo 5: {data['games']:,} group games on {data['days']:,} days, "
        f"{len(data['arrivals'])} Halo 5 Trees, {data['infiltrations']:,} infiltrations")
    return data


def _pics():
    try:
        return db.gamerpics()
    except Exception as e:
        log(f"Roots Halo 5: gamerpics unavailable ({type(e).__name__})")
        return {}


def chapter():
    """The stored chapter (cached) or None: /roots works without it."""
    try:
        with _lock:
            hit = _cache.get(SNAPSHOT_KEY)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1]
        data = db.get_snapshot(SNAPSHOT_KEY)
        with _lock:
            _cache[SNAPSHOT_KEY] = (time.time(), data)
        return data
    except Exception as e:
        log(f"Roots Halo 5 chapter unavailable: {e!r}")
        return None


def day_summary(day):
    """The Halo 5 group day of that date (from the chapter) or None. day: date."""
    return ((chapter() or {}).get("calendar_days") or {}).get(day.isoformat())


def calendar_range(first, last):
    """{date iso: day} of the Halo 5 group days in [first, last]."""
    days = (chapter() or {}).get("calendar_days") or {}
    a, b = first.isoformat(), last.isoformat()
    return {k: v for k, v in days.items() if a <= k <= b}


ERRORS = {400: "That is not a date (use YYYY-MM-DD) 🌱",
          404: "No Halo 5 group games that day 🌱",
          503: "Our roots are unavailable right now 🌴🔥 try later"}


def day_data(text):
    """(json, status) for /roots/h5/<date> and /api/roots/h5/<date>."""
    try:
        day = dt.date.fromisoformat(text)
    except (TypeError, ValueError):
        return None, 400
    if not db.enabled():
        return None, 503
    cache_key = f"day:{day}"
    try:
        with _lock:
            hit = _cache.get(cache_key)
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1], 200
        games = db.roots_h5_games(day)
        if not games:
            return None, 404
        data = day_page(day, games, db.roots_trees())
        with _lock:
            _cache[cache_key] = (time.time(), data)
        return data, 200
    except Exception as e:
        log(f"Roots Halo 5 day failed: {e!r}")
        return None, 503


if __name__ == "__main__":
    import sys
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    try:
        rebuild()
    finally:
        db.close()
