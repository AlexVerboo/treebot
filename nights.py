"""
Game nights: the one definition of "a night" for the whole bot (TreeBot v2.0, Phase 3.5).

awards.py, ggs_summary.py, morning_ggs.py and the /calendar and /night pages all use this
module, so the ggs recap, the 6 am recap and the night page always show the same thing.

A night is the Mexico City evening of night_date, from 16:00 to 10:00 the next morning (the
group plays roughly 8 pm - 2 am, so a session past midnight belongs to the evening it started).
Between 10:00 and 15:59 the clock still points at last night (night_of), but no match in that
gap belongs to any night.

A group game is a match with at least GGS_MIN_PLAYERS (default 2) members on the same team;
the members on that team are the "squad". Attendance = the members who played at least one
group game that night.

The game_nights row (migration 004) stores the recap, so the page, ggs and the 6 am post read
the same JSON. It is recomputed from the database only (never from Halo):
  - at the end of every ingestion (ingest.py), for the nights its window touched;
  - in the 6 am job (morning_ggs.py);
  - for the whole history with:  python nights.py --backfill --days 90

    python nights.py --night 2026-11-27     # recompute and print one night
    python nights.py --backfill --days 90   # recompute every night of the last 90 days
"""

import argparse
import datetime as dt
import os
import sys
from urllib.parse import quote

import db
import objective

CDMX = db.CDMX
START_HOUR, END_HOUR = 16, 10
LIST_GAMES = 15          # games listed in the GroupMe recap (the page lists all of them)


def log(msg):
    print(msg, flush=True)


def min_players():
    return int(os.getenv("GGS_MIN_PLAYERS") or 2)


def public_url():
    return (os.getenv("PUBLIC_URL") or "https://treesinspace.net").rstrip("/")


# ==============================
# The night window
# ==============================
def night_of(now):
    """Mexico City date of the evening that `now` belongs to."""
    local = now.astimezone(CDMX)
    return local.date() if local.hour >= START_HOUR else local.date() - dt.timedelta(days=1)


def window(night_date):
    """(start, end) in UTC of that night: 16:00 to 10:00 next day, Mexico City."""
    start = dt.datetime.combine(night_date, dt.time(START_HOUR), CDMX)
    end = dt.datetime.combine(night_date + dt.timedelta(days=1), dt.time(END_HOUR), CDMX)
    return start.astimezone(dt.timezone.utc), end.astimezone(dt.timezone.utc)


def in_window(when, night_date):
    start, end = window(night_date)
    return start <= when < end


def local_time(night_date, hour):
    """`hour`:00 Mexico City of the morning after night_date, in UTC."""
    return dt.datetime.combine(night_date + dt.timedelta(days=1), dt.time(hour),
                               CDMX).astimezone(dt.timezone.utc)


def counts_as_ggs(now, cutoff_hour=6):
    """A ggs counts for the 6 am rule only if said during the night and before 06:00."""
    night = night_of(now)
    start, _ = window(night)
    return start <= now < local_time(night, cutoff_hour)


def label(night_date):
    """'Fri Nov 27'"""
    return f"{night_date:%a %b} {night_date.day}"


def night_url(night_date):
    return f"{public_url()}/night/{night_date.isoformat()}"


def player_url(gamertag):
    return f"{public_url()}/player/{quote(gamertag)}"


# ==============================
# Group games and the recap (pure: tested without a database)
# ==============================
def group_games(matches, min_count=None):
    """[(match, squad players, outcome, team score, best other score)] for the group games of
    db.matches_since() rows."""
    need = min_players() if min_count is None else min_count
    out = []
    for m in matches:
        by_team = {}
        for p in m["players"]:
            by_team.setdefault(p["team_id"], []).append(p)
        if not by_team:
            continue
        team_id, squad = max(by_team.items(), key=lambda kv: len(kv[1]))
        if len(squad) < need:
            continue
        team = next((t for t in m["teams"] if t["team_id"] == team_id), None)
        others = [t for t in m["teams"] if t["team_id"] != team_id]
        outcome = team["outcome"] if team else squad[0]["outcome"]
        mine = (team["score"] or 0) if team else 0
        theirs = max(((t["score"] or 0) for t in others), default=0)
        out.append((m, squad, outcome, mine, theirs))
    return out


