"""
The 6 am recap: if the group played last night and nobody said ggs, the bot posts the recap
itself (TreeBot v2.0, Phase 3.5).

The bot's "morning" job (scheduler.py, MORNING_RUN_UTC, default 12:00 UTC = 06:00 Mexico City)
starts "Ingest matches" with source=morning. That run stores the last matches, recomputes the
nights, and then runs this script when the repository variable MORNING_GGS is 1.

    python morning_ggs.py                     # last night
    python morning_ggs.py --night 2026-11-27  # a given night
    python morning_ggs.py --dry-run           # print the last night with group games; no post

Rules:
  - The night must have group games (nights.py).
  - Nobody said ggs during the night before 06:00 (game_nights.ggs_requested_at, written by the
    bot). A ggs said after 06:00 does not count: by then the recap was already due.
  - At least MORNING_MIN_GAMES group games (default 3): one or two quick games are not worth
    an automatic post (anyone can still say ggs).
  - Since 1 Dec 2026 the Night awards travel inside this recap (and the ggs one) instead of
    a post of their own at 02:47: one message per night.
  - Not before 06:00 and not after MORNING_DEADLINE_HOUR (default 10:00) Mexico City of the
    next morning: a very late run (GitHub's cron) posts nothing.
  - Never twice: the night is reserved in game_nights.auto_posted_at first, and only the run
    that reserved it posts. If GroupMe fails, the reservation is released so a retry can post.

Environment:
  DATABASE_URL, GROUPME_BOT_ID
  MORNING_GGS=1               turns it on (off by default)
  MORNING_DEADLINE_HOUR       default 10
  MORNING_MIN_GAMES           default 3
  NIGHT_AWARDS=1              adds the awards block
  GGS_MIN_PLAYERS, PUBLIC_URL same as ggs
"""

import argparse
import datetime as dt
import os
import sys

import requests

import alerts
import db
import nights

POST_HOUR = 6
INTRO = "☀️ Nobody said ggs last night, so here's the recap:"


def log(msg):
    print(msg, flush=True)


def enabled():
    return os.getenv("MORNING_GGS", "").strip().lower() in ("1", "true", "yes", "on")


def min_games():
    return int(os.getenv("MORNING_MIN_GAMES") or 3)


def deadline_hour():
    return int(os.getenv("MORNING_DEADLINE_HOUR") or 10)


def post(text):
    bot_id = os.getenv("GROUPME_BOT_ID")
    if not bot_id:
        raise RuntimeError("GROUPME_BOT_ID is not set")
    from groupme_text import split_message
    for piece in split_message(text):
        requests.post("https://api.groupme.com/v3/bots/post",
                      json={"bot_id": bot_id, "text": piece},
                      timeout=10).raise_for_status()


def run(night_date=None, now=None, dry_run=False, sender=post):
    """Returns what happened: 'off', 'too-early', 'too-late', 'no-games', 'ggs-said',
    'too-few-games', 'already-posted', 'dry-run', 'posted'."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if night_date is None and dry_run:
        # A preview without a date shows the last night with group games (at 4 pm "tonight"
        # has none yet). The real 6 am run always uses last night.
        latest = db.latest_night(nights.night_of(now))
        night_date = latest["night_date"] if latest else None
    night_date = night_date or nights.night_of(now)
    if not (enabled() or dry_run):
        log("MORNING_GGS is off: nothing to do.")
        return "off"
    if not dry_run:
        if now < nights.local_time(night_date, POST_HOUR):
            log(f"Too early for the recap of {night_date} (it goes out at 06:00 Mexico City).")
            return "too-early"
        if now >= nights.local_time(night_date, deadline_hour()):
            log(f"Too late to post the recap of {night_date} "
                f"(deadline {deadline_hour()}:00 Mexico City).")
            return "too-late"
    summary = nights.recompute(night_date)
    if not summary:
        log(f"No group games on the night of {night_date}: nothing to post.")
        return "no-games"
    row = db.get_night(night_date) or {}
    if row.get("ggs_requested_at"):
        log(f"Somebody said ggs at {row['ggs_requested_at']:%H:%M} UTC: no morning recap.")
        return "ggs-said"
    if not dry_run and summary["games"] < min_games():
        log(f"Only {summary['games']} group game(s) on {night_date} "
            f"(MORNING_MIN_GAMES={min_games()}): no morning recap.")
        return "too-few-games"
    built = dt.datetime.now(dt.timezone.utc)
    message = nights.format_recap(night_date, summary, intro=INTRO,
                                  extra=nights.recap_extras(night_date))
    log("---- Morning recap ----\n" + message)
    if dry_run:
        return "dry-run"
    if row.get("auto_posted_at") or not db.claim_morning_post(night_date):
        log(f"The morning recap of {night_date} was already posted.")
        return "already-posted"
    try:
        sender(message)
    except Exception:
        db.release_morning_post(night_date)
        raise
    log("Posted to GroupMe.")
    import clips
    clips.after_post(message, built)
    return "posted"


def parse_args(argv):
    p = argparse.ArgumentParser(description="Post last night's recap if nobody said ggs")
    p.add_argument("--night", type=dt.date.fromisoformat, default=None,
                   help="evening date YYYY-MM-DD (Mexico City)")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args(argv)


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    dry = args.dry_run or os.getenv("DRY_RUN", "").lower() in ("1", "true", "yes")
    if not db.enabled():
        log("DATABASE_URL is not set: no morning recap.")
        sys.exit(0)
    try:
        run(args.night, dry_run=dry)
    except Exception as e:
        log(f"Morning recap failed: {e!r}")
        alerts.send(f"Morning recap failed: {type(e).__name__}: {str(e)[:200]}", key="morning")
        raise
    finally:
        db.close()
