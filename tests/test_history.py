"""Full history backfill (history.py): queue, resume, fill and rivals cut-off."""

import asyncio
import datetime as dt
import time

import pytest

import history
from fakes import T0, FakeHalo, match, mid

A, B = "2533274800000001", "2533274800000002"
MEMBERS = {A: "Alpha", B: "Bravo"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def fast_gate(monkeypatch):
    """The real gate allows 4 Halo calls/s; the fake Halo answers instantly."""
    monkeypatch.setattr(history, "HALO_RPS", 1000)


def history_of(n, start=1, xuids=(A,), days_apart=1, newest=T0):
    """n matches newest first, one per day going back from `newest`."""
    return [match(i, newest - dt.timedelta(days=(i - start) * days_apart),
                  [(x, 0, "win", 10) for x in xuids])
            for i in range(start, start + n)]


# ---------- pure helpers ----------
def test_quiet_hours_wrap_midnight():
    cdmx = lambda h: dt.datetime(2026, 12, 1, h, 30, tzinfo=history.db.CDMX)
    assert history.in_quiet_hours(cdmx(21), 18, 4)
    assert history.in_quiet_hours(cdmx(1), 18, 4)
    assert not history.in_quiet_hours(cdmx(10), 18, 4)
    assert not history.in_quiet_hours(cdmx(4), 18, 4)
    assert history.in_quiet_hours(cdmx(10), 9, 12)           # range without wrap


def test_missing_entries_and_split():
    page = [("m1", T0), ("m2", T0)]
    assert history.missing_entries(page, A, {("m1", A)}) == [("m2", T0)]
    assert history.split_minutes(25, True) == (12.5, 12.5)
    assert history.split_minutes(25, False) == (0.0, 25)


def test_keep_rivals_window():
    assert history.keep_rivals(T0 - dt.timedelta(days=10), T0, days=365)
    assert not history.keep_rivals(T0 - dt.timedelta(days=400), T0, days=365)


# ---------- database ----------
def test_scan_queues_missing_and_finishes(database):
    database.sync_players(MEMBERS)
    shared = match(1, T0, [(A, 0, "win", 10), (B, 0, "win", 8)])
    halo = FakeHalo({A: [shared] + history_of(30, start=2), B: [shared]})
    out = run(history.scan(halo, MEMBERS, minutes=5))
    assert out["finished"] == 2 and out["errors"] == 0
    st = database.history_status()
    assert st["scanned"] == 2 and st["pending"] == 31          # shared match queued once
    with database.connection() as conn:
        xuids = conn.execute("SELECT xuids FROM history_queue WHERE match_id = %s",
                             (mid(1),)).fetchone()[0]
    assert sorted(map(str, xuids)) == [A, B]
    run(history.scan(halo, MEMBERS, minutes=5))                # finished members: no more pages
    assert database.history_status()["pages"] == st["pages"]


def test_scan_resumes_where_it_stopped(database, monkeypatch):
    database.sync_players({A: "Alpha"})
    halo = FakeHalo({A: history_of(60)})
    ticks = iter([1, 1, 1, -1])               # worker + two pages, then out of time
    monkeypatch.setattr(history.Clock, "left", lambda self: next(ticks, -1))
    run(history.scan(halo, {A: "Alpha"}, minutes=1))
    assert database.history_status()["pending"] == 50
    monkeypatch.undo()
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    st = database.history_status()
    assert st["pending"] == 60 and st["scanned"] == 1


def test_scan_skips_matches_already_stored(database):
    from ingest import run as ingest_run
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    halo = FakeHalo({A: history_of(5, newest=now, days_apart=20)})   # 2 inside 30 days
    run(ingest_run(halo, {A: "Alpha"}, days=2, recompute_nights=False))   # new member: 30 days
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    assert database.history_status()["pending"] == 3


def test_fill_newest_first_and_rivals_cutoff(database, monkeypatch):
    database.sync_players({A: "Alpha"})
    now = dt.datetime.now(dt.timezone.utc)
    recent = match(1, now - dt.timedelta(days=5), [(A, 0, "win", 10), ("999", 1, "loss", 3)])
    old = match(2, now - dt.timedelta(days=900), [(A, 0, "win", 10), ("998", 1, "loss", 3)])
    halo = FakeHalo({A: [recent, old]})
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    out = run(history.fill(halo, {A: "Alpha"}, minutes=5))
    assert out["fetched"] == 2 and out["errors"] == 0
    assert halo.stats_calls == [mid(1), mid(2)]                # newest first
    with database.connection() as conn:
        rivals = dict(conn.execute("SELECT match_id::text, rivals_saved FROM matches").fetchall())
        assert conn.execute("SELECT count(*) FROM match_rivals").fetchone()[0] == 1
    assert rivals == {mid(1): True, mid(2): False}
    st = database.history_status()
    assert st["pending"] == 0 and st["done"] == 2
    halo.stats_calls.clear()
    run(history.fill(halo, {A: "Alpha"}, minutes=5))           # nothing left: no Halo calls
    assert halo.stats_calls == []


def test_fill_limit_and_failures(database):
    database.sync_players({A: "Alpha"})
    halo = FakeHalo({A: history_of(4)})
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    halo.histories = {A: history_of(4)[1:]}                    # match 1 can no longer be read
    for _ in range(3):
        run(history.fill(halo, {A: "Alpha"}, minutes=5, limit=1))
    st = database.history_status()
    assert st["failed"] == 1 and st["done"] == 3 and st["pending"] == 0


def test_fill_marks_stored_matches_without_fetching(database):
    from ingest import run as ingest_run
    database.sync_players({A: "Alpha"})
    halo = FakeHalo({A: history_of(3)})
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    run(ingest_run(halo, {A: "Alpha"}, days=3650, recompute_nights=False))  # nightly run got them
    halo.stats_calls.clear()
    out = run(history.fill(halo, {A: "Alpha"}, minutes=5))
    assert out["already"] == 3 and halo.stats_calls == []
    assert database.history_status()["done"] == 3


def test_auto_alerts_once_when_finished(database, sent_alerts):
    database.sync_players({A: "Alpha"})
    halo = FakeHalo({A: history_of(3)})
    run(history.auto(halo, {A: "Alpha"}, minutes=5))
    run(history.auto(halo, {A: "Alpha"}, minutes=5))
    assert [k for _, k in sent_alerts] == ["history-done"]
    assert "3 done / 0 pending" in history.describe(database.history_status())


# ---------- speed (perf/history-speed) ----------
class SlowHalo(FakeHalo):
    """Fake Halo whose calls take `delay` seconds; records how many run at once."""

    def __init__(self, histories, delay=0.02):
        super().__init__(histories)
        self.delay, self.now, self.peak, self.starts = delay, 0, 0, []
        self.stats.get_match_history = self._slow(self._history)
        self.stats.get_match_stats = self._slow(self._stats)

    def _slow(self, fn):
        async def call(*args, **kwargs):
            self.starts.append(time.monotonic())
            self.now += 1
            self.peak = max(self.peak, self.now)
            try:
                await asyncio.sleep(self.delay)
                return await fn(*args, **kwargs)
            finally:
                self.now -= 1
        return call


def test_gate_spaces_request_starts():
    gate = history.Gate(rate=20)                               # one start every 50 ms
    stamps = []

    async def go():
        async def one():
            await gate.wait()
            stamps.append(time.monotonic())
        await asyncio.gather(*(one() for _ in range(6)))
    run(go())
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) == 6 and min(gaps) >= 0.045


