"""Wingmen (Phase 4): non-members on our side, Honorary Trees, graduated, the page."""

import asyncio
import datetime as dt

import pytest

import ingest
import most_wanted as mw
import nights
import sheets
import wingmen as wg
from fakes import T0, FakeHalo, match, mid

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
R1, R2 = "2533274811111111", "2533274822222222"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}


def run(coro):
    return asyncio.run(coro)


def group_game(n, start, outcome="win"):
    """A and B on team 0 with R1 (a wingman); R2 always on team 1 (a rival)."""
    teams = ((0, outcome, 50), (1, "loss" if outcome == "win" else "win", 40))
    other = "loss" if outcome == "win" else "win"
    return match(n, start, [(A, 0, outcome, 10), (B, 0, outcome, 8),
                            (R1, 0, outcome, 6), (R2, 1, other, 5)], teams=teams)


def _raw(n, outcome, players):
    return {"match_id": mid(n), "start_time": T0 + dt.timedelta(hours=n), "map": "Live Fire",
            "mode": "Slayer", "teams": [{"team_id": 0, "outcome": outcome, "score": 50},
                                        {"team_id": 1, "outcome": "loss", "score": 40}],
            "players": players}


# ---------- pure ----------
def test_together_counts_only_our_team():
    squad = [{"xuid": A, "gamertag": "Alpha", "team_id": 0, "outcome": "win",
              "kills": 10, "deaths": 5},
             {"xuid": B, "gamertag": "Bravo", "team_id": 0, "outcome": "win",
              "kills": 8, "deaths": 6}]
    games = nights.group_games([_raw(1, "win", squad)], 2)
    rows = [{"match_id": mid(1), "xuid": R1, "team_id": 0, "kills": 7, "deaths": 3},  # wingman
            {"match_id": mid(1), "xuid": R2, "team_id": 1, "kills": 3, "deaths": 9},  # rival
            {"match_id": mid(1), "xuid": C, "team_id": 0, "kills": 1, "deaths": 1}]   # member
    aggs = wg.together(games, rows, members=[A, B, C])
    assert list(aggs) == [R1]
    a = aggs[R1]
    assert (a["games"], a["wins"], a["losses"]) == (1, 1, 0)
    assert a["them"]["kills"] == 7 and a["with"] == {"Alpha": 1, "Bravo": 1}
    assert a["us"] == {"player_games": 2, "kills": 18, "deaths": 11}
    assert wg.baseline(games) == {"games": 1, "wins": 1, "losses": 0, "ties": 0,
                                  "win_pct": 100, "kd": 1.64}


def _agg(x, games, wins):
    a = wg._empty(x, T0)
    a.update(games=games, wins=wins, losses=games - wins, last_seen=T0)
    a["them"].update(games=games, kills=games * 10, deaths=games * 5)
    return a


def test_build_honorary_frequent_and_graduated():
    cfg = {**wg.config(), "min_games": 3}
    aggs = {R1: _agg(R1, 4, 3), R2: _agg(R2, 10, 4), "9": _agg("9", 2, 2)}
    profiles = {R1: {"gamertag": "Buddy"}, R2: {"gamertag": "Pal"}, "9": {"gamertag": "Rare"}}
    hon = [{"gamertag": "Buddy", "xuid": R1, "alias": "Bud", "notes": None,
            "nominated_by": "Hidan MX", "nominated_on": None},
           {"gamertag": "Charlie", "xuid": C, "alias": None, "notes": None,
            "nominated_by": "Bravo", "nominated_on": "2026-12-01"},
           {"gamertag": "Ghost", "xuid": None, "alias": None, "notes": None,
            "nominated_by": None, "nominated_on": None}]
    base = {"win_pct": 50, "kd": 1.1}
    out = wg.build(aggs, profiles, hon, {A: "Alpha", C: "Charlie"}, cfg, base)
    assert [c["gamertag"] for c in out["honorary"]] == ["Buddy", "Ghost"]
    buddy = out["honorary"][0]
    assert buddy["record"] == "3-1-0" and buddy["win_pct"] == 75 and buddy["lift"] == 25
    assert buddy["honorary"] and buddy["alias"] == "Bud" and buddy["them"]["kd"] == 2.0
    assert out["honorary"][1]["games"] == 0                       # not found: still listed
    assert out["graduated"] == [{"gamertag": "Charlie", "member_gamertag": "Charlie",
                                 "alias": None, "nominated_by": "Bravo",
                                 "nominated_on": "2026-12-01"}]
    assert [c["gamertag"] for c in out["frequent"]] == ["Pal"]    # Buddy honorary, Rare < 3
    assert out["frequent"][0]["lift"] == -10


