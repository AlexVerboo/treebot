"""
Full match history of the members, in short blocks (TreeBot v2.0).

    python history.py status                  # progress, no Halo calls
    python history.py scan --minutes 25       # page the histories, queue what is missing
    python history.py fill --minutes 25       # fetch queued matches, newest first
    python history.py auto --minutes 25       # what the scheduled job runs (see below)

Why two steps: walking every member's history is ~5,500 pages (1.2 s each), far too slow to
repeat on every run. The scan does it once and remembers where each member stopped
(history_scan); the matches that still miss a member row go to history_queue. The fill takes
them newest first, saves them like ingest.py does and marks them done. Both are idempotent and
resume where the last block stopped, so a block can end at any time.

auto: while some member is not fully scanned, half the block scans and the other half fills;
after that the whole block fills. New members join the scan automatically (full history).
Once nothing is left a block is a no-op, and the run that empties the queue sends one message
to #bot-alerts.

Kept small on purpose:
  * rivals (match_rivals) only for matches newer than HISTORY_RIVALS_DAYS (default 365, the
    Most Wanted window); older matches store teams and member rows only.
  * game nights are recomputed for the dates each block touched (calendar back to 2021).
  * with --quiet-hours the run does nothing between HISTORY_QUIET_START and HISTORY_QUIET_END
    (Mexico City, default 18-4): never during game time, even when GitHub's cron runs late.

Environment: DATABASE_URL plus the same Halo / Google variables as ingest.py.
  HISTORY_RIVALS_DAYS  (optional, default 365)
  HISTORY_MAX_TRIES    (optional, default 3) failed fetches before a match is left as failed
  HISTORY_QUIET_START / HISTORY_QUIET_END  (optional, default 18 / 4, Mexico City hours)
Requires Python 3.11+ (SPNKr).
"""

import argparse
import asyncio
import datetime as dt
import os
import sys
import time

import db
import ingest
from records_updater import api, log, short_err

PAGE = 25
BATCH = 100
RIVALS_DAYS = float(os.getenv("HISTORY_RIVALS_DAYS") or 365)
MAX_TRIES = int(os.getenv("HISTORY_MAX_TRIES") or 3)


# ==============================
# Pure helpers (tested without Halo or a database)
# ==============================
def in_quiet_hours(now, start=None, end=None):
    """True between start and end (Mexico City hours; the range may wrap midnight)."""
    start = int(os.getenv("HISTORY_QUIET_START") or 18) if start is None else start
    end = int(os.getenv("HISTORY_QUIET_END") or 4) if end is None else end
    hour = now.astimezone(db.CDMX).hour
    return start <= hour < end if start <= end else (hour >= start or hour < end)


def missing_entries(page, xuid, existing):
    """[(match_id, start_time)] of a history page whose row for `xuid` is not stored yet."""
    return [(mid, when) for mid, when in page if (mid, xuid) not in existing]


def keep_rivals(start_time, now, days=None):
    return start_time >= now - dt.timedelta(days=RIVALS_DAYS if days is None else days)


def split_minutes(minutes, scan_pending):
    """(scan minutes, fill minutes) for one auto block."""
    if not scan_pending:
        return 0.0, minutes
    return minutes / 2, minutes / 2


class Clock:
    """Time budget of a block."""

    def __init__(self, minutes):
        self.end = time.monotonic() + minutes * 60

    def left(self):
        return self.end - time.monotonic()


# ==============================
# Scan: page the histories into the queue
# ==============================
async def scan(client, members, minutes):
    """Pages each not-finished member's history from where it stopped. Returns a summary."""
    clock = Clock(minutes)
    targets = db.history_scan_targets(list(members))
    out = {"members": len(targets), "pages": 0, "queued": 0, "finished": 0, "errors": 0}
    for xuid, start in targets.items():
        gt = members.get(xuid, xuid)
        while clock.left() > 0:
            try:
                page = await api(client.stats.get_match_history, xuid, start=start,
                                 count=PAGE, match_type="all")
            except Exception as e:
                log(f"- {gt}: history page at {start} unavailable ({short_err(e)})")
                out["errors"] += 1
                break
            items = [(str(m.match_id), m.match_info.start_time) for m in page.results]
            existing = db.existing_rows([m for m, _ in items])
            todo = missing_entries(items, xuid, existing)
            done = len(items) < PAGE
            start += len(items)
            oldest = min((t for _, t in items), default=None)
            db.history_save_page(xuid, todo, start, done, oldest)
            out["pages"] += 1
            out["queued"] += len(todo)
            if done:
                out["finished"] += 1
                log(f"- {gt}: history complete ({start} matches)")
                break
        if clock.left() <= 0:
            break
    log(f"Scan: {out['pages']} pages, {out['queued']} matches queued, "
        f"{out['finished']} members finished, {out['errors']} errors")
    return out