def test_minutes_until_quiet_and_eta():
    at = lambda h, m=0: dt.datetime(2026, 12, 2, h, m, tzinfo=history.db.CDMX)
    assert history.minutes_until_quiet(at(17, 30), 18) == 30
    assert history.minutes_until_quiet(at(19), 18) == 23 * 60
    st = {"members": 26, "scanned": 26, "pages": 5500, "pending": 9000, "done": 3000,
          "failed": 0}
    e = history.eta(st, fetched=900, fill_min=45, block_minutes=45, blocks_per_day=5)
    assert round(e["blocks"]) == 10 and round(e["days"]) == 2 and not e["partial"]
    scanning = dict(st, scanned=1, pages=600, pending=6000, done=0)
    e = history.eta(scanning, scan_pages=300, scan_min=22.5, fetched=1000, fill_min=22.5,
                    block_minutes=45, blocks_per_day=5, pages_total=5500)
    # 4,900 pages left at 13.3/min = 367 min of scan, x2 (half blocks)
    assert e["blocks"] > 2 * 367 / 45 - 1 and e["pending"] > 6000
    assert history.eta(scanning, fetched=10, fill_min=1)["partial"]   # fill-only run
    assert history.eta(st) is None                                    # no pace measured
    e = history.eta(scanning, scan_pages=1559, scan_min=10, block_minutes=45,
                    blocks_per_day=5, pages_total=5500)               # scan-only run
    assert e["scan_only"] and 0 < e["blocks"] < 2
    lines = history.describe_block({"pages": 1559, "queued": 25123, "finished": 10}, 10,
                                   None, 0, scanning, 45)
    assert lines[-1].startswith("ETA of the scan")


