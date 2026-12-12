"""
Monthly recap: on the 1st, a short and positive post about last month (TreeBot v2.0).

    python monthly_recap.py                         # the morning job: last month, days 1-3 only
    python monthly_recap.py --dry-run               # print last month's recap; posts nothing
    python monthly_recap.py --dry-run --month 2026-11
    python monthly_recap.py --post --month 2026-11  # post that month by hand (any day)

What it says (all from the database, never from Halo):
  🎮 nights, group games, W-L-T and win %       🏆 best night (most wins; tie: fewer losses)
  ⏱️ longest night (most games)                 🌲 Iron Tree (attendance.py)
  👑 most MVPs (Night awards of the month)      🔥 longest active streak at the end of the month
  🎯 rival met the most that month, with the group's record against them
  and a link to PUBLIC_URL/calendar?month=YYYY-MM. The calendar shows the same recap once the
  month is over (calendar_page.py), so the post and the page always agree.

When:
  - The "morning" run of "Ingest matches" (06:00 Mexico City) runs this script after the 6 am
    ggs recap when the repository variable MONTHLY_RECAP is 1. On day 1 it posts last month.
    If that run failed or the code arrived late, the next mornings try again, up to day
    MONTHLY_RECAP_MAX_DAY (default 3) of the month; after that the automatic post gives up.
  - "Database" workflow: recap-preview (dry run) and recap-post (posts a given month on any
    day, e.g. November after the 3rd of December).
  - Never twice: the month is reserved in monthly_recaps first and only the run that reserved
    it posts. If GroupMe fails the reservation is released so a later run can post.

Environment:
  DATABASE_URL, GROUPME_BOT_ID, PUBLIC_URL
  MONTHLY_RECAP=1            turns on the automatic post (manual --post does not need it)
  MONTHLY_RECAP_MAX_DAY      default 3
"""

import argparse
import datetime as dt
import os
import re
import sys
from collections import Counter

import requests

import alerts
import attendance
import db
import nights

RIVAL_MIN_ENCOUNTERS = 3       # a rival met only once or twice is not "the rival of the month"


def log(msg):
    print(msg, flush=True)


def enabled():
    return os.getenv("MONTHLY_RECAP", "").strip().lower() in ("1", "true", "yes", "on")


def max_day():
    try:
        return max(1, int(os.getenv("MONTHLY_RECAP_MAX_DAY") or 3))
    except ValueError:
        return 3


def month_first(text):
    """'2026-11' -> date(2026, 11, 1). ValueError if malformed."""
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", (text or "").strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise ValueError(f"not a month: {text!r} (use YYYY-MM)")
    return dt.date(int(m.group(1)), int(m.group(2)), 1)


def shift(first, n):
    y, mo = divmod(first.year * 12 + first.month - 1 + n, 12)
    return dt.date(y, mo + 1, 1)


def month_last(first):
    return shift(first, 1) - dt.timedelta(days=1)


def previous_month(today):
    return shift(today.replace(day=1), -1)


def month_url(first):
    return f"{nights.public_url()}/calendar?month={first:%Y-%m}"


# ==============================
# Pure: the numbers and the message
# ==============================
def build(first, rows, table, mvps, streak, rival):
    """The recap's payload (JSON-friendly) or None without group games.
    rows: db.calendar_month(); table: attendance.month_table(); mvps: [gamertag per award];
    streak: (length, [gamertags]); rival: db.top_rivals_between() row or None."""
    if not rows:
        return None
    games = sum(r["games"] for r in rows)
    wins = sum(r["wins"] for r in rows)
    losses = sum(r["losses"] for r in rows)
    ties = sum(r["ties"] for r in rows)
    by_date = lambda r: dt.date.fromisoformat(r["date"]).toordinal()
    best = max(rows, key=lambda r: (r["wins"], -r["losses"], -by_date(r)))
    longest = max(rows, key=lambda r: (r["games"], r["wins"], -by_date(r)))
    iron = attendance.iron_tree(table)
    mvp = None
    if mvps:
        counts = Counter(mvps)
        top = max(counts.values())
        mvp = {"gamertags": sorted((g for g, n in counts.items() if n == top), key=str.lower),
               "count": top}
    night = lambda r: {"date": r["date"], "label": nights.label(dt.date.fromisoformat(r["date"])),
                       "games": r["games"], "wins": r["wins"], "losses": r["losses"],
                       "ties": r["ties"]}
    return {
        "month": f"{first:%Y-%m}", "title": f"{first:%B %Y}",
        "nights": len(rows), "games": games, "wins": wins, "losses": losses, "ties": ties,
        "win_pct": round(100 * wins / games) if games else 0,
        "best_night": night(best) if best["wins"] else None,
        "longest_night": night(longest),
        "iron_tree": iron,
        "mvp": mvp,
        "streak": {"nights": streak[0], "gamertags": streak[1]} if streak[0] else None,
        "rival": ({k: rival[k] for k in ("gamertag", "alias", "declared", "encounters", "wins",
                                          "losses", "ties")}
                  if rival and rival["encounters"] >= RIVAL_MIN_ENCOUNTERS else None),
        "url": month_url(first),
    }