# ==============================
# Fill: fetch queued matches newest first
# ==============================
async def fill(client, members, minutes, limit=None):
    clock = Clock(minutes)
    now = dt.datetime.now(dt.timezone.utc)
    names = ingest._Names(client)
    out = {"fetched": 0, "already": 0, "new_matches": 0, "new_rows": 0, "errors": 0}
    tried, touched = [], []
    while clock.left() > 0 and (limit is None or out["fetched"] < limit):
        batch = db.history_next(BATCH, exclude=tried)
        if not batch:
            break
        existing = db.existing_rows([m for m, _, _ in batch])
        complete = []
        for mid, when, xuids in batch:
            if clock.left() <= 0 or (limit is not None and out["fetched"] >= limit):
                break
            tried.append(mid)
            current = [x for x in xuids if x in members]
            if current and all((mid, x) in existing for x in current):
                complete.append(mid)                       # stored by the normal ingestion
                out["already"] += 1
                continue
            try:
                stats = await api(client.stats.get_match_stats, mid)
            except Exception as e:
                db.history_error(mid, short_err(e), MAX_TRIES)
                out["errors"] += 1
                continue
            info = stats.match_info
            match = ingest.match_row(stats, await names.get("map", info.map_variant),
                                     await names.get("playlist", info.playlist))
            rivals = ingest.rival_rows(stats, members) if keep_rivals(info.start_time, now) else None
            new, added = db.save_match(match, ingest.team_rows(stats),
                                       ingest.player_rows(stats, members), rivals)
            db.history_done([mid])
            touched.append(info.start_time)
            out["fetched"] += 1
            out["new_matches"] += new
            out["new_rows"] += added
            if out["fetched"] % 250 == 0:
                log(f"  {out['fetched']} fetched, back to {info.start_time:%Y-%m-%d}")
        db.history_done(complete)
    log(f"Fill: {out['fetched']} fetched ({out['new_matches']} new matches, {out['new_rows']} "
        f"member rows), {out['already']} already stored, {out['errors']} errors")
    if touched:
        import nights
        nights.recompute_after_ingest(min(touched), max(touched) + dt.timedelta(days=1))
    return out


# ==============================
# Status and the scheduled block
# ==============================
def describe(st):
    total = st["pending"] + st["done"] + st["failed"]
    pct = f"{100 * st['done'] / total:.0f}%" if total else "-"
    when = lambda t: f"{t:%Y-%m-%d}" if t else "-"
    return (f"members scanned {st['scanned']}/{st['members']} ({st['pages']} pages, oldest "
            f"{when(st['oldest_seen'])}); queue {st['done']} done / {st['pending']} pending / "
            f"{st['failed']} failed ({pct}); filled back to {when(st['filled_back_to'])}, "
            f"next {when(st['next_pending'])}")


def write_summary(text):
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"### Full history backfill\n\n{text}\n")


async def auto(client, members, minutes):
    before = db.history_status()
    scan_pending = before["scanned"] < before["members"]
    scan_min, fill_min = split_minutes(minutes, scan_pending)
    if scan_min:
        await scan(client, members, scan_min)
    await fill(client, members, fill_min)
    after = db.history_status()
    finished = (after["scanned"] == after["members"] and after["pending"] == 0)
    was_finished = (before["scanned"] == before["members"] and before["pending"] == 0)
    if finished and not was_finished:
        import alerts
        alerts.send(f"Full history backfill finished: {after['done']} matches, "
                    f"{after['failed']} failed. You can turn HISTORY_BACKFILL off.",
                    key="history-done")
    return after


async def main(args):
    if args.command == "status":
        st = db.history_status()
        log(describe(st))
        write_summary(describe(st))
        return
    now = dt.datetime.now(dt.timezone.utc)
    if args.quiet_hours and in_quiet_hours(now):
        log(f"Quiet hours in Mexico City ({now.astimezone(db.CDMX):%H:%M}): nothing to do.")
        return

    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth
    from records_updater import resolve_members

    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        log(f"Halo session started as {player.gamertag}")
        client = HaloInfiniteClient(session=session,
                                    spartan_token=player.spartan_token.token,
                                    clearance_token=player.clearance_token.token,
                                    requests_per_second=4)
        members = await resolve_members(client)
        if not members:
            raise SystemExit("The members list is empty (Sheets problem?): nothing done.")
        db.sync_players(members)
        if args.command == "scan":
            await scan(client, members, args.minutes)
        elif args.command == "fill":
            await fill(client, members, args.minutes, args.limit)
        else:
            await auto(client, members, args.minutes)
    st = db.history_status()
    log(describe(st))
    write_summary(describe(st))


def parse_args(argv):
    p = argparse.ArgumentParser(description="Full match history of the members, in blocks")
    p.add_argument("command", choices=["auto", "scan", "fill", "status"])
    p.add_argument("--minutes", type=float, default=25, help="time budget of this block")
    p.add_argument("--limit", type=int, default=None, help="fill: stop after N fetches")
    p.add_argument("--quiet-hours", action="store_true",
                   help="do nothing during game time (scheduled runs)")
    return p.parse_args(argv)


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("history.py needs Python 3.11+ (SPNKr)")
    if not db.enabled():
        log("DATABASE_URL is not set: nothing to do.")
        sys.exit(0)
    asyncio.run(main(parse_args(sys.argv[1:])))
