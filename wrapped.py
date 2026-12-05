"""
Trees Wrapped: the group's year in Halo, Spotify-Wrapped style (/wrapped, /wrapped/<gamertag>).

One story for the group and one per Tree, as tap-through slides made for phones. Revealed at a
set time (WRAPPED_REVEAL, default Dec 18 2026, 8 pm Mexico City: the special games night).
Before that, admins (logged in at /manage) see the full preview and everybody else a teaser.

What counts (same rules as ggs and the monthly recap):
  - Only group games (night_games: 2+ members on the same team), only the members on the
    group's team. Halo Infinite only (what the database stores).
  - Nights from Jan 1 to the night before the reveal (Dec 17). From the morning after the
    reveal night on, the data grows each day up to Dec 31, so the reveal night itself ends up
    in it too (the "finale").
  - A Tree gets their own story with WRAPPED_MIN_NIGHTS (3) nights or more that year. Only active
    members: someone taken off the members list (or moved to Honorary Trees) still counts in the
    group's games but gets no story, no title and is nobody's wingman.

Everything is computed from the database on demand (a year is a few thousand rows) and kept in
memory for CACHE_SECONDS; nothing new is stored.

Environment (Render): WRAPPED_YEAR (default: this year in Mexico City), WRAPPED_REVEAL
(ISO date-time, default 2026-12-18T20:00:00-06:00), WRAPPED_MIN_NIGHTS (3).
"""

import datetime as dt
import os
import threading
import time
from collections import Counter, defaultdict

import attendance
import db
import nights

CACHE_SECONDS = 900
MIN_MAP_GAMES = 10        # "best map" needs this many games (group) ...
MIN_TREE_MAP_GAMES = 5    # ... or this many (one Tree)
MIN_WIN_GAMES = 20        # a Tree's win % only counts for a title with this many games
DEFAULT_REVEAL = "2026-12-18T20:00:00-06:00"

_cache = {}
_lock = threading.Lock()


# ==============================
# Settings and dates
# ==============================
def _now():
    return dt.datetime.now(dt.timezone.utc)


def year(now=None):
    v = (os.getenv("WRAPPED_YEAR") or "").strip()
    if v.isdigit():
        return int(v)
    return (now or _now()).astimezone(db.CDMX).year


def reveal_at():
    raw = (os.getenv("WRAPPED_REVEAL") or DEFAULT_REVEAL).strip()
    try:
        when = dt.datetime.fromisoformat(raw)
    except ValueError:
        when = dt.datetime.fromisoformat(DEFAULT_REVEAL)
    if when.tzinfo is None:
        when = when.replace(tzinfo=db.CDMX)
    return when


def min_nights():
    try:
        return max(1, int(os.getenv("WRAPPED_MIN_NIGHTS") or 3))
    except ValueError:
        return 3


def revealed(now=None):
    return (now or _now()) >= reveal_at()


def window(now=None, yr=None):
    """(first, last) nights of the Wrapped. Up to the night before the reveal; once the reveal
    night is over (6 am the next morning), up to yesterday's night, never past Dec 31."""
    now = now or _now()
    yr = yr or year(now)
    first, dec31 = dt.date(yr, 1, 1), dt.date(yr, 12, 31)
    reveal_night = reveal_at().astimezone(db.CDMX).date()
    last = reveal_night - dt.timedelta(days=1)
    local = now.astimezone(db.CDMX)
    finished = (local.date() - dt.timedelta(days=1)) if local.hour >= 6 else (local.date() - dt.timedelta(days=2))
    if finished >= reveal_night:
        last = finished
    return first, min(last, dec31)


def slug(gamertag):
    return "".join(str(gamertag or "").split()).lower()


# ==============================
# Pure: the numbers
# ==============================
def _pct(w, g):
    return round(100 * w / g) if g else 0


def _wlt(rows):
    c = Counter(r["outcome"] for r in rows)
    return c["win"], c["loss"], c["tie"]


def _games(rows):
    """{match_id: first row} of the given member rows."""
    out = {}
    for r in rows:
        out.setdefault(r["match_id"], r)
    return out


def _night(d, games, w, l, t):
    return {"date": d.isoformat(), "label": nights.label(d), "games": games, "wins": w,
            "losses": l, "ties": t}


def _per_night(games):
    by = defaultdict(list)
    for g in games.values():
        by[g["night_date"]].append(g)
    return {d: (len(gs), *_wlt(gs)) for d, gs in by.items()}