def test_fill_saves_in_batches_with_one_transaction_each(database, monkeypatch):
    database.sync_players({A: "Alpha"})
    halo = SlowHalo({A: history_of(7)}, delay=0.01)
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    calls = []
    real = database.save_matches
    monkeypatch.setattr(database, "save_matches",
                        lambda items, done_ids=(): calls.append(len(items)) or real(items, done_ids))
    out = run(history.fill(halo, {A: "Alpha"}, minutes=5, batch=3))
    assert calls == [3, 3, 1]
    assert out["fetched"] == 7 and out["new_matches"] == 7 and out["new_rows"] == 7
    assert out["batch_fallbacks"] == 0 and out["halo_s"] > 0 and out["save_s"] > 0
    assert 1 < halo.peak <= history.IN_FLIGHT                  # concurrent, but bounded
    st = database.history_status()
    assert st["done"] == 7 and st["pending"] == 0
    with database.connection() as conn:
        assert conn.execute("SELECT count(*) FROM match_teams").fetchone()[0] == 14


def test_fill_isolates_a_bad_match_inside_a_batch(database, monkeypatch):
    """One match that cannot be saved must not cost the others a try."""
    import ingest
    database.sync_players({A: "Alpha"})
    halo = FakeHalo({A: history_of(5)})
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    real = ingest.match_row

    def poisoned(stats, *args):
        row = real(stats, *args)
        if str(stats.match_id) == mid(3):
            row["map_name"] = "bad\x00name"                    # Postgres rejects NUL in text
        return row
    monkeypatch.setattr(ingest, "match_row", poisoned)
    out = run(history.fill(halo, {A: "Alpha"}, minutes=5, batch=5))
    assert out["batch_fallbacks"] == 1 and out["fetched"] == 4 and out["errors"] == 1
    with database.connection() as conn:
        q = dict(conn.execute("SELECT match_id::text, tries FROM history_queue").fetchall())
        assert conn.execute("SELECT count(*) FROM matches").fetchone()[0] == 4
    assert q[mid(3)] == 1 and all(t == 0 for m, t in q.items() if m != mid(3))
    st = database.history_status()
    assert st["done"] == 4 and st["pending"] == 1
    for _ in range(history.MAX_TRIES - 1):
        run(history.fill(halo, {A: "Alpha"}, minutes=5, batch=5))
    st = database.history_status()
    assert st["failed"] == 1 and st["done"] == 4 and st["pending"] == 0


def test_fill_batch_marks_already_stored_in_the_same_save(database):
    from ingest import run as ingest_run
    database.sync_players({A: "Alpha"})
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    halo = FakeHalo({A: history_of(6, newest=now, days_apart=10)})
    run(history.scan(halo, {A: "Alpha"}, minutes=5))
    run(ingest_run(halo, {A: "Alpha"}, days=25, recompute_nights=False))   # 3 newest
    halo.stats_calls.clear()
    out = run(history.fill(halo, {A: "Alpha"}, minutes=5, batch=2))
    assert out["already"] == 3 and out["fetched"] == 3
    assert sorted(halo.stats_calls) == sorted([mid(4), mid(5), mid(6)])
    assert database.history_status()["done"] == 6


