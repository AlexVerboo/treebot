"""mcc_site.py: MCC group games, nights, archive, calendar and Roots (pure + snapshot + pages)."""

import datetime as dt

import pytest

import app as bot
import mcc_site

UTC = dt.timezone.utc
D = dt.date


def row(xuid, gt, at, title="Halo3", won=True, kills=10, deaths=5, active=True, **kw):
    r = {"xuid": xuid, "gamertag": gt, "active": active, "gamerpic": None, "played_at": at,
         "title": title, "map_id": 30, "category_id": 2, "duration_s": 600, "won": won,
         "standing": 1, "score": 50, "kills": kills, "deaths": deaths, "assists": 3,
         "headshots": 4, "medals": 9}
    r.update(kw)
    return r


# 2026-10-17 21:00 CDMX = 2026-10-18 03:00 UTC (night of Oct 17)
T0 = dt.datetime(2026, 10, 18, 3, 0, tzinfo=UTC)


def s(sec):
    return T0 + dt.timedelta(seconds=sec)


@pytest.fixture(autouse=True)
def fresh_cache():
    mcc_site.clear_cache()
    yield
    mcc_site.clear_cache()


# ---------- pure ----------
def test_group_games_by_title_and_tolerance():
    rows = [
        row(1, "Alpha", s(0)), row(2, "Bravo", s(2)), row(3, "Charlie", s(9)),   # one game, 3 Trees
        row(1, "Alpha", s(700)),                                                 # solo: not a group game
        row(2, "Bravo", s(700), title="HaloReach"), row(3, "Charlie", s(760), title="Halo3"),  # different games or times
        row(1, "Alpha", s(1400)), row(2, "Bravo", s(1415)),                      # 15 s apart: two solo games
    ]
    games = mcc_site.group_games(rows)
    assert len(games) == 1
    assert [r["gamertag"] for r in games[0]["rows"]] == ["Alpha", "Bravo", "Charlie"]
    assert games[0]["result"] == "W"


def test_results_win_loss_split_unknown():
    g = lambda *wons: mcc_site.group_games([row(i + 1, f"T{i}", s(i), won=w) for i, w in enumerate(wons)])[0]["result"]
    assert g(True, True) == "W"
    assert g(False, False) == "L"
    assert g(True, False) == "X"            # opposite teams or free-for-all: out of the W-L
    assert g(None, None) == "?"
    assert g(True, None) == "W"


def test_same_tree_twice_starts_a_new_game():
    rows = [row(1, "Alpha", s(0)), row(1, "Alpha", s(3)), row(2, "Bravo", s(4))]
    games = mcc_site.group_games(rows)
    assert len(games) == 1 and {r["played_at"] for r in games[0]["rows"]} == {s(3), s(4)}


def test_nights_attendance_and_record():
    late = dt.datetime(2026, 10, 18, 8, 0, tzinfo=UTC)        # 02:00 CDMX: still the night of Oct 17
    rows = [row(1, "Alpha", s(0)), row(2, "Bravo", s(1)),
            row(1, "Alpha", late, won=False), row(2, "Bravo", late, won=False), row(3, "Charlie", late, won=False),
            row(1, "Alpha", s(86400), won=True), row(3, "Charlie", s(86401), won=False)]
    nights, detail = mcc_site.nights_from(mcc_site.group_games(rows))
    assert [n["date"] for n in nights] == ["2026-10-17", "2026-10-18"]
    first = nights[0]
    assert (first["games"], first["wins"], first["losses"], first["splits"], first["trees"]) == (2, 1, 1, 0, 3)
    assert first["attendance"][0] == {"gamertag": "Alpha", "games": 2}
    assert first["titles"] == ["Halo 3"]
    assert nights[1]["splits"] == 1
    assert len(detail["2026-10-17"]) == 2 and detail["2026-10-17"][0]["title"] == "Halo 3"


