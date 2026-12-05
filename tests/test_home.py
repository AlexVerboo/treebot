"""The home page (/): last night, this month, Most Wanted top 3, the Trees; records on /records."""

import datetime as dt

import pytest

import app as bot
import calendar_page
import home
import most_wanted
from test_calendar_search import cdmx, seed


@pytest.fixture
def web():
    home.clear_cache()
    calendar_page.clear_cache()
    most_wanted.clear_cache()
    yield bot.app.test_client()
    home.clear_cache()
    calendar_page.clear_cache()
    most_wanted.clear_cache()


# ---------- without a database ----------
def test_home_renders_without_database(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    r = web.get("/")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert 'id="site-search"' in html
    for href in ("/calendar", "/most-wanted", "/wingmen", "/records", "/members", "/roles"):
        assert f'href="{href}"' in html, href
    data = web.get("/api/home").get_json()
    assert data["database"] is False and data["last_night"] is None and data["errors"] == []


def test_records_moved_to_their_own_page(web, monkeypatch):
    monkeypatch.setattr(bot, "site_data", lambda: {"records": {}, "members": [], "club69": [],
                                                    "updated": "now"})
    r = web.get("/records")
    assert r.status_code == 200 and "<title>Records · Trees in Space</title>" in r.get_data(as_text=True)
    assert b'data-tab="records"' in r.data and b'data-tab="maps"' in r.data    # a tab of Maps & Modes
    assert b'<a href="/records"><b>' in web.get("/").data            # reached from the home page cards
    assert b"<title>Trees in Space</title>" in web.get("/").data


def test_home_has_welcome_sound_button(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    html = web.get("/").get_data(as_text=True)
    assert 'id="hello"' in html
    assert "/static/sounds/welcome-to-trees-in-space.mp3" in html
    r = web.get("/static/sounds/welcome-to-trees-in-space.mp3")
    assert r.status_code == 200 and len(r.data) > 1000
    r.close()


# ---------- with the database ----------
def test_home_data(database, web):
    seed(database)
    database.save_gamerpics({"2533274800000001": "https://x.test/a.png"})
    data = home.build(now=cdmx(2026, 1, 10, 12))
    assert data["errors"] == []
    n = data["last_night"]
    assert n["date"] == "2026-01-07" and not n["live"]       # 00:30 on Jan 8 counts for Jan 7
    assert n["games"] == 2 and n["record"]
    assert {p["gamertag"] for p in n["attendance"]} == {"Alpha Wolf", "Bravo"}
    m = data["month"]
    assert m["month"] == "2026-01" and m["totals"]["nights"] == 3 and m["totals"]["games"] == 6
    assert [d["day"] for d in m["days"] if d["games"]] == [2, 5, 7]
    t = data["trees"]
    assert t["nights"] == 4 and t["games"] == 7 and t["first_night"] == "2025-12-30"
    assert len(t["members"]) == 3
    alpha = next(x for x in t["members"] if x["gamertag"] == "Alpha Wolf")
    assert alpha["gamerpic"] == "https://x.test/a.png" and alpha["recent_nights"] == 3


def test_home_tonight_is_live(database):
    seed(database)
    n = home.build(now=cdmx(2026, 1, 7, 23))["last_night"]
    assert n["date"] == "2026-01-07" and n["live"]


def test_home_most_wanted_top_by_bounty(database, monkeypatch):
    seed(database)
    poster = lambda gt, bounty, enc, declared=False: {
        "gamertag": gt, "gamerpic": None, "bounty": bounty, "encounters": enc,
        "record": "1-2-0", "declared": declared, "label_text": "Even rival"}
    page = {"declared": [poster("Nemesis", 300, 4, True), poster("Unmet", 999, 0, True)],
            "posters": [poster("Big", 900, 12), poster("Mid", 300, 10)],
            "others": [poster("Small", 100, 10)]}
    monkeypatch.setattr(most_wanted, "page_data", lambda: (page, 200))
    top = home.build(now=cdmx(2026, 1, 10, 12))["wanted"]
    assert [c["gamertag"] for c in top] == ["Big", "Mid", "Nemesis"]   # ties: more encounters first
    assert top[2]["declared"] is True


def test_one_broken_section_does_not_break_the_page(database, web, monkeypatch):
    seed(database)
    def boom():
        raise RuntimeError("no snapshot")
    monkeypatch.setattr(most_wanted, "page_data", boom)
    data = home.build(now=cdmx(2026, 1, 10, 12))
    assert data["errors"] == ["most wanted"] and data["wanted"] == []
    assert data["last_night"] and data["month"] and data["trees"]
    assert web.get("/").status_code == 200