def test_parse_honorary_sheet(monkeypatch):
    monkeypatch.setattr(sheets, "_optional_values", lambda name: [
        ["Gamertag", "Apodo", "Notas", "Nominado por", "Fecha"],
        ["Buddy", "Bud", "Always revives", "Hidan MX", "01/12/2026"], ["buddy", "", "", "", ""]])
    out = sheets.get_honorary_trees()
    assert out == [{"gamertag": "Buddy", "alias": "Bud", "notes": "Always revives",
                    "nominated_by": "Hidan MX", "nominated_on": dt.date(2026, 12, 1),
                    "position": 0}]


# ---------- database ----------
def _seed(database, now):
    games = [group_game(n, now - dt.timedelta(days=n), "win" if n % 4 else "loss")
             for n in range(1, 13)]
    halo = FakeHalo({A: list(games), B: list(games)},
                    gamerpics={R1: "https://pic/r1.png", R2: "https://pic/r2.png"})
    run(ingest.run(halo, MEMBERS, days=3650, refresh_wanted=False))
    return halo


def test_refresh_syncs_sheet_and_finds_graduated(database, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    halo = _seed(database, now)
    monkeypatch.setattr(sheets, "get_honorary_trees", lambda: [
        {"gamertag": "Charlie", "alias": None, "notes": None, "nominated_by": "Bravo",
         "nominated_on": None, "position": 0}])
    run(wg.refresh(halo, now=now))                         # profiles + sheet
    out = wg.lists(now)
    assert [c["gamertag"] for c in out["frequent"]] == ["gt" + R1]   # R2 was a rival
    f = out["frequent"][0]
    assert f["games"] == 12 and f["record"] == "9-3-0" and f["gamerpic"] == "https://pic/r1.png"
    assert out["baseline"]["games"] == 12
    assert out["graduated"][0]["member_gamertag"] == "Charlie" and out["honorary"] == []


def test_refresh_never_raises(database, monkeypatch, sent_alerts):
    monkeypatch.setattr(wg, "compute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    run(wg.refresh(FakeHalo({})))
    assert sent_alerts and sent_alerts[-1][1] == "wingmen"


@pytest.fixture
def web(monkeypatch):
    import app as bot
    mw.clear_cache()
    yield bot.app.test_client()
    mw.clear_cache()


def test_page_without_database_is_503(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/wingmen").status_code == 503
    assert web.get("/api/wingmen").status_code == 503


def test_wingmen_page_and_tabs(web, database, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    halo = _seed(database, now)
    run(mw.refresh_profiles(halo, [R1]))
    database.sync_honoraries([{"gamertag": "gt" + R1, "xuid": R1, "alias": "Bud",
                               "notes": "Always revives", "nominated_by": "Hidan MX",
                               "nominated_on": None, "position": 0}])
    d = web.get("/api/wingmen").get_json()
    h = d["honorary"][0]
    assert h["alias"] == "Bud" and h["record"] == "9-3-0" and h["win_pct"] == 75
    assert h["lift"] == 0 and d["baseline"]["win_pct"] == 75   # every group game had R1
    assert h["with_list"][0]["games"] == 12 and len(h["games_list"]) == 10
    assert h["games_list"][0]["night"] and h["modes_list"][0]["games"] == 12
    assert d["cards"] == [] and d["graduated"] == []
    html = web.get("/wingmen").get_data(as_text=True)
    assert 'href="/wingmen" aria-current="page"' in html and "WINGMEN" in html
    for page in ("/most-wanted", "/blacklist"):
        assert 'href="/wingmen"' in web.get(page).get_data(as_text=True)
    sitebar = open("templates/_sitebar.html").read()
    assert "/wingmen" not in sitebar                     # no link in the top bar


def test_refresh_saves_snapshot_the_page_reads(web, database, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    halo = _seed(database, now)
    database.sync_honoraries([{"gamertag": "gt" + R1, "xuid": R1, "alias": "Bud",
                               "notes": None, "nominated_by": "Hidan MX",
                               "nominated_on": None, "position": 0}])

    async def no_sheet(client):
        return None
    monkeypatch.setattr(wg, "sync_sheet", no_sheet)
    live = web.get("/api/wingmen").get_json()           # no snapshot yet: computed live
    run(wg.refresh(halo, now=now))
    snap = database.get_snapshot(wg.SNAPSHOT_KEY)
    assert snap and snap["honorary"][0]["alias"] == "Bud"
    mw.clear_cache()
    monkeypatch.setattr(wg, "lists", lambda *a, **k: (_ for _ in ()).throw(AssertionError("live")))
    d = web.get("/api/wingmen").get_json()               # from the snapshot, nothing live
    assert d["honorary"][0]["record"] == "9-3-0" and d["baseline"]["games"] == 12
    assert set(d) == set(live)
    assert d["honorary"][0]["games_list"] == live["honorary"][0]["games_list"]