def summarize(matches, min_count=None):
    """The recap of one night, or None without group games. JSON-friendly:
    {games, wins, losses, ties, first_game_at, last_game_at,
     matches: [{match_id, start_time, map, mode, ranked, outcome, score}],
     players: [{xuid, gamertag, games, wins, kills, deaths, assists, damage}],
     leaders: [{key, emoji, label, gamertag, value, text}],
     objective: [{key, emoji, label, gamertag, value, text, games}]}  (objective.py)"""
    games = group_games(matches, min_count)
    if not games:
        return None
    rows, players = [], {}
    for m, squad, outcome, mine, theirs in games:
        rows.append({"match_id": str(m.get("match_id", "")),
                     "start_time": _iso(m.get("start_time")),
                     "map": m.get("map") or "?", "mode": m.get("mode") or "?",
                     "ranked": bool(m.get("ranked")),
                     "outcome": outcome if outcome in ("win", "tie") else "loss",
                     "score": f"{mine}-{theirs}"})
        for p in squad:
            t = players.setdefault(p["xuid"], {"xuid": str(p["xuid"]), "gamertag": p["gamertag"],
                                               "games": 0, "wins": 0, "kills": 0, "deaths": 0,
                                               "assists": 0, "damage": 0, "stat_games": 0})
            t["games"] += 1
            t["wins"] += outcome == "win"
            if p.get("kills") is None:          # match stored without stats for this player
                continue
            t["stat_games"] += 1
            t["kills"] += p["kills"] or 0
            t["deaths"] += p.get("deaths") or 0
            t["assists"] += p.get("assists") or 0
            t["damage"] += p.get("damage_dealt") or 0
    wins = sum(r["outcome"] == "win" for r in rows)
    ties = sum(r["outcome"] == "tie" for r in rows)
    plist = sorted(players.values(), key=lambda t: (-t["games"], t["gamertag"].lower()))
    return {"games": len(rows), "wins": wins, "ties": ties, "losses": len(rows) - wins - ties,
            "first_game_at": rows[0]["start_time"], "last_game_at": rows[-1]["start_time"],
            "matches": rows, "players": plist, "leaders": leaders(plist, len(rows)),
            "objective": objective.leaders(games)}


def game_rows(matches, min_count=None):
    """One row per group game for the night_games table (calendar filters, rival of the month):
    [{match_id, start_time, team_id, map, mode, outcome}]. Same games as summarize()."""
    out = []
    for m, squad, outcome, _mine, _theirs in group_games(matches, min_count):
        out.append({"match_id": str(m.get("match_id", "")), "start_time": m.get("start_time"),
                    "team_id": squad[0]["team_id"], "map": m.get("map"), "mode": m.get("mode"),
                    "outcome": outcome if outcome in ("win", "tie") else "loss"})
    return out


