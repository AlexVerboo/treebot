"""
Site search (TreeBot v2.0): /api/search?q=... feeds the search box in the top bar.

Groups, at most LIMIT results each: members, rivals, maps, modes and dates. Every result says
where it leads (url):
  member  -> /player/<gamertag>
  rival   -> declared on the "Most Wanted" sheet: its dossier on /blacklist;
             otherwise the calendar filtered by that rival (/calendar?rival=...)
  map     -> /calendar?map=...          mode -> /calendar?mode=...
  date    -> /night/<date> when the group played that night, otherwise that month's calendar;
             a month -> /calendar?month=YYYY-MM, a year -> /calendar?year=YYYY

Matching ignores case and spaces ("live fire" = "LiveFire") and tolerates typos with pg_trgm
(db.search): similarity >= SEARCH_MIN_SIMILARITY (default 0.3). Rivals only show when they
were met SEARCH_RIVAL_MIN_ENCOUNTERS+ times (default 5) in group games or are declared (also
by their nickname from the sheet). Queries shorter than 2 characters return nothing.

Dates understood: "2026-11-27", "2026-11", "2026", "nov 27", "27 nov", "november 27 2026",
"11/27", "november 2026", "november" (month names tolerate typos too). A date without a year
means the most recent one that already happened.
"""

import calendar
import datetime as dt
import difflib
import os
import re
import threading
import time
from urllib.parse import quote, urlencode

import db

MIN_CHARS = 2
LIMIT = 8
CACHE_TTL = 60
CACHE_MAX = 256

_cache = {}
_lock = threading.Lock()


def config():
    def num(name, default, cast):
        try:
            return cast(os.getenv(name) or default)
        except ValueError:
            return cast(default)
    return {"threshold": num("SEARCH_MIN_SIMILARITY", 0.3, float),
            "rival_min": num("SEARCH_RIVAL_MIN_ENCOUNTERS", 5, int)}


def normalize(q):
    """Lowercase, single spaces, trimmed."""
    return " ".join((q or "").lower().split())


def key(q):
    """Lowercase without spaces: what names are compared on."""
    return "".join((q or "").lower().split())


# ==============================
# Dates (pure)
# ==============================
_MONTHS = {}
for _i in range(1, 13):
    _MONTHS[calendar.month_name[_i].lower()] = _i
    _MONTHS[calendar.month_abbr[_i].lower()] = _i
_MONTHS["sept"] = 9


def _month_of(token):
    """Month number of a (possibly misspelled) month name, or None."""
    t = token.strip(".").lower()
    if len(t) < 3 or not t.isalpha():
        return None
    if t in _MONTHS:
        return _MONTHS[t]
    if len(t) < 4:                         # typos only against full names ("novmber")
        return None
    full = [calendar.month_name[i].lower() for i in range(1, 13)]
    hit = difflib.get_close_matches(t, full, n=1, cutoff=0.8)
    return _MONTHS[hit[0]] if hit else None


