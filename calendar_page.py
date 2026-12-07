"""
Data for the game-night calendar (TreeBot v2.0, Phase 3.5):

  /calendar?month=YYYY-MM   and /api/calendar?month=YYYY-MM   one month, nights marked by
                                                              how many group games they had,
                                                              who came that month (🌲 Iron Tree)
                                                              and, once it is over, its recap
  /calendar?year=YYYY       and /api/calendar?year=YYYY       the 12 months as a heat map
  /night/<YYYY-MM-DD>       and /api/night/<YYYY-MM-DD>       who came, W-L-T, the matches,
                                                              the leaders and that night's awards

Filters (both views, kept in the URL so a link can be shared):
  player=<gamertag>  once or twice; twice = the nights they played together (same team)
  rival=<gamertag or nickname>   only encounters: the rival on the other team in a group game
  map=<name>  mode=<name>        result=won|lost|any (won = more W than L in those games)
  min_games=<n>                  at least n of those games that night
A night passes when, counting only its group games that pass player / rival / map / mode, it
has min_games (default 1) and the result asked. Nights that do not pass are drawn dimmed and the
totals at the top only add the ones that pass (and only their games).

Everything comes from game_nights / night_attendance (nights.py fills them), so the night page
shows exactly what ggs posted. Only who came is shown, never who did not.
Each answer is cached CACHE_TTL seconds (the tables only change after an ingestion).
"""

import calendar
import datetime as dt
import re
import threading
import time
from urllib.parse import urlencode

import attendance
import clips
import db
import mcc_site
import nights
import roots_h5

CACHE_TTL = 120
ERRORS = {400: "That is not a date I understand 🌴 (use YYYY-MM or YYYY-MM-DD)",
          404: "No group games that night 🌴😴",
          503: "The calendar is unavailable right now 🌴🔥 try later"}
FILTER_ERRORS = {400: "That filter does not make sense to me 🌴 (check the link)",
                 404: "I don't know that Tree or rival 🌴 (check the spelling)"}
RESULTS = ("any", "won", "lost")

_cache = {}
_lock = threading.Lock()