def _iso(value):
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def leaders(players, games):
    """Leaders by average per game (not totals, so playing more does not win), among the
    players who played at least half the night's group games. Same rules as ggs in v1."""
    need = max(1, (games + 1) // 2)
    regulars = [t for t in players if t["games"] >= need and t.get("stat_games", t["games"])]
    if not regulars:
        return []

    def pg(t, k):
        return t[k] / max(t.get("stat_games", t["games"]), 1)

    def kd(t):
        return t["kills"] / max(t["deaths"], 1)

    specs = [
        ("kills", "🔥", "Most kills", lambda t: pg(t, "kills"), "{:.1f}/game"),
        ("kd", "🎯", "Best K/D", kd, "{:.2f}"),
        ("assists", "🤝", "Most assists", lambda t: pg(t, "assists"), "{:.1f}/game"),
        ("damage", "💥", "Most damage", lambda t: pg(t, "damage"), "{:,.0f}/game"),
        ("deaths", "💀", "Most deaths", lambda t: pg(t, "deaths"), "{:.1f}/game"),
    ]
    out = []
    for key, emoji, name, fn, fmt in specs:
        best = max(regulars, key=fn)
        out.append({"key": key, "emoji": emoji, "label": name, "gamertag": best["gamertag"],
                    "xuid": best["xuid"], "value": round(fn(best), 2), "text": fmt.format(fn(best))})
    return out


def record(s):
    return f"{s['wins']}W - {s['losses']}L" + (f" - {s['ties']}T" if s["ties"] else "")


def recap_extras(night_date):
    """Extra lines of the ggs / 6 am recap: the Night awards, the Most Wanted line, the
    Shenanigans (perfect games, Hold the Flag, 69s) and the new clips, each block separated by a
    blank line. They never raise (they return [] on failure)."""
    import awards
    import clips
    import most_wanted
    import shenanigans
    blocks = [awards.recap_lines(night_date), most_wanted.night_sightings(night_date),
              shenanigans.night_lines(night_date), clips.recap_lines(night_date)]
    out = []
    for block in blocks:
        if block:
            out += ([""] if out else []) + list(block)
    return out


# Shorter mode names for the recap's game list (the site keeps the full ones)
SHORT_MODES = (("Capture the Flag", "CTF"), ("Assault: ", ""), ("King of the Hill", "KotH"))


def short_mode(mode):
    for long, short in SHORT_MODES:
        mode = (mode or "").replace(long, short)
    return mode.strip() or "?"


def short_label(label):
    """'Most kills' -> 'Kills', 'Best K/D' -> 'K/D' (the recap's leader lines)."""
    for prefix in ("Most ", "Best "):
        if label.startswith(prefix):
            label = label[len(prefix):]
            break
    return label[:1].upper() + label[1:]


def leader_text(ld):
    """'Hidan MX 24.3': the per-game value without '/game' (every leader is per game)."""
    text = ld["text"].replace("/game", "")
    return f"{ld['gamertag']} {text}" if " " not in text else f"{ld['gamertag']} ({text})"


def format_recap(night_date, s, intro=None, extra=None):
    """The GroupMe message (ggs and the 6 am post): title with the date, games, leaders, the
    Objective leaders in one line (nights saved before them have none), extra lines
    (recap_extras(): Night awards, Most Wanted...), link. Compact so a 15-game night with
    every block still fits in one GroupMe message (1000 characters)."""
    out = []
    if intro:
        out.append(intro)
    rec = record(s).replace(" - ", "-")
    out += [f"🌴 GGs — {label(night_date)} · {s['games']} games · {rec}", ""]
    rows = s["matches"]
    for g in rows[-LIST_GAMES:]:
        icon = "✅" if g["outcome"] == "win" else ("➖" if g["outcome"] == "tie" else "❌")
        ranked = " (Ranked)" if g["ranked"] else ""
        out.append(f"{icon} {short_mode(g['mode'])} · {g['map']}{ranked} {g['score']}")
    if len(rows) > LIST_GAMES:
        out.append(f"…and {len(rows) - LIST_GAMES} earlier games")
    if s["leaders"]:
        out.append("")
        for ld in s["leaders"]:
            tail = " — thanks for your sacrifice" if ld["key"] == "deaths" else ""
            out.append(f"{ld['emoji']} {short_label(ld['label'])}: {leader_text(ld)}{tail}")
    if s.get("objective"):
        items = [f"{ld['emoji']} {short_label(ld['label'])}: {leader_text(ld)}"
                 for ld in s["objective"]]
        out += [""] + [" · ".join(items[i:i + 3]) for i in range(0, len(items), 3)]
    if extra:
        out += [""] + list(extra)
    out += ["", f"Full night: {night_url(night_date)}"]
    return "\n".join(out)


# ==============================
# Database
# ==============================
def recompute(night_date):
    """Rebuilds the game_nights row and the attendance of one night from the stored matches.
    Returns the summary (None without group games)."""
    start, end = window(night_date)
    with db.night_lock(night_date):            # one writer per night (history block vs ingest)
        matches = db.matches_since(start, db.all_player_xuids(), until=end,
                                     with_mode_stats=True)
        summary = summarize(matches)
        db.save_night(night_date, summary, game_rows(matches) if summary else [])
    return summary


RECOMPUTE_CHUNK = 90   # nights read and written together by recompute_range


def recompute_range(since, until=None, chunk=None):
    """Recomputes every night with matches in [since, until), plus the nights that already have
    a row there (so a night whose games disappeared goes back to 0). Returns the dates.
    Works in chunks of nights: one query reads all their matches and one transaction saves
    them, under each night's advisory lock (same result as recompute() night by night, with
    a few round trips per chunk instead of several per night)."""
    until = until or dt.datetime.now(dt.timezone.utc)
    first, last = night_of(since), night_of(until)
    dates = sorted(set(db.night_dates_with_matches(first, last)) |
                   set(db.night_dates_saved(first, last)))
    if not dates:
        return dates
    xuids = db.all_player_xuids()
    chunk = chunk or RECOMPUTE_CHUNK
    for i in range(0, len(dates), chunk):
        part = dates[i:i + chunk]
        with db.nights_lock(part):
            start, end = window(part[0])[0], window(part[-1])[1]
            by_night = {}
            for m in db.matches_since(start, xuids, until=end, with_mode_stats=True):
                d = night_of(m["start_time"])
                if in_window(m["start_time"], d):
                    by_night.setdefault(d, []).append(m)
            rows = []
            for d in part:
                matches = by_night.get(d, [])
                summary = summarize(matches)
                rows.append((d, summary, game_rows(matches) if summary else []))
            db.save_nights(rows)
    return dates


def recompute_after_ingest(since, until=None):
    """Called by ingest.py. Never raises: a failure only alerts, the ingestion stays ok."""
    try:
        dates = recompute_range(since, until)
        log(f"Game nights recomputed: {len(dates)}"
            + (f" ({dates[0]} .. {dates[-1]})" if dates else ""))
        return dates
    except Exception as e:
        log(f"Could not recompute the game nights: {e!r}")
        import alerts
        alerts.send(f"Game nights recompute failed: {type(e).__name__}: {str(e)[:200]}",
                    key="nights")
        return None


def recap_night(now=None):
    """Which night ggs talks about: tonight if it has group games, otherwise the most recent
    night with group games. (night_date, summary) or (None, None)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    current = night_of(now)
    row = db.get_night(current)
    if row and row["games"] > 0 and row["summary"]:
        return current, row["summary"]
    latest = db.latest_night(current)
    if latest:
        return latest["night_date"], latest["summary"]
    return None, None


def parse_args(argv):
    p = argparse.ArgumentParser(description="Recompute the game nights from the database")
    p.add_argument("--night", type=dt.date.fromisoformat, default=None, help="YYYY-MM-DD")
    p.add_argument("--backfill", action="store_true", help="every night of the last --days")
    p.add_argument("--days", type=float, default=90)
    return p.parse_args(argv)


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    if not db.enabled():
        log("DATABASE_URL is not set: nothing to do.")
        sys.exit(0)
    try:
        if args.night:
            s = recompute(args.night)
            log(format_recap(args.night, s) if s else f"No group games on the night of {args.night}.")
        else:
            now = dt.datetime.now(dt.timezone.utc)
            dates = recompute_range(now - dt.timedelta(days=args.days), now)
            with_games = sum(1 for d in dates if (db.get_night(d) or {}).get("games"))
            log(f"Backfill: {len(dates)} nights recomputed, {with_games} with group games.")
    finally:
        db.close()
