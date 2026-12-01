"""Full history backfill (history.py): queue, resume, fill and rivals cut-off."""

import asyncio
import datetime as dt

import history
from fakes import T0, FakeHalo, match, mid

A, B = "2533274800000001", "2533274800000002"
MEMBERS = {A: "Alpha", B: "Bravo"}


def run(coro):
    return asyncio.run(coro)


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
    ticks = iter([1, 1, -1])                                   # two pages, then out of time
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