def test_build_archive_fame_roots_and_calendar():
    rows = []
    for i in range(25):                                         # 25 group games, Alpha and Bravo
        rows += [row(1, "Alpha", s(i * 3600), kills=20, deaths=5, won=i % 5 != 0),
                 row(2, "Bravo", s(i * 3600 + 1), kills=8, deaths=8, won=i % 5 != 0)]
    rows.append(row(3, "Charlie", s(10), title="HaloReach"))    # solo
    rows.append(row(4, "Gone", s(40), title="HaloReach", active=False))
    data = mcc_site.build(rows, today=D(2026, 12, 7))
    t = data["totals"]
    assert (t["games"], t["group_games"], t["wins"], t["losses"], t["trees"]) == (52, 25, 20, 5, 3)
    assert t["nights"] == len(data["nights"]) >= 1
    alpha = next(x for x in data["trees"] if x["gamertag"] == "Alpha")
    assert alpha["kd"] == 4.0 and alpha["group_games"] == 25 and alpha["fav_title"] == "Halo 3"
    assert "Gone" not in [x["gamertag"] for x in data["trees"]]
    titles = [f["title"] for f in data["fame"]]
    assert "Best K/D" in titles and "Our game" in titles
    assert next(f for f in data["fame"] if f["title"] == "Best K/D")["who"] == "Alpha"
    r = data["roots"]
    assert r["nights"] == t["nights"] and r["years"][0]["year"] == 2026
    assert r["years"][0]["months"][9]["nights"] >= 1 and r["years"][0]["months"][11]["future"] is False
    assert r["nights_by_tree"]["Alpha"]["2026"] == t["nights"]
    days = mcc_site.calendar_days(data, D(2026, 10, 1), D(2026, 10, 31))
    assert "2026-10-17" in days and days["2026-10-17"]["level"] >= 1
    assert mcc_site.calendar_days(None, D(2026, 10, 1), D(2026, 10, 31)) == {}


def test_empty_build():
    data = mcc_site.build([], today=D(2026, 12, 7))
    assert data["nights"] == [] and data["roots"] is None and data["fame"] == []


# ---------- with the database ----------
@pytest.fixture
def mccdb(database):
    db = database
    with db.connection() as conn:
        for xuid, gt in ((1, "Alpha"), (2, "Bravo")):
            conn.execute("INSERT INTO players (xuid, gamertag, active) VALUES (%s, %s, true)", (xuid, gt))
    rows = []
    for i in range(3):
        for x in (1, 2):
            rows.append((x, s(i * 3600 + x)))
    with db.connection() as conn:
        for x, at in rows:
            conn.execute("INSERT INTO mcc_matches (xuid, played_at, title, won, kills, deaths, data) "
                         "VALUES (%s, %s, 'Halo3', true, 10, 5, '{}')", (x, at))
    return db


def test_rebuild_and_pages(mccdb):
    data = mcc_site.rebuild()
    assert data["totals"]["group_games"] == 3 and data["nights"][0]["date"] == "2026-10-17"
    page, status = mcc_site.page_data()
    assert status == 200 and "night_games" not in page and page["trees"]
    night, status = mcc_site.night_data("2026-10-17")
    assert status == 200 and len(night["games_list"]) == 3 and night["prev"] is None
    assert mcc_site.night_data("2026-10-16")[1] == 404
    assert mcc_site.night_data("nope")[1] == 400

    c = bot.app.test_client()
    assert c.get("/mcc").status_code == 200
    assert c.get("/api/mcc").get_json()["totals"]["nights"] == 1
    assert c.get("/mcc/night/2026-10-17").status_code == 200
    assert c.get("/api/mcc/night/2026-10-17").get_json()["games"] == 3
    assert c.get("/mcc/night/2026-10-16").status_code == 404
    # no Infinite night that day: /night/<date> sends you to the MCC night
    r = c.get("/night/2026-10-17")
    assert r.status_code == 302 and r.headers["Location"].endswith("/mcc/night/2026-10-17")
    # the calendar month carries the MCC night and lets you go back to it
    cal = c.get("/api/calendar?month=2026-10").get_json()
    day = next(d for d in cal["days"] if d["date"] == "2026-10-17")
    assert day["mcc"]["games"] == 3 and cal["mcc_nights"] == 1
    year = c.get("/api/calendar?year=2026").get_json()
    oct17 = next(d for m in year["months"] for d in m["days"] if d["date"] == "2026-10-17")
    assert oct17["mcc"]["games"] == 3
    # Roots has the MCC chapter
    assert c.get("/api/roots").get_json()["mcc"]["nights"] == 1


def test_refresh_after_ingest(mccdb, monkeypatch):
    calls = []
    monkeypatch.setattr(mcc_site, "safe_rebuild", lambda: calls.append(1))
    mcc_site.refresh_after_ingest(0)              # no snapshot yet: builds
    assert calls == [1]
    mcc_site.rebuild()
    mcc_site.refresh_after_ingest(0)              # nothing new: keeps it
    assert calls == [1]
    mcc_site.refresh_after_ingest(2)
    assert calls == [1, 1]


def test_pages_without_snapshot(database):
    c = bot.app.test_client()
    assert c.get("/mcc").status_code == 404
    assert c.get("/api/mcc/night/2026-10-17").status_code == 404