def _maps(games, minimum):
    by = defaultdict(list)
    for g in games.values():
        if g.get("map"):
            by[g["map"]].append(g)
    rows = [{"map": m, "games": len(gs), "wins": _wlt(gs)[0], "win_pct": _pct(_wlt(gs)[0], len(gs))}
            for m, gs in by.items()]
    top = sorted(rows, key=lambda x: (-x["games"], -x["wins"], x["map"]))
    good = [x for x in rows if x["games"] >= minimum]
    best = max(good, key=lambda x: (x["win_pct"], x["games"])) if good else None
    return top, best


def _late(row):
    """Played after midnight (Mexico City)."""
    st = row["start_time"]
    return st.astimezone(db.CDMX).hour < 6 if isinstance(st, dt.datetime) else False


def _sum(rows, k):
    return sum(r.get(k) or 0 for r in rows)


def tree_stats(xuid, rows, all_games, group_nights):
    """One Tree's numbers. rows: their member rows; all_games: {match_id: row} of every group game
    (for the wingman); group_nights: sorted dates with group games in the window."""
    games = _games(rows)
    n = len(games)
    w, l, t = _wlt(games.values())
    kills, deaths, assists = _sum(rows, "kills"), _sum(rows, "deaths"), _sum(rows, "assists")
    dates = sorted({r["night_date"] for r in rows})
    best = max(rows, key=lambda r: ((r.get("kills") or 0), -(r.get("deaths") or 0), r["start_time"]))
    top_maps, best_map = _maps(games, MIN_TREE_MAP_GAMES)
    modes = Counter(g["mode"] for g in games.values() if g.get("mode"))
    acc = [r["accuracy"] for r in rows if r.get("accuracy") is not None]
    streak = attendance.streaks(group_nights, set(dates))
    return {
        "xuid": xuid, "gamertag": rows[0]["gamertag"], "slug": slug(rows[0]["gamertag"]),
        "nights": len(dates), "first_night": dates[0].isoformat(), "games": n,
        "wins": w, "losses": l, "ties": t, "win_pct": _pct(w, n),
        "kills": kills, "deaths": deaths, "assists": assists,
        "kd": round(kills / deaths, 2) if deaths else float(kills),
        "kills_pg": round(kills / n, 1) if n else 0, "assists_pg": round(assists / n, 1) if n else 0,
        "deaths_pg": round(deaths / n, 1) if n else 0,
        "damage_pg": round(_sum(rows, "damage_dealt") / n) if n else 0,
        "accuracy": round(sum(acc) / len(acc), 1) if acc else None,
        "spree": max((r.get("max_killing_spree") or 0) for r in rows),
        "maps_played": len({g["map"] for g in games.values() if g.get("map")}),
        "late_pct": _pct(sum(_late(g) for g in games.values()), n),
        "best_game": {"kills": best.get("kills") or 0, "deaths": best.get("deaths") or 0,
                      "assists": best.get("assists") or 0, "map": best.get("map"),
                      "mode": best.get("mode"), "outcome": best["outcome"],
                      "date": best["night_date"].isoformat(), "label": nights.label(best["night_date"])},
        "fav_map": top_maps[0] if top_maps else None, "best_map": best_map,
        "fav_mode": ({"mode": modes.most_common(1)[0][0], "games": modes.most_common(1)[0][1]}
                     if modes else None),
        "longest_streak": streak["longest"],
    }


def wingmen(rows):
    """{xuid: {partner xuid: [games together (outcome)]}} from member rows."""
    by_match = defaultdict(list)
    for r in rows:
        by_match[r["match_id"]].append(r)
    pairs = defaultdict(lambda: defaultdict(list))
    for ms in by_match.values():
        for a in ms:
            for b in ms:
                if a["xuid"] != b["xuid"]:
                    pairs[a["xuid"]][b["xuid"]].append(a["outcome"])
    return pairs


# Titles: (key, emoji, name, metric, higher is better, minimum games, why text)
TITLES = [
    ("iron", "🌲", "Iron Tree", "nights", True, 0, "{nights} game nights"),
    ("slayer", "💀", "The Slayer", "kills_pg", True, 10, "{kills_pg} kills per game"),
    ("support", "🤝", "Team Player", "assists_pg", True, 10, "{assists_pg} assists per game"),
    ("survivor", "🛡️", "The Survivor", "deaths_pg", False, 10, "only {deaths_pg} deaths per game"),
    ("charm", "🍀", "Lucky Charm", "win_pct", True, MIN_WIN_GAMES, "{win_pct}% wins with you on the team"),
    ("sharp", "🎯", "Sharpshooter", "accuracy", True, 10, "{accuracy}% accuracy"),
    ("spree", "🔥", "Spree Machine", "spree", True, 0, "a {spree}-kill spree"),
    ("damage", "💥", "Damage Dealer", "damage_pg", True, 10, "{damage_pg:,} damage per game"),
    ("explorer", "🗺️", "Map Explorer", "maps_played", True, 0, "{maps_played} different maps"),
    ("owl", "🦉", "Night Owl", "late_pct", True, 10, "{late_pct}% of games after midnight"),
    ("mvp", "👑", "MVP Magnet", "mvps", True, 0, "{mvps} Night MVPs"),
    ("killer", "☠️", "Body Count", "kills", True, 0, "{kills:,} kills this year"),
]


