"""Trees Roots (/roots): the story of Trees in Space. Chapter 1, the Halo 5 era, is roots_h5.py
(stored snapshot, under "halo5" in the JSON); this module is the Infinite era:

  - All-time: first night together, nights, group games, W-L-T.
  - Year by year: nights, games, record and win %, plus a strip of the 12 months shaded by nights.
  - When each Tree joined: the date of their first group night. Anyone already there in the launch
    week (15-22 Nov 2021) shows as "since launch": the group came from Halo 5.
  - Nights per Tree per year.
  - Milestones: the biggest night, the longest run of nights in a row, the 100th / 250th / 500th /
    1000th night.

Only the current members count (the full-history backfill only fetches their games), so people
who left are not in the old nights. Everything comes from game_nights / night_attendance (the
nights are recomputed as the backfill fills older dates), so the page grows on its own; while the
backfill runs it says how far back the history goes. Web only: nothing is posted to GroupMe.
"""

import datetime as dt
import threading
import time
from collections import defaultdict

import db

LAUNCH = dt.date(2021, 11, 15)               # Halo Infinite multiplayer
LAUNCH_WEEK_END = dt.date(2021, 11, 22)
MILESTONES = (100, 250, 500, 1000, 1500, 2000)
CACHE_TTL = 600

_cache = {}
_lock = threading.Lock()


def log(msg):
    print(msg, flush=True)


def clear_cache():
    with _lock:
        _cache.clear()


def _iso(d):
    return d.isoformat() if d is not None and hasattr(d, "isoformat") else d


def _rec(wins, losses, ties):
    games = wins + losses + ties
    return {"wins": wins, "losses": losses, "ties": ties,
            "win_pct": round(100 * wins / games) if games else None}


# ==============================
# Pure helpers (tested without a database)
# ==============================
def month_level(nights):
    """Shade 0-4 of a month in the year strip, by nights played."""
    if nights <= 0:
        return 0
    if nights <= 3:
        return 1
    if nights <= 8:
        return 2
    if nights <= 14:
        return 3
    return 4


def years(nights, today):
    """nights: [(date, games, wins, losses, ties)] oldest first. One row per year from the first
    night to this year (empty years included), each with its 12 months."""
    if not nights:
        return []
    by_month = defaultdict(lambda: [0, 0])           # (year, month) -> [nights, games]
    by_year = defaultdict(lambda: [0, 0, 0, 0, 0])   # year -> [nights, games, w, l, t]
    for d, g, w, l, t in nights:
        by_month[(d.year, d.month)][0] += 1
        by_month[(d.year, d.month)][1] += g
        y = by_year[d.year]
        y[0] += 1
        y[1] += g
        y[2] += w
        y[3] += l
        y[4] += t
    out = []
    for year in range(nights[0][0].year, max(today.year, nights[-1][0].year) + 1):
        n, g, w, l, t = by_year[year]
        months = []
        for m in range(1, 13):
            mn, mg = by_month.get((year, m), (0, 0))
            months.append({"month": f"{year}-{m:02d}", "nights": mn, "games": mg,
                           "level": month_level(mn),
                           "future": dt.date(year, m, 1) > today})
        out.append({"year": year, "nights": n, "games": g, **_rec(w, l, t), "months": months})
    return out


def longest_run(dates):
    """Longest run of nights on consecutive days: {nights, from, to} (most recent if tied)."""
    best = {"nights": 0, "from": None, "to": None}
    start, prev, n = None, None, 0
    for d in dates:
        if prev is not None and d == prev + dt.timedelta(days=1):
            n += 1
        else:
            start, n = d, 1
        if n >= best["nights"]:
            best = {"nights": n, "from": start, "to": d}
        prev = d
    return best


def milestones(nights):
    """The biggest night (first one if tied), the longest run and the Nth nights reached."""
    if not nights:
        return {"biggest": None, "run": None, "numbered": []}
    big = max(nights, key=lambda r: (r[1], -r[0].toordinal()))
    run = longest_run([r[0] for r in nights])
    return {
        "biggest": {"date": _iso(big[0]), "games": big[1], **_rec(big[2], big[3], big[4])},
        "run": {"nights": run["nights"], "from": _iso(run["from"]), "to": _iso(run["to"])},
        "numbered": [{"n": n, "date": _iso(nights[n - 1][0])} for n in MILESTONES
                     if len(nights) >= n],
    }


