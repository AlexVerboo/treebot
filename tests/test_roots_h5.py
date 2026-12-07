"""Trees Roots, chapter 1: the Halo 5 era (roots_h5.py, /roots, /roots/h5/<day>)."""

import datetime as dt
import uuid

import pytest

import app as bot
import roots_h5 as rh
from test_halo5 import ALPINE_BASE, SLAYER, TRUTH_VARIANT

D = dt.date
W, T, L, DNF = 3, 2, 1, 0
A, B, C, J = "1", "2", "3", "4"        # J = joined in Infinite


def g(day, players, variant=TRUTH_VARIANT, base=ALPINE_BASE, mode=SLAYER):
    return {"match_id": str(uuid.uuid4()), "day": day, "variant": variant, "base": base,
            "mode": mode, "players": players}


def tree(x, gt, since, era="Halo 5", source="calculated", first_h5=None):
    return {"xuid": x, "gamertag": gt, "tree_since": since, "tree_era": era, "source": source,
            "first_h5": first_h5}


TREES = [tree(A, "Alpha", D(2015, 10, 27)), tree(B, "Bravo", D(2015, 10, 30)),
         tree(C, "Hidan MX", D(2021, 6, 24)),
         tree(J, "ElPrimoJorge", D(2023, 4, 8), era="Infinite", first_h5=D(2016, 11, 24))]


# ---------- pure ----------
def test_outcome():
    assert rh.outcome([W, W]) == "W" and rh.outcome([L, L, DNF]) == "L"
    assert rh.outcome([T, T]) == "T"
    assert rh.outcome([W, L]) == "X"                 # Trees on both teams: an infiltration
    assert rh.outcome([DNF, DNF]) is None


def test_build_chapter():
    games = [g(D(2015, 10, 27), [(A, W), (B, W)]), g(D(2015, 10, 30), [(A, L), (B, L)]),
             g(D(2016, 2, 1), [(A, W), (B, L)]),
             g(D(2021, 6, 24), [(A, W), (C, W)], variant="nope", base=ALPINE_BASE),
             g(D(2021, 6, 24), [(B, T), (C, T)], mode="nope")]
    d = rh.build(games, TREES, {"hidanmx": "https://pic/h.png"})
    assert (d["first_day"], d["last_day"], d["years_played"]) == ("2015-10-27", "2021-06-24", 7)
    assert (d["days"], d["games"], d["wins"], d["losses"], d["ties"], d["infiltrations"]) == (4, 5, 2, 1, 1, 1)
    assert d["win_pct"] == 50                        # infiltrations stay out of the record
    assert [y["year"] for y in d["years"]] == list(range(2015, 2022))
    y15 = d["years"][0]
    assert (y15["days"], y15["games"], y15["wins"], y15["losses"]) == (2, 2, 1, 1)
    assert y15["months"][9] == {"month": "2015-10", "days": 2, "level": 1, "first_day": "2015-10-27"}
    assert d["years"][1]["infiltrations"] == 1 and d["years"][1]["win_pct"] is None
    arr = {a["gamertag"]: a for a in d["arrivals"]}
    assert list(arr) == ["Alpha", "Bravo", "Hidan MX"]          # Halo 5 era only, by date
    assert arr["Alpha"]["since_launch"] and arr["Bravo"]["since_launch"]
    hidan = arr["Hidan MX"]
    assert not hidan["since_launch"] and hidan["approx"] and hidan["gamerpic"] == "https://pic/h.png"
    assert hidan["day_games"] == 2
    assert hidan["games"][0] == {"map": "Alpine", "mode": "Slayer", "result": "W",
                                 "trees": ["Alpha", "Hidan MX"]}
    assert hidan["games"][1]["mode"] == "Unknown mode" and hidan["games"][1]["result"] == "T"
    assert d["since_launch"] == 2
    assert d["days_by_tree"]["Alpha"] == {"2015": 2, "2016": 1, "2021": 1}
    assert d["bridge"]["from_h5"] == ["Alpha", "Bravo", "Hidan MX"]
    jorge = d["bridge"]["joined_infinite"][0]
    assert jorge["gamertag"] == "ElPrimoJorge" and jorge["had_h5"] and jorge["first_h5"] == "2016-11-24"


def test_era_ends_with_infinite_and_returns_apart():
    games = [g(D(2015, 10, 27), [(A, W), (B, W)]), g(D(2021, 11, 14), [(A, L), (B, L)]),
             g(D(2024, 5, 1), [(A, W), (B, W)]), g(D(2024, 5, 1), [(A, W), (B, L)]),
             g(D(2026, 3, 14), [(A, L), (C, L)])]
    d = rh.build(games, TREES, {})
    assert (d["last_day"], d["years_played"], d["games"]) == ("2021-11-14", 7, 2)
    assert [y["year"] for y in d["years"]][-1] == 2021
    assert d["returns"] == [
        {"day": "2024-05-01", "games": 2, "wins": 1, "losses": 0, "ties": 0, "infiltrations": 1, "win_pct": 100},
        {"day": "2026-03-14", "games": 1, "wins": 0, "losses": 1, "ties": 0, "infiltrations": 0, "win_pct": 0}]


def test_build_empty():
    d = rh.build([], TREES, {})
    assert d["games"] == 0 and d["first_day"] is None and d["arrivals"][0]["games"] == []


