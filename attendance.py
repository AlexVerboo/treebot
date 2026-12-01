"""
Streaks and attendance (TreeBot v2.0): who keeps showing up to game night.

  - A group night is a night with group games (nights.py: 2+ members on the same team).
  - A member's streak is how many group nights in a row they came to. A night nobody played is
    not a group night, so it never breaks a streak (the group skipping Tuesday breaks nobody's).
  - Current streak: the run that includes the latest group night (0 if they were not there).
    Longest streak: the longest run in the stored history; between two equally long runs, the
    most recent one.
  - 🌲 Iron Tree of a month: the member who came the most nights; ties go to the one with more
    group games that month; if they are still tied, they share it.

Everything is computed from night_attendance / game_nights (a year is a few thousand rows), so
nothing new is stored. Only who came is ever listed, never who did not.
"""

import datetime as dt
from collections import OrderedDict

import db


# ==============================
# Pure helpers
# ==============================
def streaks(group_nights, attended):
    """group_nights: every night with group games, oldest first; attended: the dates this member
    came. {current, current_from, longest, longest_from, longest_to} (dates or None)."""
    cur, cur_from = 0, None
    best, best_from, best_to = 0, None, None
    for d in group_nights:
        if d in attended:
            if cur == 0:
                cur_from = d
            cur += 1
            if cur >= best:                       # >=: the most recent of equal runs
                best, best_from, best_to = cur, cur_from, d
        else:
            cur, cur_from = 0, None
    return {"current": cur, "current_from": cur_from, "longest": best,
            "longest_from": best_from, "longest_to": best_to}


def all_streaks(group_nights, history):
    """history: db.attendance_history() rows. {xuid: {gamertag, active, **streaks}}."""
    seen = OrderedDict()
    for h in history:
        e = seen.setdefault(h["xuid"], {"gamertag": h["gamertag"], "active": h["active"],
                                        "dates": set()})
        e["dates"].add(h["night_date"])
    return {x: {"xuid": x, "gamertag": e["gamertag"], "active": e["active"],
                **streaks(group_nights, e["dates"])} for x, e in seen.items()}


def longest_active(group_nights, history, minimum=2):
    """The best current streaks: (length, [gamertags]) or (0, []) when nobody has `minimum`."""
    s = all_streaks(group_nights, history).values()
    best = max((e["current"] for e in s), default=0)
    if best < minimum:
        return 0, []
    return best, sorted((e["gamertag"] for e in s if e["current"] == best), key=str.lower)


def month_table(history):
    """Attendance of a period (db.attendance_history rows): [{xuid, gamertag, nights, games}],
    most nights first, then most group games, then name. Only who came."""
    by = OrderedDict()
    for h in history:
        e = by.setdefault(h["xuid"], {"xuid": h["xuid"], "gamertag": h["gamertag"],
                                      "nights": 0, "games": 0})
        e["nights"] += 1
        e["games"] += h["games"]
    return sorted(by.values(), key=lambda e: (-e["nights"], -e["games"], e["gamertag"].lower()))


def iron_tree(table):
    """🌲 Iron Tree from month_table(): {gamertags: [...], nights, games} or None."""
    if not table:
        return None
    top = (table[0]["nights"], table[0]["games"])
    names = [e["gamertag"] for e in table if (e["nights"], e["games"]) == top]
    return {"gamertags": names, "nights": top[0], "games": top[1]}


def month_series(dates_games, today, months=12):
    """Nights (and group games) per month for the last `months` months, oldest first.
    dates_games: {night_date: games}."""
    first = today.replace(day=1)
    out = []
    for i in range(months - 1, -1, -1):
        y, m = divmod(first.year * 12 + first.month - 1 - i, 12)
        key = f"{y:04d}-{m + 1:02d}"
        ds = [d for d in dates_games if f"{d:%Y-%m}" == key]
        out.append({"month": key, "label": dt.date(y, m + 1, 1).strftime("%b"),
                    "nights": len(ds), "games": sum(dates_games[d] for d in ds)})
    return out


def names(gamertags, limit=3):
    """'A', 'A & B', 'A, B & C', 'A, B, C & 2 more'."""
    g = list(gamertags)
    if len(g) > limit:
        return ", ".join(g[:limit]) + f" & {len(g) - limit} more"
    if len(g) <= 1:
        return g[0] if g else ""
    return ", ".join(g[:-1]) + " & " + g[-1]


def _iso(d):
    return d.isoformat() if d else None


# ==============================
# With the database
# ==============================
def player_summary(xuid, today):
    """Streaks and nights per month (last 12 months) of one member, for the player page."""
    group = db.group_night_dates()
    mine = {h["night_date"]: h["games"] for h in db.attendance_history(xuid=xuid)}
    s = streaks(group, set(mine))
    return {"current": s["current"], "current_from": _iso(s["current_from"]),
            "longest": s["longest"], "longest_from": _iso(s["longest_from"]),
            "longest_to": _iso(s["longest_to"]), "total_nights": len(mine),
            "last_night": _iso(max(mine)) if mine else None,
            "months": month_series(mine, today)}


def month_attendance(first, last):
    """(table, iron tree) of the nights in [first, last]."""
    table = month_table(db.attendance_history(until=last, since=first))
    return table, iron_tree(table)