def assign_titles(trees):
    """One title per Tree: the stat where they rank best among the Trees. Each title goes to
    one Tree while there are titles left; after that a Tree gets their best rank again."""
    if not trees:
        return
    ranks = []
    for key, emoji, name, metric, high, min_games, why in TITLES:
        pool = [t for t in trees if t.get(metric) is not None and t["games"] >= min_games
                and (not high or t[metric] > 0)]
        if not pool or (len(pool) > 1 and len({t[metric] for t in pool}) == 1):   # all equal: says nothing
            continue
        better = (lambda a, b: a > b) if high else (lambda a, b: a < b)
        for t in pool:
            r = sum(better(o[metric], t[metric]) for o in pool)      # Trees strictly better
            ranks.append((r, r / len(pool), key, t["xuid"]))
    ranks.sort(key=lambda x: (x[0], x[1]))
    info = {k: (e, n, w) for k, e, n, _, _, _, w in TITLES}
    by_tree, used = {}, set()
    for i, _, key, x in ranks:
        if x not in by_tree and key not in used:
            by_tree[x] = (key, i)
            used.add(key)
    for i, _, key, x in ranks:          # more Trees than titles: their best rank, shared
        if x not in by_tree:
            by_tree[x] = (key, i)
    for t in trees:
        if t["xuid"] not in by_tree:
            t["title"] = None
            continue
        key, i = by_tree[t["xuid"]]
        e, n, w = info[key]
        t["title"] = {"key": key, "emoji": e, "name": n, "why": w.format(**t),
                      "rank": i + 1}


