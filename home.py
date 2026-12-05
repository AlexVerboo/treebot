"""Home page (/): what's going on in Trees in Space, at a glance.

The records used to be the first thing people saw; they now live on /records and the home page
shows the group instead:
  - the last night with group games (or tonight, live), with its record, who came and the awards
  - this month's calendar (same shading as /calendar)
  - the top 3 Most Wanted bounties (from the stored snapshot)
  - the Trees (active members, most nights in the last 30 days first) and the all-time totals

Reads only the database (nothing from Google Sheets or Halo), so it loads fast. Every section is
loaded on its own: if one fails it is left empty and the rest still shows; without a database the
page still renders with the links to every section.
"""

import datetime as dt
import threading
import time

import calendar_page
import clips
import db
import most_wanted
import nights
import shenanigans

CACHE_TTL = 120
RECENT_DAYS = 30
WANTED_TOP = 3

_cache = {}
_lock = threading.Lock()


def log(msg):
    print(msg, flush=True)


def clear_cache():
    with _lock:
        _cache.clear()


def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


# ==============================
# Sections (each returns JSON-ready data or None)
# ==============================
def last_night(tonight):
    """The most recent night with group games, up to tonight. live = it is tonight."""
    row = db.latest_night(tonight)
    if not row:
        return None
    data, status = calendar_page.night_data(row["night_date"].isoformat())
    if status != 200 or not data:
        return None
    return {"date": data["date"], "title": data["title"], "live": row["night_date"] == tonight,
            "games": data["games"], "wins": data["wins"], "losses": data["losses"],
            "ties": data["ties"], "record": data["record"], "awards": data["awards"],
            "attendance": [{"gamertag": a["gamertag"], "gamerpic": a["gamerpic"],
                            "games": a["games"]} for a in data["attendance"]]}


def month(today):
    data, status = calendar_page.month_data(None, today)
    if status != 200 or not data:
        return None
    return {"month": data["month"], "title": data["title"],
            "first_weekday": data["first_weekday"], "totals": data["totals"],
            "days": [{k: d[k] for k in ("date", "day", "games", "level", "today", "future")}
                     for d in data["days"]]}


def wanted(top=WANTED_TOP):
    data, status = most_wanted.page_data()
    if status != 200 or not data:
        return []
    everyone = [c for c in data["declared"] + data["posters"] + data["others"]
                if c.get("encounters") and c.get("gamertag")]
    everyone.sort(key=lambda c: (-c["bounty"], -c["encounters"]))
    return [{k: c.get(k) for k in ("gamertag", "gamerpic", "bounty", "record", "declared",
                                    "label_text")} for c in everyone[:top]]


def overview(today):
    o = db.home_overview(today - dt.timedelta(days=RECENT_DAYS))
    o["first_night"] = _iso(o["first_night"])
    return o


# ==============================
# The page
# ==============================
def _safe(name, fn, errors):
    try:
        return fn()
    except Exception as e:
        log(f"Home page: {name} failed: {e!r}")
        errors.append(name)
        return None


FAVORITES = 3


def favorites():
    """The group's most played maps and modes (Maps & Modes catalog, all time): the third
    section of the home page."""
    import maps
    data, _ = maps.page_data()
    if not data or not data["maps"]:
        return None
    pick = lambda x, *extra: {"name": x["name"], "slug": x["slug"], "games": x["games"],
                              "win_pct": x["win_pct"], "sizes": [z for z in x["size_list"] if z != "other"],
                              **{k: x.get(k) for k in extra}}
    return {"maps": [pick(m, "thumb") for m in data["maps"][:FAVORITES]],
            "modes": [pick(m, "category") for m in data["modes"][:FAVORITES]],
            "games": data["totals"]["games"]}


def build(now=None):
    now = now or dt.datetime.now(db.CDMX)
    today = now.astimezone(db.CDMX).date()
    tonight = nights.night_of(now)
    errors = []
    data = {"tonight": tonight.isoformat(), "last_night": None, "month": None, "wanted": [],
            "trees": None, "shenanigans": None, "clips": None, "favorites": None, "database": db.enabled(), "errors": errors,
            "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}
    if not db.enabled():
        return data
    data["last_night"] = _safe("last night", lambda: last_night(tonight), errors)
    data["month"] = _safe("calendar", lambda: month(today), errors)
    data["wanted"] = _safe("most wanted", wanted, errors) or []
    data["trees"] = _safe("members", lambda: overview(today), errors)
    data["shenanigans"] = _safe("shenanigans", shenanigans.counts, errors)
    data["clips"] = _safe("clips", clips.count, errors)
    data["favorites"] = _safe("favorites", favorites, errors)
    return data


def home_data(now=None):
    """The home page JSON (cached 2 minutes; never raises)."""
    if now is not None:
        return build(now)
    with _lock:
        hit = _cache.get("home")
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    data = build()
    if not data["errors"]:
        with _lock:
            _cache["home"] = (time.time(), data)
    return data