def test_scan_pages_members_in_parallel(database):
    C = "2533274800000003"
    members = {A: "Alpha", B: "Bravo", C: "Charlie"}
    database.sync_players(members)
    shared = match(1, T0, [(A, 0, "win", 10), (B, 0, "win", 8), (C, 0, "win", 7)])
    halo = SlowHalo({A: [shared] + history_of(60, start=2),
                     B: [shared] + history_of(40, start=100),
                     C: [shared] + history_of(30, start=200)}, delay=0.02)
    out = run(history.scan(halo, members, minutes=5, workers=3))
    assert out["finished"] == 3 and out["errors"] == 0
    assert halo.peak == 3                                       # three members at once
    st = database.history_status()
    assert st["scanned"] == 3 and st["pending"] == 1 + 60 + 40 + 30
    with database.connection() as conn:
        xuids = conn.execute("SELECT xuids FROM history_queue WHERE match_id = %s",
                             (mid(1),)).fetchone()[0]
        cursors = dict(conn.execute("SELECT xuid::text, next_start FROM history_scan").fetchall())
    assert sorted(map(str, xuids)) == [A, B, C]
    assert cursors == {A: 61, B: 41, C: 31}


def test_parallel_scan_stops_and_resumes_safely(database, monkeypatch):
    members = {A: "Alpha", B: "Bravo"}
    database.sync_players(members)
    halo = SlowHalo({A: history_of(100), B: history_of(100, start=500)}, delay=0.01)
    monkeypatch.setattr(history, "Clock", lambda minutes: type("C", (), {
        "left": lambda self, _end=time.monotonic() + 0.15: _end - time.monotonic()})())
    run(history.scan(halo, members, minutes=1, workers=2))
    monkeypatch.undo()
    monkeypatch.setattr(history, "HALO_RPS", 1000)
    with database.connection() as conn:
        mid_way = dict(conn.execute("SELECT xuid::text, next_start FROM history_scan").fetchall())
    assert all(n % 25 == 0 for n in mid_way.values())           # cursor = whole pages saved
    assert database.history_status()["pending"] == sum(mid_way.values())
    run(history.scan(halo, members, minutes=5, workers=2))
    st = database.history_status()
    assert st["scanned"] == 2 and st["pending"] == 200


def test_scan_workers_share_one_gate(monkeypatch):
    """However many workers, Halo calls start at most HALO_RPS per second."""
    monkeypatch.setattr(history, "HALO_RPS", 20)
    halo = SlowHalo({}, delay=0.0)
    client = history.gated(halo)

    async def go():
        await asyncio.gather(*(client.stats.get_match_history("x") for _ in range(6)))
    run(go())
    gaps = [b - a for a, b in zip(halo.starts, halo.starts[1:])]
    assert min(gaps) >= 0.045


def test_auto_goes_around_when_the_queue_empties_early(database, monkeypatch):
    """Fill drains the queue fast: the rest of the block scans more instead of ending."""
    members = {A: "Alpha"}
    database.sync_players(members)
    halo = FakeHalo({A: history_of(80)})
    real_scan = history.scan
    calls = []

    async def one_page(client, members, minutes, workers=None):
        calls.append(minutes)
        ticks = iter([1, 1, 1, -1])                     # two pages, then "out of time"
        with monkeypatch.context() as m:
            m.setattr(history.Clock, "left", lambda self: next(ticks, -1))
            return await real_scan(client, members, minutes, workers)
    monkeypatch.setattr(history, "scan", one_page)
    after, lines = run(history.auto(halo, members, minutes=2))
    assert len(calls) == 2                              # 2 pages per pass: 50 + 30 matches
    assert after["scanned"] == 1 and after["done"] == 80 and after["pending"] == 0
    assert any(line.startswith("fill:") for line in lines)
    assert any(line.startswith("ETA") for line in lines)
