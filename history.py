"""
Full match history of the members, in short blocks (TreeBot v2.0).

    python history.py status                  # progress, no Halo calls
    python history.py scan --minutes 45       # page the histories, queue what is missing
    python history.py fill --minutes 45       # fetch queued matches, newest first
    python history.py auto --minutes 45       # what the scheduled job runs (see below)

Why two steps: walking every member's history is ~5,500 pages (1.2 s each), far too slow to
repeat on every run. The scan does it once and remembers where each member stopped
(history_scan); the matches that still miss a member row go to history_queue. The fill takes
them newest first in batches, saves each batch like ingest.py does (one transaction) and
marks it done. Both are idempotent and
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
  HISTORY_FILL_BATCH   (optional, default 25) matches fetched together and saved in one
                       transaction; if that save fails they are retried one by one
  HISTORY_SCAN_WORKERS (optional, default 3) members paged at the same time
  Halo calls of a block share one gate of 4 requests/s (HALO_RPS), whatever the concurrency.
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
BATCH = 100                 # queue rows read per round
RIVALS_DAYS = float(os.getenv("HISTORY_RIVALS_DAYS") or 365)
MAX_TRIES = int(os.getenv("HISTORY_MAX_TRIES") or 3)
FILL_BATCH = max(1, int(os.getenv("HISTORY_FILL_BATCH") or 25))
SCAN_WORKERS = max(1, int(os.getenv("HISTORY_SCAN_WORKERS") or 3))
HALO_RPS = float(os.getenv("HALO_RPS") or 4)     # the client's cap (requests_per_second=4)
IN_FLIGHT = 4                                      # match fetches waiting on Halo at once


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


def minutes_until_quiet(now, start=None):
    """Minutes from `now` until the next start of quiet hours (Mexico City)."""
    start = int(os.getenv("HISTORY_QUIET_START") or 18) if start is None else start
    local = now.astimezone(db.CDMX)
    nxt = local.replace(hour=start, minute=0, second=0, microsecond=0)
    if nxt <= local:
        nxt += dt.timedelta(days=1)
    return (nxt - local).total_seconds() / 60


def pace(out, minutes):
    """Per-match seconds (Halo vs. saving) and pages per minute of a block, for the summary."""
    fetched = out.get("fetched", 0)
    return {
        "halo_s": out.get("halo_s", 0) / fetched if fetched else None,
        "save_s": out.get("save_s", 0) / fetched if fetched else None,
        "per_min": fetched / minutes if minutes else 0,
        "pages_per_min": out.get("pages", 0) / minutes if minutes else 0,
    }


def eta(st, scan_pages=0, scan_min=0, fetched=0, fill_min=0, block_minutes=45,
        blocks_per_day=None, pages_total=None):
    """Blocks and days left at this block's pace (rough). None when a needed pace is unknown.
    While members are still being scanned a block is half scan, half fill, so the scan needs
    2 x its minutes and the fill gets the rest: block minutes = max(2 S, S + F).
    pages_total: estimated history pages of all members (HISTORY_SCAN_PAGES, default 5,500,
    measured Dec 1); the matches the rest of the scan will queue follow the ratio so far."""
    blocks_per_day = blocks_per_day or float(os.getenv("HISTORY_BLOCKS_PER_DAY") or 5)
    pages_total = pages_total or float(os.getenv("HISTORY_SCAN_PAGES") or 5500)
    pending = st["pending"]
    scan_needed = 0.0
    partial = False
    if st["scanned"] < st["members"] and not (scan_pages and scan_min):
        partial = True                         # no scan pace in this run: current queue only
    elif st["scanned"] < st["members"]:
        pages_left = max(pages_total - st["pages"], 0)
        if not pages_left:                                   # estimate exceeded: by average
            pages_left = st["pages"] / max(st["scanned"], 1) * (st["members"] - st["scanned"])
        scan_needed = pages_left / (scan_pages / scan_min)
        queued = st["pending"] + st["done"] + st["failed"]
        pending += queued / max(st["pages"], 1) * pages_left
    fill_needed = 0.0
    scan_only = False
    if pending:
        if fetched and fill_min:
            fill_needed = pending / (fetched / fill_min)
        elif scan_needed:
            scan_only = True                   # scan-only run: no fill pace measured
        else:
            return None
    minutes = max(2 * scan_needed, scan_needed + fill_needed) if scan_needed else fill_needed
    blocks = minutes / block_minutes
    return {"blocks": blocks, "days": blocks / blocks_per_day, "pending": round(pending),
            "partial": partial, "scan_only": scan_only}


class Clock:
    """Time budget of a block."""

    def __init__(self, minutes):
        self.end = time.monotonic() + minutes * 60

    def left(self):
        return self.end - time.monotonic()


class Gate:
    """At most `rate` request starts per second across every coroutine of the block.
    Needed because SPNKr's own limiter waits AFTER each request: N concurrent calls would all
    leave at once. Every retry of records_updater.api() goes through it too."""

    def __init__(self, rate=None):
        self.interval = 1 / (rate or HALO_RPS)
        self.lock = asyncio.Lock()
        self.next = 0.0

    async def wait(self):
        async with self.lock:
            now = time.monotonic()
            if self.next > now:
                await asyncio.sleep(self.next - now)
                now = time.monotonic()
            self.next = now + self.interval


class _GatedService:
    def __init__(self, service, gate):
        self._service, self._gate = service, gate

    def __getattr__(self, name):
        fn = getattr(self._service, name)
        if not callable(fn):
            return fn

        async def call(*args, **kwargs):
            await self._gate.wait()
            return await fn(*args, **kwargs)
        return call


class GatedClient:
    """The Halo client with every service call passing through one Gate."""

    def __init__(self, client, gate=None):
        self._client = client
        self.gate = gate or Gate()

    def __getattr__(self, name):
        return _GatedService(getattr(self._client, name), self.gate)


def gated(client):
    return client if isinstance(client, GatedClient) else GatedClient(client)


# ==============================
# Scan: page the histories into the queue
# ==============================
async def scan(client, members, minutes, workers=None):
    """Pages the not-finished members' histories from where each one stopped, `workers`
    members at a time (HISTORY_SCAN_WORKERS). All workers share the block's 4 requests/s gate.
    Each page is saved with its member's cursor in one transaction (history_save_page), and a
    member is only ever paged by one worker, so a block can stop anywhere. Returns a summary."""
    clock = Clock(minutes)
    client = gated(client)
    workers = max(1, workers or SCAN_WORKERS)
    targets = await asyncio.to_thread(db.history_scan_targets, list(members))
    out = {"members": len(targets), "pages": 0, "queued": 0, "finished": 0, "errors": 0}
    todo = asyncio.Queue()
    for item in targets.items():
        todo.put_nowait(item)

    async def member(xuid, start):
        gt = members.get(xuid, xuid)
        while clock.left() > 0:
            try:
                page = await api(client.stats.get_match_history, xuid, start=start,
                                 count=PAGE, match_type="all")
            except Exception as e:
                log(f"- {gt}: history page at {start} unavailable ({short_err(e)})")
                out["errors"] += 1
                return
            items = [(str(m.match_id), m.match_info.start_time) for m in page.results]
            existing = await asyncio.to_thread(db.existing_rows, [m for m, _ in items])
            missing = missing_entries(items, xuid, existing)
            done = len(items) < PAGE
            start += len(items)
            oldest = min((t for _, t in items), default=None)
            await asyncio.to_thread(db.history_save_page, xuid, missing, start, done, oldest)
            out["pages"] += 1
            out["queued"] += len(missing)
            if done:
                out["finished"] += 1
                log(f"- {gt}: history complete ({start} matches)")
                return

    async def worker():
        while clock.left() > 0:
            try:
                xuid, start = todo.get_nowait()
            except asyncio.QueueEmpty:
                return
            await member(xuid, start)

    await asyncio.gather(*(worker() for _ in range(min(workers, len(targets)) or 1)))
    log(f"Scan: {out['pages']} pages, {out['queued']} matches queued, "
        f"{out['finished']} members finished, {out['errors']} errors "
        f"({workers} workers)")
    return out


# ==============================
# Fill: fetch queued matches newest first
# ==============================
async def _fetch(client, names, mid, members, now, slots):
    """One match from Halo, turned into rows. (mid, item) or (mid, exception)."""
    async with slots:
        try:
            stats = await api(client.stats.get_match_stats, mid)
            info = stats.match_info
            match = ingest.match_row(stats, await names.get("map", info.map_variant),
                                     await names.get("playlist", info.playlist),
                                     await names.get("variant", info.ugc_game_variant))
            rivals = ingest.rival_rows(stats, members) if keep_rivals(info.start_time, now) else None
            return mid, (match, ingest.team_rows(stats), ingest.player_rows(stats, members),
                         rivals)
        except Exception as e:
            return mid, e


def _save_batch(items, already, out, touched):
    """Saves one fetched batch in one transaction; if that fails, one by one so only the bad
    match counts a try. Runs in a thread (psycopg is synchronous)."""
    try:
        new, added = db.save_matches(items, done_ids=already)
        out["new_matches"] += new
        out["new_rows"] += added
        out["fetched"] += len(items)
        touched.extend(it[0]["start_time"] for it in items)
        return
    except Exception as e:
        log(f"  batch of {len(items)} could not be saved ({short_err(e)}): one by one")
        out["batch_fallbacks"] += 1
    if already:
        db.history_done(already)
    for it in items:
        mid = it[0]["match_id"]
        try:
            new, added = db.save_matches([it])
        except Exception as e:
            log(f"  - {mid}: could not be saved ({short_err(e)})")
            db.history_error(mid, f"save: {short_err(e)}", MAX_TRIES)
            out["errors"] += 1
            continue
        out["new_matches"] += new
        out["new_rows"] += added
        out["fetched"] += 1
        touched.append(it[0]["start_time"])


async def fill(client, members, minutes, limit=None, batch=None):
    """Fetches the queue newest first, `batch` matches at a time (HISTORY_FILL_BATCH): up to
    IN_FLIGHT concurrent Halo calls behind the 4 requests/s gate, then the whole batch is
    saved and marked done in one transaction. Matches the normal ingestion already stored are
    marked done without calling Halo. Returns a summary (with seconds spent on Halo and on
    saving)."""
    clock = Clock(minutes)
    client = gated(client)
    batch = max(1, batch or FILL_BATCH)
    now = dt.datetime.now(dt.timezone.utc)
    names = ingest._Names(client)
    slots = asyncio.Semaphore(IN_FLIGHT)
    out = {"fetched": 0, "already": 0, "new_matches": 0, "new_rows": 0, "errors": 0,
           "batch_fallbacks": 0, "halo_s": 0.0, "save_s": 0.0}
    tried, touched = [], []
    room = lambda: limit is None or out["fetched"] < limit
    while clock.left() > 0 and room():
        rows = await asyncio.to_thread(db.history_next, BATCH, tried)
        if not rows:
            break
        existing = await asyncio.to_thread(db.existing_rows, [m for m, _, _ in rows])
        already, to_fetch = [], []
        for mid, when, xuids in rows:
            tried.append(mid)
            current = [x for x in xuids if x in members]
            if current and all((mid, x) in existing for x in current):
                already.append(mid)                        # stored by the normal ingestion
            else:
                to_fetch.append(mid)
        out["already"] += len(already)
        i = 0
        while i < len(to_fetch) and clock.left() > 0 and room():
            size = batch if limit is None else min(batch, limit - out["fetched"])
            group = to_fetch[i:i + size]
            i += len(group)
            t0 = time.monotonic()
            results = await asyncio.gather(*(_fetch(client, names, mid, members, now, slots)
                                             for mid in group))
            out["halo_s"] += time.monotonic() - t0
            items = []
            for mid, res in results:
                if isinstance(res, Exception):
                    await asyncio.to_thread(db.history_error, mid, short_err(res), MAX_TRIES)
                    out["errors"] += 1
                else:
                    items.append(res)
            t0 = time.monotonic()
            await asyncio.to_thread(_save_batch, items, already, out, touched)
            out["save_s"] += time.monotonic() - t0
            already = []
            if out["fetched"] and out["fetched"] // 250 != (out["fetched"] - len(items)) // 250:
                log(f"  {out['fetched']} fetched, back to {min(touched):%Y-%m-%d}")
        if already:                                        # nothing left to fetch this round
            await asyncio.to_thread(db.history_done, already)
    p = pace(out, minutes)
    log(f"Fill: {out['fetched']} fetched ({out['new_matches']} new matches, {out['new_rows']} "
        f"member rows), {out['already']} already stored, {out['errors']} errors"
        + (f"; per match {p['halo_s']:.2f} s Halo + {p['save_s']:.2f} s saving"
           if out["fetched"] else ""))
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


def describe_block(scan_out, scan_min, fill_out, fill_min, st, block_minutes):
    """Pace lines of one run (seconds per match, pages per minute, ETA)."""
    lines = []
    if scan_out is not None and scan_min:
        lines.append(f"scan: {scan_out['pages']} pages in {scan_min:.0f} min "
                     f"({scan_out['pages'] / scan_min:.1f} pages/min), "
                     f"{scan_out['queued']} queued, {scan_out['finished']} members finished")
    if fill_out is not None and fill_min:
        p = pace(fill_out, fill_min)
        per = (f"; per match {p['halo_s']:.2f} s Halo + {p['save_s']:.2f} s saving"
               if fill_out["fetched"] else "")
        lines.append(f"fill: {fill_out['fetched']} matches in {fill_min:.0f} min "
                     f"({p['per_min']:.0f}/min){per}; {fill_out['already']} already stored, "
                     f"{fill_out['errors']} errors, {fill_out['batch_fallbacks']} batches "
                     "saved one by one")
    if st["pending"] == 0 and st["scanned"] >= st["members"]:
        lines.append("ETA: done")
    else:
        e = eta(st, (scan_out or {}).get("pages", 0), scan_min,
                (fill_out or {}).get("fetched", 0), fill_min, block_minutes)
        if e is None:
            lines.append("ETA: unknown at this pace")
        elif e["scan_only"]:
            lines.append(f"ETA of the scan at this pace: ~{e['blocks']:.0f} blocks of "
                         f"{block_minutes:.0f} min (half of each block scans; ~"
                         f"{e['days']:.1f} days); ~{e['pending']:,} matches to fetch after "
                         "(no fill pace in this run)")
        else:
            lines.append(f"ETA at this pace: ~{e['blocks']:.0f} blocks of {block_minutes:.0f} "
                         f"min (~{e['days']:.1f} days), ~{e['pending']:,} matches still to fetch"
                         + (" (queue so far only: the scan is not finished)"
                            if e["partial"] else ""))
    return lines


def write_summary(text, lines=()):
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        extra = "".join(f"- {line}\n" for line in lines)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"### Full history backfill\n\n{text}\n\n{extra}")


def _add(total, out):
    if total is None:
        return dict(out)
    for k, v in out.items():
        total[k] = total.get(k, 0) + v
    return total


async def auto(client, members, minutes):
    """Half scan / half fill while some member is not fully scanned, then only fill. If the
    fill empties the queue early and the scan is not finished, the rest of the block goes
    around again (scan half, fill half). Returns (status after, pace lines)."""
    block = Clock(minutes)
    before = db.history_status()
    st = before
    scan_out = fill_out = None
    scan_used = fill_used = 0.0
    while True:
        left = block.left() / 60
        scan_pending = st["scanned"] < st["members"]
        if left < 1 or (not scan_pending and st["pending"] == 0):
            break
        scan_min, fill_min = split_minutes(left, scan_pending)
        pages = 0
        if scan_min:
            t0 = time.monotonic()
            this = await scan(client, members, scan_min)
            scan_out = _add(scan_out, this)
            scan_used += (time.monotonic() - t0) / 60
            pages = this["pages"]
        fill_min = min(fill_min, block.left() / 60)
        t0 = time.monotonic()
        fill_out = _add(fill_out, await fill(client, members, fill_min))
        took = (time.monotonic() - t0) / 60
        fill_used += took
        st = db.history_status()
        if not scan_pending or not pages or took >= fill_min - 0.5:
            break                       # fill used its time, or the scan made no progress
    after = st if st is not before else db.history_status()
    finished = (after["scanned"] == after["members"] and after["pending"] == 0)
    was_finished = (before["scanned"] == before["members"] and before["pending"] == 0)
    if finished and not was_finished:
        import alerts
        alerts.send(f"Full history backfill finished: {after['done']} matches, "
                    f"{after['failed']} failed. You can turn HISTORY_BACKFILL off.",
                    key="history-done")
    return after, describe_block(scan_out, scan_used, fill_out, fill_used, after, minutes)


async def main(args):
    if args.command == "status":
        st = db.history_status()
        log(describe(st))
        write_summary(describe(st))
        return
    now = dt.datetime.now(dt.timezone.utc)
    if args.quiet_hours:
        if in_quiet_hours(now):
            log(f"Quiet hours in Mexico City ({now.astimezone(db.CDMX):%H:%M}): nothing to do.")
            return
        left = minutes_until_quiet(now) - 5      # end the block before game time
        if left < args.minutes:
            log(f"Block shortened to {max(left, 0):.0f} min: quiet hours start soon.")
            args.minutes = max(left, 0)
            if args.minutes < 1:
                return

    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth
    from records_updater import resolve_members

    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    lines = []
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
            t0 = time.monotonic()
            out = await scan(client, members, args.minutes)
            used = min(args.minutes, (time.monotonic() - t0) / 60)
            lines = describe_block(out, used or args.minutes, None, 0, db.history_status(),
                                   args.minutes)
        elif args.command == "fill":
            t0 = time.monotonic()
            out = await fill(client, members, args.minutes, args.limit)
            used = min(args.minutes, (time.monotonic() - t0) / 60)
            lines = describe_block(None, 0, out, used or args.minutes, db.history_status(),
                                   args.minutes)
        else:
            _, lines = await auto(client, members, args.minutes)
    import tree_since
    tree_since.refresh()            # newly read Infinite matches can move the join dates
    st = db.history_status()
    log(describe(st))
    for line in lines:
        log(line)
    write_summary(describe(st), lines)


def parse_args(argv):
    p = argparse.ArgumentParser(description="Full match history of the members, in blocks")
    p.add_argument("command", choices=["auto", "scan", "fill", "status"])
    p.add_argument("--minutes", type=float, default=45, help="time budget of this block")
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
