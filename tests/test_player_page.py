"""Player page: rate math, strong/weak maps, duos, the SQL and the Flask routes."""

import datetime as dt
import uuid

import pytest

import app as bot
import player_page

UTC = dt.timezone.utc
CFG = {"trend_days": 30, "window_days": 90, "duo_min_games": 5, "map_min_games": 3}


def sums(games, wins, kills=0, deaths=0, assists=0, **extra):
    return {"games": games, "wins": wins, "kills": kills, "deaths": deaths, "assists": assists,
            **extra}


# ---------- pure ----------
def test_rates_zero_games_is_all_none():
    r = player_page.rates(sums(0, 0))
    assert r["games"] == 0 and r["kd"] is None and r["win_pct"] is None


def test_rates_math():
    r = player_page.rates(sums(4, 3, kills=40, deaths=20, assists=12, damage_dealt=16000,
                               shots_hit=50, shots_fired=200))
    assert r["win_pct"] == 75.0 and r["kd"] == 2.0 and r["kda_pg"] == 6.0
    assert r["dmg_pg"] == 4000 and r["accuracy"] == 25.0 and r["losses"] == 1


def test_strong_and_weak_maps_do_not_overlap():
    rows = [{"map": "A", **sums(10, 8)}, {"map": "B", **sums(10, 6)}, {"map": "C", **sums(10, 5)},
            {"map": "D", **sums(10, 2)}, {"map": "E", **sums(2, 0)}]   # E: too few games
    full, strong, weak = player_page.strong_weak(rows, "map", 3)
    assert [r["map"] for r in strong] == ["A", "B", "C"]
    assert [r["map"] for r in weak] == ["D"]
    assert len(full) == 5


def test_no_weak_list_with_few_maps():
    rows = [{"map": "A", **sums(5, 1)}, {"map": "B", **sums(5, 0)}]
    _, strong, weak = player_page.strong_weak(rows, "map", 3)
    assert len(strong) == 2 and weak == []


def test_duos_filter_and_order():
    rows = [{"gamertag": "X", "active": True, **sums(8, 6)},
            {"gamertag": "Y", "active": True, **sums(4, 4)},
            {"gamertag": "Z", "active": True, **sums(10, 9)}]
    assert [d["gamertag"] for d in player_page.duos(rows, 5)] == ["Z", "X"]


# ---------- with the database ----------
def _seed(db, now):
    db.sync_players({"101": "Alpha One", "102": "Bravo", "103": "Charlie"})
    for n in range(8):
        when = now - dt.timedelta(days=n % 4, hours=2)
        mid = str(uuid.UUID(int=7000 + n))
        outcome = "win" if n < 6 else "loss"
        db.save_match(
            {"match_id": mid, "start_time": when, "map_name": "Live Fire" if n % 2 else "Recharge",
             "mode": "Slayer", "is_ranked": False},
            [{"match_id": mid, "team_id": 0, "outcome": outcome, "score": 50},
             {"match_id": mid, "team_id": 1, "outcome": "loss" if outcome == "win" else "win",
              "score": 45}],
            [{"match_id": mid, "xuid": "101", "start_time": when, "team_id": 0, "outcome": outcome,
              "kills": 12, "deaths": 6, "assists": 3, "damage_dealt": 4000, "shots_hit": 40,
              "shots_fired": 100, "personal_score": 1500},
             {"match_id": mid, "xuid": "102", "start_time": when, "team_id": 0, "outcome": outcome,
              "kills": 6, "deaths": 6, "assists": 6, "damage_dealt": 3000, "personal_score": 900}])


def test_load_player_from_database(database):
    now = dt.datetime.now(UTC)
    _seed(database, now)
    player_page.clear_cache()
    data = player_page.load("alphaone", roles_for=lambda gt: ["Roamer"],
                            profile_for=lambda gt: "https://example.test/p")
    assert data["gamertag"] == "Alpha One" and data["roles"] == ["Roamer"]
    s = data["trend_summary"]
    assert s["games"] == 8 and s["wins"] == 6 and s["kd"] == 2.0 and s["accuracy"] == 40.0
    assert data["group"]["games"] == 16
    assert sum(d["games"] for d in data["trend"]) == 8
    assert {m["map"] for m in data["maps"]} == {"Live Fire", "Recharge"}
    assert data["duos"][0]["gamertag"] == "Bravo" and data["duos"][0]["games"] == 8
    assert len(data["recent"]) == 8 and data["recent"][0]["score"] in ("50-45", "45-50")
    with pytest.raises(player_page.NotFound):
        player_page.load("nobody")


def test_sheets_failure_does_not_break_the_page(database):
    _seed(database, dt.datetime.now(UTC))
    player_page.clear_cache()

    def boom(gt):
        raise RuntimeError("Sheets down")
    data = player_page.load("Bravo", roles_for=boom, profile_for=boom)
    assert data["roles"] == [] and data["trend_summary"]["games"] == 8