def _safe_date(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _recent(month, day, today):
    """The most recent month/day that is not in the future."""
    for y in (today.year, today.year - 1):
        d = _safe_date(y, month, day)
        if d and d <= today:
            return d
    return None


def parse_dates(q, today):
    """[("night", date) | ("month", date(y, m, 1)) | ("year", int)] for a query, or []."""
    text = normalize(q).replace(",", " ")
    text = re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1", text)
    out = []
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m:
        d = _safe_date(*map(int, m.groups()))
        return [("night", d)] if d else []
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    if m and 1 <= int(m.group(2)) <= 12:
        return [("month", dt.date(int(m.group(1)), int(m.group(2)), 1))]
    m = re.fullmatch(r"(\d{4})", text)
    if m and 2015 <= int(text) <= today.year + 1:
        return [("year", int(text))]
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", text)        # US style 11/27
    if m:
        mo, d, y = int(m.group(1)), int(m.group(2)), m.group(3)
        found = _safe_date(int(y), mo, d) if y else _recent(mo, d, today)
        return [("night", found)] if found else []
    tokens = text.split()
    if not 1 <= len(tokens) <= 3:
        return []
    month = None
    nums = []
    for t in tokens:
        if t.isdigit():
            nums.append(int(t))
            continue
        mo = _month_of(t)
        if mo is None or month is not None:
            return []
        month = mo
    if month is None:
        return []
    years = [n for n in nums if n >= 1000]
    days = [n for n in nums if 1 <= n <= 31]
    if len(nums) != len(years) + len(days) or len(years) > 1 or len(days) > 1:
        return []
    if days:
        found = (_safe_date(years[0], month, days[0]) if years
                 else _recent(month, days[0], today))
        if found:
            out.append(("night", found))
    elif years:
        out.append(("month", dt.date(years[0], month, 1)))
    else:                                         # "november": the last one that started
        y = today.year if month <= today.month else today.year - 1
        out.append(("month", dt.date(y, month, 1)))
    return out


def date_results(parsed, played):
    """Results for parse_dates() output. played: {date: group games} (db.nights_on)."""
    out = []
    for kind, value in parsed:
        if kind == "night":
            label = f"{value:%a %b} {value.day}, {value.year}"
            if played.get(value):
                n = played[value]
                out.append({"kind": "night", "label": label,
                            "sub": f"Game night · {n} group game{'' if n == 1 else 's'}",
                            "url": f"/night/{value.isoformat()}"})
            else:
                out.append({"kind": "month", "label": label,
                            "sub": f"No group games that night · open {value:%B %Y}",
                            "url": f"/calendar?month={value:%Y-%m}"})
        elif kind == "month":
            out.append({"kind": "month", "label": f"{value:%B %Y}", "sub": "Calendar · month",
                        "url": f"/calendar?month={value:%Y-%m}"})
        else:
            out.append({"kind": "year", "label": str(value), "sub": "Calendar · year",
                        "url": f"/calendar?year={value}"})
    return out


# ==============================
# Results (pure: rows from db.search)
# ==============================
def anchor(gamertag):
    """Id of a nemesis dossier on /blacklist (blacklist.html uses the same rule)."""
    return "nemesis-" + re.sub(r"[^a-z0-9]", "", (gamertag or "").lower())


def build(rows, dates=(), limit=LIMIT, digits=True):
    """{"groups": [{key, label, results: [{kind, label, sub, url}]}]} (only non-empty groups)."""
    members = [{"kind": "member", "label": p["gamertag"],
                "sub": ("Member" if p["active"] else "Former member")
                + (f" · {p['nights']} game night{'' if p['nights'] == 1 else 's'}"
                   if p["nights"] else ""),
                "url": f"/player/{quote(p['gamertag'])}"} for p in rows.get("players", [])]

    rivals, seen = [], set()
    for n in rows.get("nemeses", []):        # declared first (also found by their nickname)
        seen.add(n["xuid"] or n["gamertag"].lower())
        alias = f" “{n['alias']}”" if n.get("alias") else ""
        rivals.append({"kind": "rival", "label": n["gamertag"] + alias,
                       "sub": "On our Black List", "url": f"/blacklist#{anchor(n['gamertag'])}",
                       "calendar_url": ("/calendar?" + urlencode({"rival": n["gamertag"]}))
                       if n["xuid"] else None, "sim": n["sim"]})
    for r in rows.get("rivals", []):
        if r["xuid"] in seen:
            continue
        seen.add(r["xuid"])
        cal = "/calendar?" + urlencode({"rival": r["gamertag"]})
        rivals.append({"kind": "rival", "label": r["gamertag"],
                       "sub": f"{'On our Black List' if r['declared'] else 'Rival'} · "
                              f"{r['encounters']} encounter{'' if r['encounters'] == 1 else 's'}",
                       "url": f"/blacklist#{anchor(r['gamertag'])}" if r["declared"] else cal,
                       "calendar_url": cal, "sim": r["sim"]})
    rivals.sort(key=lambda r: -r.pop("sim"))

    def names(kind, items, label):
        return [{"kind": kind, "label": x["name"],
                 "sub": f"{label} · {x['games']} group game{'' if x['games'] == 1 else 's'}",
                 "url": "/calendar?" + urlencode({kind: x["name"]})} for x in items]

    groups = [("members", "Members", members), ("rivals", "Rivals", rivals),
              ("maps", "Maps", names("map", rows.get("maps", []), "Map")),
              ("modes", "Modes", names("mode", rows.get("modes", []), "Mode"))]
    dates = list(dates)
    if dates:                              # a query that looks like a date: dates first
        groups.insert(0 if digits else len(groups), ("dates", "Dates", dates))
    return {"groups": [{"key": k, "label": lbl, "results": res[:limit]}
                       for k, lbl, res in groups if res]}


# ==============================
# With the database
# ==============================
def _today():
    return dt.datetime.now(db.CDMX).date()


def run(q, today=None):
    """(json, http status)."""
    text = normalize(q)[:64]
    k = key(text)
    out = {"query": text, "groups": []}
    if len(k) < MIN_CHARS:
        return out, 200
    if not db.enabled():
        return {**out, "error": "Search is unavailable right now"}, 503
    today = today or _today()
    ck = (k, text, today)
    with _lock:
        hit = _cache.get(ck)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1], 200
    try:
        cfg = config()
        parsed = parse_dates(text, today)
        played = db.nights_on([v for kind, v in parsed if kind == "night"])
        rows = db.search(text, cfg["threshold"], LIMIT, cfg["rival_min"])
        data = {**out, **build(rows, date_results(parsed, played),
                                digits=any(c.isdigit() for c in text))}
    except Exception as e:
        print(f"Search failed for {text!r}: {e!r}", flush=True)
        return {**out, "error": "Search is unavailable right now"}, 503
    with _lock:
        if len(_cache) >= CACHE_MAX:
            _cache.clear()
        _cache[ck] = (time.time(), data)
    return data, 200


def clear_cache():
    with _lock:
        _cache.clear()