def build(yr, first, last, rows, mvps=(), rival=None, sixty_nine=0, firsts=None, media=None,
          pics=None, min_n=3):
    """The whole Wrapped (JSON-friendly) or None without group games.
    rows: db.wrapped_rows(); mvps: [gamertag per Night MVP]; rival: db.top_rivals_between()[0];
    firsts: {xuid: first group night ever}; media: ({kind: n}, {xuid: n}); pics: {slug: url} (db.gamerpics())."""
    if not rows:
        return None
    firsts, pics = firsts or {}, pics or {}
    kinds, per_media = media or ({}, {})
    games = _games(rows)
    w, l, t = _wlt(games.values())
    per_night = _per_night(games)
    group_nights = sorted(per_night)
    by_date = lambda d: d.toordinal()
    best = max(per_night, key=lambda d: (per_night[d][1], -per_night[d][2], -by_date(d)))
    longest = max(per_night, key=lambda d: (per_night[d][0], per_night[d][1], -by_date(d)))
    months = Counter(d.strftime("%Y-%m") for d in group_nights)
    bm, bm_n = max(months.items(), key=lambda kv: (kv[1], kv[0]))
    top_maps, best_map = _maps(games, MIN_MAP_GAMES)
    modes = Counter(g["mode"] for g in games.values() if g.get("mode"))
    seconds = sum((g.get("duration_s") or 0) for g in games.values())

    by_tree = defaultdict(list)
    for r in rows:
        if r.get("active", True):          # ex-members (or not Trees anymore) get no story
            by_tree[r["xuid"]].append(r)
    mvp_count = Counter(mvps)
    trees = []
    for x, rs in by_tree.items():
        s = tree_stats(x, rs, games, group_nights)
        s["mvps"] = mvp_count.get(s["gamertag"], 0)
        s["media"] = per_media.get(x, 0)
        s["gamerpic"] = pics.get(s["slug"], "")
        s["new"] = bool(firsts.get(x) and firsts[x] >= first)
        trees.append(s)
    trees.sort(key=lambda s: (-s["nights"], -s["games"], s["gamertag"].lower()))
    for i, s in enumerate(trees):
        s["nights_rank"] = 1 + sum(o["nights"] > s["nights"] for o in trees)

    pairs = wingmen([r for r in rows if r.get("active", True)])
    names = {s["xuid"]: s["gamertag"] for s in trees}
    for s in trees:
        mates = pairs.get(s["xuid"], {})
        if mates:
            mx, outs = max(mates.items(), key=lambda kv: (len(kv[1]), kv[1].count("win"),
                                                         names.get(kv[0], "").lower()))
            s["wingman"] = {"gamertag": names.get(mx, "?"), "slug": slug(names.get(mx, "")),
                            "games": len(outs), "wins": outs.count("win"),
                            "win_pct": _pct(outs.count("win"), len(outs))}
        else:
            s["wingman"] = None
    stars = [s for s in trees if s["nights"] >= min_n]
    assign_titles(stars)

    iron_n = max(s["nights"] for s in trees)
    iron = [s for s in trees if s["nights"] == iron_n]
    top_g = max(s["games"] for s in iron)
    iron = [s for s in iron if s["games"] == top_g]
    streak_n = max(s["longest_streak"] for s in trees)
    mvp = None
    if mvp_count:
        top = max(mvp_count.values())
        mvp = {"gamertags": sorted((g for g, n in mvp_count.items() if n == top), key=str.lower),
               "count": top}
    bg = max((r for r in rows if r.get("active", True)), key=lambda r: ((r.get("kills") or 0), -(r.get("deaths") or 0), r["start_time"]))
    group = {
        "nights": len(group_nights), "games": len(games), "wins": w, "losses": l, "ties": t,
        "win_pct": _pct(w, len(games)), "hours": round(seconds / 3600),
        "kills": _sum(rows, "kills"), "deaths": _sum(rows, "deaths"), "assists": _sum(rows, "assists"),
        "trees": len(trees),
        "best_night": _night(best, *per_night[best]) if per_night[best][1] else None,
        "longest_night": _night(longest, *per_night[longest]),
        "busiest_month": {"month": bm, "label": dt.date.fromisoformat(bm + "-01").strftime("%B"),
                          "nights": bm_n},
        "top_maps": top_maps[:3], "best_map": best_map,
        "top_mode": ({"mode": modes.most_common(1)[0][0], "games": modes.most_common(1)[0][1]}
                     if modes else None),
        "iron_tree": {"gamertags": [s["gamertag"] for s in iron], "nights": iron_n, "games": top_g},
        "streak": {"gamertags": [s["gamertag"] for s in trees if s["longest_streak"] == streak_n],
                   "nights": streak_n} if streak_n >= 2 else None,
        "mvp": mvp,
        "best_game": {"gamertag": bg["gamertag"], "kills": bg.get("kills") or 0,
                      "deaths": bg.get("deaths") or 0, "map": bg.get("map"), "mode": bg.get("mode"),
                      "outcome": bg["outcome"], "label": nights.label(bg["night_date"])},
        "rival": ({k: rival[k] for k in ("gamertag", "alias", "encounters", "wins", "losses", "ties")}
                  if rival and rival.get("encounters", 0) >= 5 else None),
        "sixty_nine": sixty_nine,
        "new_trees": [s["gamertag"] for s in trees if s["new"]],
        "media": {"clips": kinds.get("clips", 0), "captures": kinds.get("captures", 0)},
    }
    return {"year": yr, "first": first.isoformat(), "last": last.isoformat(),
            "last_label": nights.label(last), "group": group,
            "trees": stars, "others": [s["gamertag"] for s in trees if s["nights"] < min_n]}


# ==============================
# With the database
# ==============================
def compute(now=None):
    now = now or _now()
    yr = year(now)
    first, last = window(now, yr)
    rows = db.wrapped_rows(first, last)
    if not rows:
        return None
    mvps = [m["gamertag"] for m in db.mvps_between(first, last)]
    top = db.top_rivals_between(first, last, limit=1)
    nice = sum(1 for x in db.sixty_nine_wins() if first.isoformat() <= x["night_date"] <= last.isoformat())
    try:
        pics = db.gamerpics()
    except Exception:
        pics = {}
    data = build(yr, first, last, rows, mvps, top[0] if top else None, nice, db.first_nights(),
                 db.wrapped_media(first, last), pics, min_nights())
    if data:
        data["finale"] = last >= reveal_at().astimezone(db.CDMX).date()
    return data


def cached(now=None):
    now = now or _now()
    key = (year(now),) + window(now)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    data = compute(now)
    with _lock:
        _cache.clear()
        _cache[key] = (time.time(), data)
    return data


def clear_cache():
    _cache.clear()


def find_tree(data, gamertag):
    k = slug(gamertag)
    return next((t for t in (data or {}).get("trees", []) if t["slug"] == k), None)