# ---------- routes ----------
@pytest.fixture
def web(monkeypatch, sent_alerts):
    monkeypatch.setattr(bot._side_executor, "submit", lambda fn, *a: None)
    player_page.clear_cache()
    return bot.app.test_client()


def test_routes_without_database_are_503(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/player/Alpha").status_code == 503
    assert web.get("/api/player/Alpha").status_code == 503


def test_routes_with_database(web, database, monkeypatch):
    _seed(database, dt.datetime.now(UTC))
    monkeypatch.setattr(bot, "_roles_for", lambda gt: [])
    monkeypatch.setattr(bot, "_profile_for", lambda gt: "")
    r = web.get("/player/Alpha%20One")
    assert r.status_code == 200 and b"Alpha One" in r.data
    j = web.get("/api/player/alpha one").get_json()
    assert j["trend_summary"]["games"] == 8
    r = web.get("/player/Ghost")
    assert r.status_code == 404 and b"know that Tree" in r.data


# ---------- Members page ----------
def _sheet_members(monkeypatch):
    import sheets
    monkeypatch.setattr(sheets, "get_members", lambda: [
        {"gamertag": "Alpha One", "profile": "https://example.test/a"},
        {"gamertag": "Bravo", "profile": ""}])
    monkeypatch.setattr(sheets, "get_roles", lambda: (["Roamer"], {"alpha one": ["Roamer"]}))


def test_members_page_without_database_uses_initials(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    _sheet_members(monkeypatch)
    j = web.get("/api/members").get_json()
    assert [m["gamertag"] for m in j["members"]] == ["Alpha One", "Bravo"]
    assert j["members"][0]["roles"] == ["Roamer"] and j["members"][0]["gamerpic"] == ""
    r = web.get("/members")
    assert r.status_code == 200 and b"Bravo" in r.data and b'href="/members" aria-current="page"' in r.data


def test_members_page_with_gamerpics(web, database, monkeypatch):
    _sheet_members(monkeypatch)
    database.sync_players({"101": "Alpha One", "102": "Bravo"})
    database.save_gamerpics({"101": "https://x.test/alpha.png"})
    pics = {m["gamertag"]: m["gamerpic"] for m in web.get("/api/members").get_json()["members"]}
    assert pics == {"Alpha One": "https://x.test/alpha.png", "Bravo": ""}


def test_player_page_shows_gamerpic(web, database, monkeypatch):
    _seed(database, dt.datetime.now(UTC))
    database.save_gamerpics({"101": "https://x.test/alpha.png"})
    monkeypatch.setattr(bot, "_roles_for", lambda gt: [])
    monkeypatch.setattr(bot, "_profile_for", lambda gt: "")
    r = web.get("/player/Alpha%20One")
    assert r.status_code == 200 and b"https://x.test/alpha.png" in r.data


def test_members_link_is_in_the_top_bar(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(bot, "site_data", lambda: {"records": {}, "members": [], "updated": "now"})
    r = web.get("/")
    assert r.status_code == 200 and b'<a href="/members">Members</a>' in r.data


def test_top_bar_has_only_members_calendar_roles_halo5(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(bot, "site_data", lambda: {"records": {}, "members": [], "club69": [],
                                                    "updated": "now"})
    import re
    html = web.get("/records").get_data(as_text=True)
    links = re.search(r'<div class="links">(.*?)</div>', html, re.S).group(1)
    assert re.findall(r'>([^<]+)</a>', links) == ["Members", "Calendar", "Roles", "Halo 5"]


def test_members_page_activity(web, database, monkeypatch):
    import datetime as dt
    _seed(database, dt.datetime.now(UTC))
    import nights
    nights.recompute_range(dt.datetime.now(UTC) - dt.timedelta(days=3), dt.datetime.now(UTC))
    monkeypatch.setattr(bot.sheets, "get_members", lambda: [
        {"gamertag": "Alpha One", "profile": ""}, {"gamertag": "Bravo", "profile": ""}])
    monkeypatch.setattr(bot.sheets, "get_roles", lambda: (["Roamer"], {"Bravo": ["Roamer"]}))
    data = web.get("/api/members").get_json()
    assert data["activity"] is True
    by = {m["gamertag"]: m for m in data["members"]}
    assert by["Bravo"]["roles"] == ["Roamer"]
    assert set(by["Alpha One"]) >= {"recent_nights", "last_night"}
    html = web.get("/members").get_data(as_text=True)
    assert 'id="chips"' in html and 'data-sort="active"' in html


def test_members_page_without_database(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(bot.sheets, "get_members", lambda: [{"gamertag": "Alpha One", "profile": ""}])
    monkeypatch.setattr(bot.sheets, "get_roles", lambda: ([], {}))
    data = web.get("/api/members").get_json()
    assert data["activity"] is False and data["members"][0]["recent_nights"] is None