def _cached(key, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    value = fn()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def clear_cache():
    with _lock:
        _cache.clear()


def _log(msg):
    print(msg, flush=True)


# ==============================
# Pure helpers
# ==============================
def parse_month(text, today):
    """'2026-11' -> date(2026, 11, 1). Empty -> this month. ValueError if malformed."""
    if not text:
        return today.replace(day=1)
    m = re.fullmatch(r"(\d{4})-(\d{2})", text.strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise ValueError(text)
    return dt.date(int(m.group(1)), int(m.group(2)), 1)


def shift_month(first, n):
    y, mo = divmod(first.year * 12 + first.month - 1 + n, 12)
    return dt.date(y, mo + 1, 1)


def level(games):
    """Intensity 1-4 for the calendar cell (0 = no group games)."""
    if games <= 0:
        return 0
    if games <= 2:
        return 1
    if games <= 5:
        return 2
    if games <= 9:
        return 3
    return 4


def _day(day, r, today):
    return {"date": day.isoformat(), "day": day.day,
            "weekday": day.weekday(),                # Monday = 0
            "games": r["games"] if r else 0,
            "wins": r["wins"] if r else 0, "losses": r["losses"] if r else 0,
            "ties": r["ties"] if r else 0, "players": r["players"] if r else 0,
            "level": level(r["games"]) if r else 0,
            "today": day == today, "future": day > today}


def _totals(rows):
    return {"nights": len(rows), "games": sum(d["games"] for d in rows),
            "wins": sum(d["wins"] for d in rows), "losses": sum(d["losses"] for d in rows),
            "ties": sum(d["ties"] for d in rows)}


def apply_filters(days, filtered, f):
    """Marks each day with "match" (passes the filters) and "f" (its filtered games) and returns
    the totals of the matching nights. filtered: db.calendar_filtered() rows, or None when only
    result / min_games are set (they apply to the night's own numbers)."""
    by_date = None if filtered is None else {r["date"]: r for r in filtered}
    passed = []
    for d in days:
        if not d["games"]:
            d["match"], d["f"] = False, None
            continue
        r = d if by_date is None else by_date.get(d["date"])
        r = {k: r[k] for k in ("games", "wins", "losses", "ties")} if r else None
        ok = r is not None and night_passes(r, f)
        d["match"], d["f"] = ok, (r if ok else None)
        d["f_level"] = level(r["games"]) if ok else 0
        if ok:
            passed.append(r)
    return _totals(passed)


def build_month(first, nights_rows, today, bounds=(None, None), filtered=None, f=None):
    """The month's JSON. nights_rows: db.calendar_month() output. With active filters f, the
    days carry match / f and the totals only count the nights that pass."""
    last_day = calendar.monthrange(first.year, first.month)[1]
    by_date = {r["date"]: r for r in nights_rows}
    days = [_day(dt.date(first.year, first.month, d), by_date.get(
        dt.date(first.year, first.month, d).isoformat()), today) for d in range(1, last_day + 1)]
    played = [d for d in days if d["games"]]
    totals = _totals(played)
    if f and is_active(f):
        totals = apply_filters(days, filtered, f)
    oldest, newest = bounds
    prev_m, next_m = shift_month(first, -1), shift_month(first, 1)
    return {
        "view": "month",
        "month": f"{first:%Y-%m}", "title": f"{first:%B %Y}", "year": first.year,
        "prev": f"{prev_m:%Y-%m}" if not oldest or prev_m >= oldest.replace(day=1) else None,
        "next": f"{next_m:%Y-%m}" if next_m <= today.replace(day=1) else None,
        "first_weekday": first.weekday(), "days": days,
        "totals": totals,
        "first_night": oldest.isoformat() if oldest else None,
        "last_night": newest.isoformat() if newest else None,
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }


def build_year(year, nights_rows, today, bounds=(None, None), filtered=None, f=None):
    """The year's JSON: 12 months of days (same intensity scale as the month view)."""
    by_date = {r["date"]: r for r in nights_rows}
    months, all_days = [], []
    for mo in range(1, 13):
        first = dt.date(year, mo, 1)
        n = calendar.monthrange(year, mo)[1]
        days = [_day(dt.date(year, mo, d), by_date.get(dt.date(year, mo, d).isoformat()), today)
                for d in range(1, n + 1)]
        all_days += days
        months.append({"month": f"{first:%Y-%m}", "title": f"{first:%B}", "short": f"{first:%b}",
                       "first_weekday": first.weekday(), "days": days,
                       "future": first > today})
    active = bool(f and is_active(f))
    if active:
        totals = apply_filters(all_days, filtered, f)
        for m in months:
            m["totals"] = _totals([d["f"] for d in m["days"] if d.get("match")])
    else:
        totals = _totals([d for d in all_days if d["games"]])
        for m in months:
            m["totals"] = _totals([d for d in m["days"] if d["games"]])
    oldest, newest = bounds
    return {
        "view": "year", "year": year, "title": str(year),
        "month": f"{year}-{today.month:02d}" if year == today.year else f"{year}-01",
        "prev": str(year - 1) if oldest and oldest.year < year else None,
        "next": str(year + 1) if year < today.year else None,
        "months": months, "totals": totals,
        "first_night": oldest.isoformat() if oldest else None,
        "last_night": newest.isoformat() if newest else None,
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }


# ---------- filters (pure) ----------
def _getlist(args, name):
    if hasattr(args, "getlist"):
        return args.getlist(name)
    v = args.get(name)
    return v if isinstance(v, (list, tuple)) else ([v] if v else [])


def parse_filters(args):
    """Filters from the query string (request.args or a dict). ValueError when malformed."""
    players, seen = [], set()
    for v in _getlist(args, "player"):
        for name in str(v).split(","):
            name = " ".join(name.split())
            if name and name.lower() not in seen:
                seen.add(name.lower())
                players.append(name)
    if len(players) > 2:
        raise ValueError("at most two players")
    one = lambda n: " ".join(str(args.get(n) or "").split())[:64] or None
    result = (one("result") or "any").lower()
    if result not in RESULTS:
        raise ValueError(f"result must be one of {RESULTS}")
    min_games = one("min_games")
    if min_games is not None:
        if not min_games.isdigit() or not 1 <= int(min_games) <= 200:
            raise ValueError("min_games must be a number from 1")
        min_games = int(min_games)
    return {"player": players, "rival": one("rival"), "map": one("map"), "mode": one("mode"),
            "result": result, "min_games": min_games}


def is_active(f):
    return bool(f["player"] or f["rival"] or f["map"] or f["mode"] or f["result"] != "any"
                or f["min_games"])


def game_filters(f):
    """Whether the filters look inside the games (player, rival, map, mode)."""
    return bool(f["player"] or f["rival"] or f["map"] or f["mode"])


def night_passes(r, f):
    """r: a night's games / wins / losses (already counting only the filtered games)."""
    if r["games"] < (f.get("min_games") or 1):
        return False
    if f.get("result") == "won":
        return r["wins"] > r["losses"]
    if f.get("result") == "lost":
        return r["losses"] > r["wins"]
    return True


def query_string(f):
    """The filters as a query string ('' without filters), for links that keep them."""
    pairs = [("player", p) for p in f["player"]]
    pairs += [(k, f[k]) for k in ("rival", "map", "mode") if f[k]]
    if f["result"] != "any":
        pairs.append(("result", f["result"]))
    if f["min_games"]:
        pairs.append(("min_games", str(f["min_games"])))
    return urlencode(pairs)


def describe(f):
    """Chips for the active filters: [{key, value, text}]."""
    out = []
    if len(f["player"]) == 2:
        out.append({"key": "player", "value": None,
                    "text": f"{f['player'][0]} + {f['player'][1]} together"})
    elif f["player"]:
        out.append({"key": "player", "value": None, "text": f"with {f['player'][0]}"})
    if f["rival"]:
        out.append({"key": "rival", "value": f["rival"], "text": f"vs {f['rival']}"})
    if f["map"]:
        out.append({"key": "map", "value": f["map"], "text": f"on {f['map']}"})
    if f["mode"]:
        out.append({"key": "mode", "value": f["mode"], "text": f["mode"]})
    if f["result"] != "any":
        out.append({"key": "result", "value": f["result"],
                    "text": "nights won" if f["result"] == "won" else "nights lost"})
    if f["min_games"]:
        out.append({"key": "min_games", "value": f["min_games"],
                    "text": f"{f['min_games']}+ games"})
    return out


def build_night(row, attendance, awards):
    """The night's JSON. row: db.get_night(); attendance: db.night_attendance()."""
    s = row["summary"] or {}
    night_date = row["night_date"]
    stats = {p["xuid"]: p for p in s.get("players", [])}
    who = []
    for a in attendance:
        p = stats.get(a["xuid"], {})
        g = p.get("stat_games") or 0
        who.append({"gamertag": a["gamertag"], "gamerpic": a["gamerpic"], "games": a["games"],
                    "wins": p.get("wins", 0),
                    "kd": round(p["kills"] / max(p["deaths"], 1), 2) if g else None,
                    "kills_pg": round(p["kills"] / g, 1) if g else None})
    return {
        "date": night_date.isoformat(), "title": nights.label(night_date),
        "games": row["games"], "wins": row["wins"], "losses": row["losses"],
        "ties": row["ties"], "record": nights.record(row),
        "first_game_at": _iso(row["first_game_at"]), "last_game_at": _iso(row["last_game_at"]),
        "attendance": who, "matches": s.get("matches", []), "leaders": s.get("leaders", []),
        "objective": s.get("objective", []),
        "awards": (awards or {}).get("payload"),
        "prev": None, "next": None,
        "ggs": "said" if row.get("ggs_requested_at") else (
            "auto" if row.get("auto_posted_at") else None),
    }


def media_night(night_date, media):
    """A night with no group games but with clips or captures (e.g. a Halo 5 or MCC night)."""
    return {
        "date": night_date.isoformat(), "title": nights.label(night_date), "media_only": True,
        "games": 0, "wins": 0, "losses": 0, "ties": 0, "record": "0-0",
        "first_game_at": None, "last_game_at": None, "attendance": [], "matches": [],
        "leaders": [], "objective": [], "awards": None, "prev": None, "next": None, "ggs": None, "clips": media,
    }


def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


# ==============================
# With the database: (data, http status)
# ==============================
def _today():
    return dt.datetime.now(db.CDMX).date()


class UnknownName(LookupError):
    pass


def resolve(f):
    """Gamertags / names -> what the SQL needs, with the names as stored (canonical).
    Raises UnknownName."""
    out = {"players": [], "rival": None, "map": f["map"], "mode": f["mode"]}
    names = []
    for name in f["player"]:
        p = db.find_player(name)
        if p is None:
            raise UnknownName(name)
        out["players"].append(p[0])
        names.append(p[1])
    rival_name = None
    if f["rival"]:
        x = db.find_rival_xuid(f["rival"])
        if x is None:
            raise UnknownName(f["rival"])
        out["rival"] = x
        rival_name = db.rival_name(x) or f["rival"]
    return out, {**f, "player": names, "rival": rival_name}


def options():
    """Choices for the filter form (cached: the stored nights only change after an ingestion)."""
    import search
    return _cached(("options",), lambda: db.filter_options(search.config()["rival_min"]))


def _filters_json(f):
    return {**f, "active": is_active(f), "query": query_string(f), "chips": describe(f)}


def _bounds():
    """(oldest, newest) night with group games in Infinite, MCC or Halo 5 (back to 2015)."""
    first, last = db.night_range()
    totals = (mcc_site.snapshot() or {}).get("totals") or {}
    h5 = roots_h5.chapter() or {}
    h5_days = sorted((h5.get("calendar_days") or {}).keys())
    for a, b in ((totals.get("first_night"), totals.get("last_night")),
                 (h5_days[0] if h5_days else None, h5_days[-1] if h5_days else None)):
        if a:
            a, b = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
            first = min(first, a) if first else a
            last = max(last, b) if last else b
    return first, last


def _add_other_games(days, first, last):
    """Marks the days with an MCC night or a Halo 5 group day (own colors on the page).
    Returns (MCC nights, Halo 5 days)."""
    md = mcc_site.calendar_days(mcc_site.snapshot(), first, last)
    hd = roots_h5.calendar_range(first, last)
    for d in days:
        d["mcc"] = md.get(d["date"])
        d["h5"] = hd.get(d["date"])
    return len(md), len(hd)


def _bounds_and_rows(first, last, f):
    rows = db.calendar_month(first, last)
    filtered = None
    canon = f
    if is_active(f) and game_filters(f):
        sql_f, canon = resolve(f)
        filtered = db.calendar_filtered(first, last, sql_f)
    return rows, filtered, canon


def _month_extras(first, today):
    """Attendance of the month (only who came), the Iron Tree and, once the month is over, the
    same recap the bot posts on the 1st."""
    import monthly_recap
    last = shift_month(first, 1) - dt.timedelta(days=1)
    table, iron = attendance.month_attendance(first, last)
    recap = monthly_recap.compute(first) if shift_month(first, 1) <= today else None
    return {"attendance": [{"gamertag": e["gamertag"], "nights": e["nights"], "games": e["games"]}
                           for e in table],
            "iron_tree": iron, "recap": recap}


def month_data(month_text, today=None, args=None):
    """(json, status) of the month view. args: the query string (filters)."""
    today = today or _today()
    try:
        first = parse_month(month_text, today)
        f = parse_filters(args or {})
    except ValueError:
        return None, 400
    if not db.enabled():
        return None, 503
    try:
        def load():
            last = shift_month(first, 1) - dt.timedelta(days=1)
            rows, filtered, canon = _bounds_and_rows(first, last, f)
            data = build_month(first, rows, today, _bounds(), filtered, canon)
            data.update(_month_extras(first, today))
            data["mcc_nights"], data["h5_days"] = _add_other_games(data["days"], first, last)
            clip_days = clips.days(first, last)          # 🎬 on the days with clips
            import shenanigans
            shen_days = shenanigans.calendar_days(first, last)   # 🏳️🚩😏 on those nights
            for d in data["days"]:
                d["clips"] = clip_days.get(d["date"], 0)
                d["shenanigans"] = shen_days.get(d["date"], [])
            data["filters"] = _filters_json(canon)
            data["options"] = options()
            return data
        return _cached(("month", first, today, query_string(f)), load), 200
    except UnknownName:
        return None, 404
    except Exception as e:
        _log(f"Calendar failed for {month_text!r}: {e!r}")
        return None, 503


def parse_year(text, today):
    if not re.fullmatch(r"\d{4}", (text or "").strip()) or not 2000 <= int(text) <= today.year + 1:
        raise ValueError(text)
    return int(text)


def year_data(year_text, today=None, args=None):
    """(json, status) of the year view."""
    today = today or _today()
    try:
        year = parse_year(year_text, today)
        f = parse_filters(args or {})
    except ValueError:
        return None, 400
    if not db.enabled():
        return None, 503
    try:
        def load():
            rows, filtered, canon = _bounds_and_rows(dt.date(year, 1, 1), dt.date(year, 12, 31), f)
            data = build_year(year, rows, today, _bounds(), filtered, canon)
            data["mcc_nights"], data["h5_days"] = _add_other_games(
                [d for m in data["months"] for d in m["days"]], dt.date(year, 1, 1), dt.date(year, 12, 31))
            for m in data["months"]:
                m["mcc_nights"] = sum(1 for d in m["days"] if d.get("mcc"))
                m["h5_days"] = sum(1 for d in m["days"] if d.get("h5"))
            data["filters"] = _filters_json(canon)
            data["options"] = options()
            return data
        return _cached(("year", year, today, query_string(f)), load), 200
    except UnknownName:
        return None, 404
    except Exception as e:
        _log(f"Calendar failed for year {year_text!r}: {e!r}")
        return None, 503


def calendar_data(args, today=None):
    """/calendar and /api/calendar: ?month= wins over ?year=; neither = this month."""
    if args.get("year") and not args.get("month"):
        return year_data(args.get("year"), today, args)
    return month_data(args.get("month"), today, args)


def error_text(status, args=None):
    """Message for a calendar error page / JSON."""
    if status == 404:
        return FILTER_ERRORS[404]
    if status == 400 and args is not None:
        try:
            parse_filters(args)
        except ValueError:
            return FILTER_ERRORS[400]
    return ERRORS.get(status, "")


def night_data(day_text):
    try:
        night_date = dt.date.fromisoformat((day_text or "").strip())
    except ValueError:
        return None, 400
    if not db.enabled():
        return None, 503
    try:
        def load():
            row = db.get_night(night_date)
            media = clips.for_night(night_date)
            if not row or row["games"] <= 0:
                # no group games, but clips or captures were added to that night: show just them
                if not media:
                    return None
                data = media_night(night_date, media)
            else:
                data = build_night(row, db.night_attendance(night_date), db.awards_for(night_date))
                data["clips"] = media
            import shenanigans
            data["shenanigans"] = shenanigans.night_marks(night_date)   # {match_id: [kind]}
            prev_n = db.latest_night(night_date - dt.timedelta(days=1))
            next_n = db.next_night(night_date + dt.timedelta(days=1))
            data["prev"] = prev_n["night_date"].isoformat() if prev_n else None
            data["next"] = next_n["night_date"].isoformat() if next_n else None
            m = mcc_site.night_summary(night_date)      # the same night in MCC, if any
            data["mcc"] = ({k: m[k] for k in ("date", "games", "wins", "losses", "splits", "trees")}
                           if m else None)
            h = roots_h5.day_summary(night_date)            # a Halo 5 group day that date, if any
            data["h5"] = {**h, "date": night_date.isoformat()} if h else None
            return data
        data = _cached(("night", night_date), load)
    except Exception as e:
        _log(f"Night page failed for {day_text!r}: {e!r}")
        return None, 503
    return (data, 200) if data else (None, 404)
