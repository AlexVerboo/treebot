"""mcc.py: parsing (pure) and saving with a fake Waypoint (needs TEST_DATABASE_URL)."""

import datetime as dt
import pytest

import mcc

UTC = dt.timezone.utc


def match(t, title="Halo3", **kw):
    m = {"datePlayed": t, "haloTitleId": title, "mapId": 30, "gameCategoryId": 2,
         "durationSeconds": 600, "won": True, "standing": 1, "score": 50, "kills": 20,
         "deaths": 5, "assists": 3, "headshots": 4, "medals": 9}
    m.update(kw)
    return m


def test_parse_match():
    r = mcc.parse_match(match("2026-10-18T06:34:31.097Z"))
    assert r["played_at"] == dt.datetime(2026, 10, 18, 6, 34, 31, 97000, tzinfo=UTC)
    assert (r["title"], r["map_id"], r["kills"], r["won"]) == ("Halo3", 30, 20, True)
    assert r["data"]["mapId"] == 30
    assert mcc.parse_match({"haloTitleId": "Halo3"}) is None
    assert mcc.parse_match(match("not a date")) is None
    assert mcc.parse_match(match("2026-10-18T06:34:31Z", won=None, kills="x"))["kills"] is None


def test_match_list():
    assert mcc.match_list({"matches": [1]}) == [1] and mcc.match_list([1]) == [1]
    assert mcc.match_list(None) == []


def test_disabled(monkeypatch):
    monkeypatch.setenv("MCC_INGEST", "0")
    assert mcc.ingest("token", members=[]) == 0


# ==============================
# With a database
# ==============================


class FakeWaypoint:
    def __init__(self, history, sr_status=200):
        self.history, self.sr_status, self.calls = history, sr_status, []

    def matches(self, gamertag, page):
        self.calls.append(("matches", gamertag, page))
        items = self.history.get(gamertag)
        if items is None:
            return 404, None
        start = (page - 1) * mcc.PAGE_SIZE
        return 200, {"matches": items[start:start + mcc.PAGE_SIZE]}

    def service_record(self, gamertag):
        self.calls.append(("sr", gamertag))
        return self.sr_status, {"gamertag": gamertag, "totalGames": 123}


def history(n, newest=dt.datetime(2026, 10, 18, 6, 0, tzinfo=UTC)):
    return [match((newest - dt.timedelta(hours=i)).isoformat()) for i in range(n)]


@pytest.fixture
def mccdb(database):
    db = database
    with db.connection() as conn:
        for xuid, gt in ((1, "Alpha"), (2, "Bravo")):
            conn.execute("INSERT INTO players (xuid, gamertag, active) VALUES (%s, %s, true)", (xuid, gt))
    return db


def test_first_run_saves_the_whole_window_then_only_new(mccdb):
    db = mccdb
    hist = {"Alpha": history(100), "Bravo": history(32)}
    api = FakeWaypoint(hist)
    assert mcc.ingest_member(api, 1, "Alpha") == (100, 200)
    assert mcc.ingest_member(api, 2, "Bravo") == (32, 200)
    assert len([c for c in api.calls if c[:2] == ("matches", "Alpha")]) == 5
    assert ("matches", "Bravo", 3) not in api.calls                 # 2nd page was short
    assert db.mcc_counts()["Alpha"][0] == 100

    # two new games: one page, stops at the stored ones; no service record again (daily)
    hist["Alpha"] = history(2, dt.datetime(2026, 12, 5, 5, 0, tzinfo=UTC)) + hist["Alpha"][:98]
    api.calls.clear()
    assert mcc.ingest_member(api, 1, "Alpha") == (2, 200)
    assert api.calls == [("matches", "Alpha", 1)]
    assert db.mcc_counts()["Alpha"][0] == 102                      # nothing lost past the window


def test_service_record_daily(mccdb):
    db = mccdb
    api = FakeWaypoint({"Alpha": []})
    mcc.ingest_member(api, 1, "Alpha")
    assert db.mcc_service_record_age_hours(1) < 1
    later = dt.datetime.now(UTC) + dt.timedelta(hours=21)
    api.calls.clear()
    mcc.ingest_member(api, 1, "Alpha", now=later)
    assert ("sr", "Alpha") in api.calls


def test_ingest_never_raises_and_reports(mccdb, monkeypatch):
    api = FakeWaypoint({"Alpha": history(3)})                       # Bravo: 404
    monkeypatch.setattr(mcc, "Waypoint", lambda token, session=None: api)
    assert mcc.ingest("token") == 3

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(mcc, "ingest_member", boom)
    assert mcc.ingest("token") == 0