def _wlt(d):
    return f"{d['wins']}W - {d['losses']}L" + (f" - {d['ties']}T" if d["ties"] else "")


def format_message(p):
    out = [f"📅 {p['title']} recap",
           f"🎮 {p['nights']} game night{'' if p['nights'] == 1 else 's'} · {p['games']} games · "
           f"{_wlt(p)} ({p['win_pct']}% wins)"]
    if p["best_night"]:
        b = p["best_night"]
        out.append(f"🏆 Best night: {b['label']} — {_wlt(b)}")
    ln = p["longest_night"]
    out.append(f"⏱️ Longest night: {ln['label']} — {ln['games']} games")
    if p["iron_tree"]:
        it = p["iron_tree"]
        out.append(f"🌲 Iron Tree: {attendance.names(it['gamertags'])} — {it['nights']} "
                   f"night{'' if it['nights'] == 1 else 's'}, {it['games']} games")
    if p["mvp"]:
        m = p["mvp"]
        out.append(f"👑 Most MVPs: {attendance.names(m['gamertags'])} ({m['count']})")
    if p["streak"]:
        s = p["streak"]
        out.append(f"🔥 Longest active streak: {attendance.names(s['gamertags'])} — "
                   f"{s['nights']} nights in a row")
    if p["rival"]:
        r = p["rival"]
        alias = f" \"{r['alias']}\"" if r.get("alias") else ""
        rec = f"{r['wins']}-{r['losses']}" + (f"-{r['ties']}" if r["ties"] else "")
        out.append(f"🎯 Most faced rival: {r['gamertag']}{alias} — {r['encounters']} games, "
                   f"we went {rec}")
    out += ["", f"Full month: {p['url']}"]
    return "\n".join(out)


# ==============================
# With the database
# ==============================
def compute(first):
    """The payload of a month from the database (None without group games)."""
    last = month_last(first)
    rows = db.calendar_month(first, last)
    if not rows:
        return None
    table, _ = attendance.month_attendance(first, last)
    mvps = [m["gamertag"] for m in db.mvps_between(first, last)]
    streak = attendance.longest_active(db.group_night_dates(until=last),
                                       db.attendance_history(until=last))
    top = db.top_rivals_between(first, last, limit=1)
    return build(first, rows, table, mvps, streak, top[0] if top else None)


def post(text):
    bot_id = os.getenv("GROUPME_BOT_ID")
    if not bot_id:
        raise RuntimeError("GROUPME_BOT_ID is not set")
    from groupme_text import split_message
    for piece in split_message(text):
        requests.post("https://api.groupme.com/v3/bots/post",
                      json={"bot_id": bot_id, "text": piece},
                      timeout=10).raise_for_status()


def run(month=None, now=None, dry_run=False, manual=False, sender=post):
    """month: first day of the month (None = last month). manual: posted by hand (no switch and
    no day limit). Returns 'off', 'too-late', 'not-finished', 'no-games', 'already-posted',
    'dry-run' or 'posted'."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(db.CDMX).date()
    first = month or previous_month(today)
    if not (dry_run or manual):
        if not enabled():
            log("MONTHLY_RECAP is off: nothing to do.")
            return "off"
        if today.day > max_day():
            log(f"Day {today.day} of the month: the automatic monthly recap only runs on days "
                f"1-{max_day()} (use the Database workflow, task recap-post, to post it by hand).")
            return "too-late"
    if not dry_run and shift(first, 1) > today:
        log(f"{first:%B %Y} is not over yet: nothing to post.")
        return "not-finished"
    if not dry_run and db.monthly_recap_for(first):
        log(f"The {first:%B %Y} recap was already posted.")
        return "already-posted"
    payload = compute(first)
    if payload is None:
        log(f"No group games in {first:%B %Y}: nothing to post.")
        return "no-games"
    message = format_message(payload)
    log("---- Monthly recap ----\n" + message)
    if dry_run:
        return "dry-run"
    if not db.claim_monthly_recap(first, payload, message):
        log(f"The {first:%B %Y} recap was already posted.")
        return "already-posted"
    try:
        sender(message)
    except Exception:
        db.release_monthly_recap(first)
        raise
    log("Posted to GroupMe.")
    return "posted"


def parse_args(argv):
    p = argparse.ArgumentParser(description="Post last month's recap to GroupMe")
    p.add_argument("--month", type=month_first, default=None, help="YYYY-MM (default: last month)")
    p.add_argument("--dry-run", action="store_true", help="print it, post nothing")
    p.add_argument("--post", action="store_true",
                   help="post by hand: any day of the month, MONTHLY_RECAP not needed")
    return p.parse_args(argv)


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    dry = args.dry_run or os.getenv("DRY_RUN", "").lower() in ("1", "true", "yes")
    if not db.enabled():
        log("DATABASE_URL is not set: no monthly recap.")
        sys.exit(0)
    try:
        run(args.month, dry_run=dry, manual=args.post)
    except Exception as e:
        log(f"Monthly recap failed: {e!r}")
        alerts.send(f"Monthly recap failed: {type(e).__name__}: {str(e)[:200]}", key="monthly")
        raise
    finally:
        db.close()