def test_day_page():
    day = D(2021, 6, 24)
    games = [g(day, [(A, W), (C, W)]), g(day, [(A, W), (C, L)])]
    d = rh.day_page(day, games, TREES)
    assert d["games"] == 2 and d["wins"] == 1 and d["infiltrations"] == 1
    assert d["arrived"] == ["Hidan MX"]
    assert d["trees"] == [{"gamertag": "Alpha", "games": 2}, {"gamertag": "Hidan MX", "games": 2}]
    assert d["matches"][1]["result"] == "X"


# ---------- with the database ----------
def seed(database):
    database.sync_players({1: "Alpha", 2: "Bravo", 3: "Hidan MX", 4: "ElPrimoJorge"})
    rows = {
        1: [("00000000-0000-0000-0000-000000000001", D(2015, 10, 27), ALPINE_BASE, TRUTH_VARIANT, SLAYER, W),
            ("00000000-0000-0000-0000-000000000002", D(2016, 11, 24), ALPINE_BASE, TRUTH_VARIANT, SLAYER, L)],
        2: [("00000000-0000-0000-0000-000000000001", D(2015, 10, 27), ALPINE_BASE, TRUTH_VARIANT, SLAYER, W)],
        4: [("00000000-0000-0000-0000-000000000002", D(2016, 11, 24), ALPINE_BASE, TRUTH_VARIANT, SLAYER, L)],
    }
    database.h5_scan_state([1, 2, 3, 4])
    for x, r in rows.items():
        database.h5_save_page(x, r, len(r), True)
    database.save_tree_since({
        "1": {"tree_since": D(2015, 10, 27), "tree_era": "Halo 5", "source": "calculated",
              "calc": D(2015, 10, 27), "first_h5": D(2015, 10, 27), "first_inf": None},
        "2": {"tree_since": D(2015, 10, 27), "tree_era": "Halo 5", "source": "calculated",
              "calc": D(2015, 10, 27), "first_h5": D(2015, 10, 27), "first_inf": None},
        "4": {"tree_since": D(2023, 4, 8), "tree_era": "Infinite", "source": "calculated",
              "calc": D(2023, 4, 8), "first_h5": D(2016, 11, 24), "first_inf": None},
    })


@pytest.fixture
def web():
    rh.clear_cache()
    import roots
    roots.clear_cache()
    yield bot.app.test_client()
    rh.clear_cache()
    roots.clear_cache()


def test_chapter_and_day_pages(database, web):
    seed(database)
    data = rh.rebuild()
    assert data["games"] == 1                         # Jorge's 2016 game: not a Halo 5-era group game
    assert data["first_day"] == "2015-10-27" and data["wins"] == 1
    assert [a["gamertag"] for a in data["arrivals"]] == ["Alpha", "Bravo"]
    assert data["bridge"]["joined_infinite"][0]["had_h5"]

    api = web.get("/api/roots").get_json()
    assert api["halo5"]["games"] == 1
    page = web.get("/roots")
    assert page.status_code == 200 and b"Halo 5 era" in page.data

    day = web.get("/api/roots/h5/2015-10-27").get_json()
    assert day["games"] == 1 and day["arrived"] == ["Alpha", "Bravo"]
    assert day["matches"][0]["map"] == "Truth"
    assert web.get("/roots/h5/2015-10-27").status_code == 200
    assert web.get("/roots/h5/2016-11-24").status_code == 404      # no Halo 5-era group game
    assert web.get("/api/roots/h5/someday").status_code == 400


def test_roots_without_chapter(database, web):
    database.sync_players({1: "Alpha"})
    assert web.get("/api/roots").get_json()["halo5"] is None
    assert web.get("/roots").status_code == 200


# ---------- Halo 5 days on the calendar ----------
def test_calendar_days_pure():
    days = rh.calendar_days([g(D(2015, 10, 27), [(A, W), (B, W)]), g(D(2015, 10, 27), [(A, W), (B, L)]),
                             g(D(2022, 3, 1), [(A, L), (B, L), (C, L)])])
    assert days["2015-10-27"] == {"games": 2, "wins": 1, "losses": 0, "ties": 0, "infiltrations": 1,
                                  "trees": 2, "level": 1}
    assert days["2022-03-01"]["losses"] == 1 and days["2022-03-01"]["trees"] == 3   # later days too


def test_calendar_and_night_with_halo5(database, web):
    import calendar_page
    calendar_page.clear_cache()
    seed(database)
    data = rh.rebuild()
    assert data["calendar_days"]["2015-10-27"]["games"] == 1
    cal = web.get("/api/calendar?month=2015-10").get_json()
    day = next(d for d in cal["days"] if d["date"] == "2015-10-27")
    assert day["h5"]["games"] == 1 and cal["h5_days"] == 1
    assert cal["first_night"] <= "2015-10-27"          # the calendar reaches back to Halo 5
    year = web.get("/api/calendar?year=2015").get_json()
    assert next(m for m in year["months"] if m["month"] == "2015-10")["h5_days"] == 1
    r = web.get("/night/2015-10-27")                    # no Infinite night: go to the Halo 5 day
    assert r.status_code == 302 and r.headers["Location"].endswith("/roots/h5/2015-10-27")
    assert web.get("/night/2015-10-28").status_code == 404
