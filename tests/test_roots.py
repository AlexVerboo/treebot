"""Trees Roots (/roots): years, when each Tree joined, milestones, history progress."""

import datetime as dt

import pytest

import app as bot
import roots
from test_calendar_search import seed

D = dt.date


def night(d, games=3, w=2, l=1, t=0):
    return (d, games, w, l, t)


# ---------- pure ----------
def test_years_cover_every_year_with_months():
    nights = [night(D(2021, 11, 15), 5, 3, 2), night(D(2021, 11, 16)), night(D(2023, 2, 1), 4, 1, 2, 1)]
    ys = roots.years(nights, D(2024, 3, 10))
    assert [y["year"] for y in ys] == [2021, 2022, 2023, 2024]           # empty years included
    y21 = ys[0]
    assert (y21["nights"], y21["games"], y21["wins"], y21["losses"]) == (2, 8, 5, 3)
    assert y21["win_pct"] == 62
    nov = y21["months"][10]
    assert nov == {"month": "2021-11", "nights": 2, "games": 8, "level": 1, "future": False}
    assert ys[1]["nights"] == 0 and ys[1]["win_pct"] is None
    assert ys[3]["months"][3]["future"] and not ys[3]["months"][2]["future"]


def test_month_level():
    assert [roots.month_level(n) for n in (0, 1, 3, 4, 8, 9, 14, 15, 30)] == [0, 1, 1, 2, 2, 3, 3, 4, 4]


def test_longest_run_counts_consecutive_days_and_prefers_the_latest():
    dates = [D(2022, 1, 1), D(2022, 1, 2), D(2022, 1, 5), D(2022, 1, 6), D(2022, 1, 8)]
    assert roots.longest_run(dates) == {"nights": 2, "from": D(2022, 1, 5), "to": D(2022, 1, 6)}
    assert roots.longest_run([])["nights"] == 0


def test_milestones():
    nights = [night(D(2022, 1, 1) + dt.timedelta(days=2 * i), games=3) for i in range(120)]
    nights[10] = night(nights[10][0], games=14, w=9, l=5)
    nights[50] = night(nights[50][0], games=14, w=7, l=7)               # tie: the first one wins
    m = roots.milestones(nights)
    assert m["biggest"]["date"] == nights[10][0].isoformat() and m["biggest"]["games"] == 14
    assert m["run"]["nights"] == 1
    assert m["numbered"] == [{"n": 100, "date": nights[99][0].isoformat()}]
    assert roots.milestones([]) == {"biggest": None, "run": None, "numbered": []}


def test_trees_joined_and_since_launch():
    hist = [
        {"night_date": D(2021, 11, 16), "xuid": "1", "gamertag": "Old Timer", "active": True, "games": 4},
        {"night_date": D(2021, 11, 16), "xuid": "9", "gamertag": "Gone Guy", "active": False, "games": 4},
        {"night_date": D(2022, 6, 3), "xuid": "2", "gamertag": "New Kid", "active": True, "games": 2},
        {"night_date": D(2022, 6, 3), "xuid": "1", "gamertag": "Old Timer", "active": True, "games": 2},
        {"night_date": D(2023, 1, 9), "xuid": "2", "gamertag": "New Kid", "active": True, "games": 5},
    ]
    joined, by_year = roots.trees(hist, {"oldtimer": "https://x.test/o.png"}, [2021, 2022, 2023])
    assert [(m["gamertag"], m["first_night"], m["since_launch"]) for m in joined] == [
        ("Old Timer", "2021-11-16", True), ("New Kid", "2022-06-03", False)]
    assert joined[0]["gamerpic"] == "https://x.test/o.png" and joined[0]["nights"] == 2
    assert joined[1]["games"] == 7
    assert by_year[1] == {"gamertag": "New Kid", "gamerpic": "",
                          "years": {"2021": 0, "2022": 1, "2023": 1}}


def test_progress():
    status = {"members": 3, "scanned": 3, "pending": 0, "done": 50}
    assert roots.progress(status, D(2021, 11, 15))["complete"] is True
    assert roots.progress({**status, "pending": 9}, D(2023, 1, 1)) == {
        "loaded_from": "2023-01-01", "complete": False, "pending": 9, "done": 50}
    assert roots.progress({**status, "scanned": 1}, None)["complete"] is False
    assert roots.progress(None, None)["complete"] is None


# ---------- with the database ----------
@pytest.fixture
def web():
    roots.clear_cache()
    yield bot.app.test_client()
    roots.clear_cache()


def test_roots_page_data(database):
    seed(database)
    data, status = roots.page_data(today=D(2026, 2, 10))
    assert status == 200
    assert data["first_night"] == "2025-12-30" and data["nights"] == 4 and data["games"] == 7
    assert [y["year"] for y in data["years"]] == [2025, 2026]
    assert data["years"][1]["months"][0]["nights"] == 3
    assert [m["gamertag"] for m in data["joined"]] == ["Alpha Wolf", "Bravo", "Snake Magic"]
    assert data["since_launch"] == 0
    assert data["progress"]["complete"] is False          # nothing scanned in the test database
    assert data["milestones"]["biggest"]["games"] == 2


def test_roots_routes(database, web):
    seed(database)
    r = web.get("/roots")
    assert r.status_code == 200 and b"Trees <span>Roots</span>" in r.data
    assert b'<a href="/roots" aria-current="page">Roots</a>' in r.data
    assert web.get("/api/roots").get_json()["nights"] == 4


def test_roots_without_database(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/roots").status_code == 503
    assert "error" in web.get("/api/roots").get_json()
