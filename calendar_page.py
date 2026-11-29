"""
Data for the game-night calendar (TreeBot v2.0, Phase 3.5):

  /calendar?month=YYYY-MM   and /api/calendar?month=YYYY-MM   one month, nights marked by
                                                              how many group games they had
  /night/<YYYY-MM-DD>       and /api/night/<YYYY-MM-DD>       who came, W-L-T, the matches,
                                                              the leaders and that night's awards

Everything comes from game_nights / night_attendance (nights.py fills them), so the night page
shows exactly what ggs posted. Only who came is shown, never who did not.
Each answer is cached CACHE_TTL seconds (the tables only change after an ingestion).
"""

import calendar
import datetime as dt
import re
import threading
import time

import db
import nights

CACHE_TTL = 120
ERRORS = {400: "That is not a date I understand 🌴 (use YYYY-MM or YYYY-MM-DD)",
          404: "No group games that night 🌴😴",
          503: "The calendar is unavailable right now 🌴🔥 try later"}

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


def build_month(first, nights_rows, today, bounds=(None, None)):
    """The month's JSON. nights_rows: db.calendar_month() output."""
    last_day = calendar.monthrange(first.year, first.month)[1]
    by_date = {r["date"]: r for r in nights_rows}
    days = []
    for d in range(1, last_day + 1):
        day = dt.date(first.year, first.month, d)
        r = by_date.get(day.isoformat())
        days.append({"date": day.isoformat(), "day": d,
                     "weekday": day.weekday(),                # Monday = 0
                     "games": r["games"] if r else 0,
                     "wins": r["wins"] if r else 0, "losses": r["losses"] if r else 0,
                     "ties": r["ties"] if r else 0, "players": r["players"] if r else 0,
                     "level": level(r["games"]) if r else 0,
                     "today": day == today, "future": day > today})
    played = [d for d in days if d["games"]]
    oldest, newest = bounds
    prev_m, next_m = shift_month(first, -1), shift_month(first, 1)
    return {
        "month": f"{first:%Y-%m}", "title": f"{first:%B %Y}",
        "prev": f"{prev_m:%Y-%m}" if not oldest or prev_m >= oldest.replace(day=1) else None,
        "next": f"{next_m:%Y-%m}" if next_m <= today.replace(day=1) else None,
        "first_weekday": first.weekday(), "days": days,
        "totals": {"nights": len(played), "games": sum(d["games"] for d in played),
                   "wins": sum(d["wins"] for d in played),
                   "losses": sum(d["losses"] for d in played),
                   "ties": sum(d["ties"] for d in played)},
        "first_night": oldest.isoformat() if oldest else None,
        "last_night": newest.isoformat() if newest else None,
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }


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
        "awards": (awards or {}).get("payload"),
        "prev": None, "next": None,
        "ggs": "said" if row.get("ggs_requested_at") else (
            "auto" if row.get("auto_posted_at") else None),
    }


def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


# ==============================
# With the database: (data, http status)
# ==============================
def _today():
    return dt.datetime.now(db.CDMX).date()


def month_data(month_text, today=None):
    today = today or _today()
    try:
        first = parse_month(month_text, today)
    except ValueError:
        return None, 400
    if not db.enabled():
        return None, 503
    try:
        def load():
            last = shift_month(first, 1) - dt.timedelta(days=1)
            return build_month(first, db.calendar_month(first, last), today, db.night_range())
        return _cached(("month", first, today), load), 200
    except Exception as e:
        _log(f"Calendar failed for {month_text!r}: {e!r}")
        return None, 503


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
            if not row or row["games"] <= 0:
                return None
            data = build_night(row, db.night_attendance(night_date), db.awards_for(night_date))
            prev_n = db.latest_night(night_date - dt.timedelta(days=1))
            next_n = db.next_night(night_date + dt.timedelta(days=1))
            data["prev"] = prev_n["night_date"].isoformat() if prev_n else None
            data["next"] = next_n["night_date"].isoformat() if next_n else None
            return data
        data = _cached(("night", night_date), load)
    except Exception as e:
        _log(f"Night page failed for {day_text!r}: {e!r}")
        return None, 503
    return (data, 200) if data else (None, 404)