def trees(history, pics, year_list):
    """history: db.attendance_history() rows (oldest first). Active members only.
    joined: [{gamertag, gamerpic, first_night, since_launch, nights, games}] by first night;
    by_year: same members with {year: nights} for the years in year_list."""
    first, nights_n, games, names = {}, defaultdict(int), defaultdict(int), {}
    per_year = defaultdict(lambda: defaultdict(int))
    for r in history:
        if not r["active"]:
            continue
        x = r["xuid"]
        names[x] = r["gamertag"]
        first.setdefault(x, r["night_date"])
        nights_n[x] += 1
        games[x] += r["games"]
        per_year[x][r["night_date"].year] += 1
    key = lambda gt: "".join(gt.lower().split())
    order = sorted(first, key=lambda x: (first[x], names[x].lower()))
    joined = [{"gamertag": names[x], "gamerpic": pics.get(key(names[x]), ""),
               "first_night": _iso(first[x]), "since_launch": first[x] <= LAUNCH_WEEK_END,
               "nights": nights_n[x], "games": games[x]} for x in order]
    by_year = [{"gamertag": names[x], "gamerpic": pics.get(key(names[x]), ""),
                "years": {str(y): per_year[x][y] for y in year_list}} for x in order]
    return joined, by_year


def progress(status, first_night):
    """How far back the stored history goes, from db.history_status() (None if unknown)."""
    if not status:
        return {"loaded_from": _iso(first_night), "complete": None, "pending": None}
    complete = (status["members"] > 0 and status["scanned"] >= status["members"]
                and status["pending"] == 0)
    return {"loaded_from": _iso(first_night), "complete": complete,
            "pending": status["pending"], "done": status["done"]}


def build(nights, history, pics, status, today):
    year_list = [y["year"] for y in years(nights, today)]
    joined, by_year = trees(history, pics, year_list)
    w = sum(r[2] for r in nights)
    l = sum(r[3] for r in nights)
    t = sum(r[4] for r in nights)
    first = nights[0][0] if nights else None
    return {
        "first_night": _iso(first), "last_night": _iso(nights[-1][0]) if nights else None,
        "nights": len(nights), "games": sum(r[1] for r in nights), **_rec(w, l, t),
        "years": years(nights, today), "joined": joined, "by_year": by_year,
        "year_list": year_list, "milestones": milestones(nights),
        "since_launch": sum(1 for m in joined if m["since_launch"]),
        "launch": LAUNCH.isoformat(), "launch_week_end": LAUNCH_WEEK_END.isoformat(),
        "progress": progress(status, first),
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }


# ==============================
# With the database: (data, http status)
# ==============================
def _status():
    try:
        return db.history_status()
    except Exception as e:                           # e.g. migration 008 not applied
        log(f"Roots: history status unavailable ({type(e).__name__})")
        return None


def _pics():
    try:
        return db.gamerpics()
    except Exception as e:
        log(f"Roots: gamerpics unavailable ({type(e).__name__})")
        return {}


def load(today=None):
    import roots_h5
    today = today or dt.datetime.now(db.CDMX).date()
    data = build(db.roots_nights(), db.attendance_history(), _pics(), _status(), today)
    data["halo5"] = roots_h5.chapter()       # None until the first Tree since run
    import mcc_site
    data["mcc"] = (mcc_site.snapshot() or {}).get("roots")   # MCC nights; None until built
    return data


def page_data(today=None):
    """(json, status) for /roots and /api/roots; cached 10 minutes."""
    if not db.enabled():
        return None, 503
    try:
        if today is not None:
            return load(today), 200
        with _lock:
            hit = _cache.get("roots")
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1], 200
        data = load()
        with _lock:
            _cache["roots"] = (time.time(), data)
        return data, 200
    except Exception as e:
        log(f"Roots page failed: {e!r}")
        return None, 503
