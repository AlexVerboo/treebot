"""Most Wanted (Phase 4): rivals saved by the ingestion, encounters, bounty, the sheet."""

import asyncio
import datetime as dt
from types import SimpleNamespace as NS

import ingest
import most_wanted as mw
import nights
import sheets
from fakes import T0, FakeHalo, match, mid

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
R1, R2, R3 = "2533274811111111", "2533274822222222", "2533274833333333"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}


def run(coro):
    return asyncio.run(coro)


def with_bot(m):
    """Adds a bot to a fake match (bots are never rivals)."""
    bot = NS(**{**vars(m.players[-1]), "player_id": "bid(1.0)"})
    return NS(**{**vars(m), "players": m.players + (bot,)})


def group_game(n, start, outcome="win", rival_team=1):
    """A and B on team 0, R1 on `rival_team`, R2 always on team 1."""
    teams = ((0, outcome, 50), (1, "loss" if outcome == "win" else "win", 40))
    return match(n, start, [(A, 0, outcome, 10), (B, 0, outcome, 8),
                            (R1, rival_team, "loss", 6), (R2, 1, "loss", 5)], teams=teams)


# ---------- pure ----------
def test_bounty_and_label():
    assert mw.bounty(8, 15, 1) == 4950        # mockup: 24 encounters, they won 15
    assert mw.bounty(9, 3, 0) == 600
    assert mw.bounty(10, 0, 0) == 0           # never below 0
    assert mw.label(3, 10) == "dominates"     # 30 %
    assert mw.label(5, 10) == "even"
    assert mw.label(7, 10) == "customer"
    assert mw.label(0, 0) is None


def test_rival_rows_skip_members_and_bots():
    m = with_bot(match(1, T0, [(A, 0, "win", 10), (R1, 1, "loss", 4)]))
    rows = ingest.rival_rows(m, {A: "Alpha"})
    assert [r["xuid"] for r in rows] == [R1]
    assert rows[0]["team_id"] == 1 and rows[0]["kills"] == 4


def test_plan_rivals_only_group_candidates():
    seen = {mid(1): {A, B}, mid(2): {A}, mid(3): {A, B}, mid(4): {A, C}}
    existing = {(mid(1), A), (mid(1), B), (mid(3), A), (mid(3), B)}
    saved = {mid(1)}
    # 1: complete and saved -> skip; 2: solo -> skip; 3: no rivals yet; 4: not stored
    assert sorted(ingest.plan_rivals(seen, existing, saved)) == [mid(3), mid(4)]


def test_encounters_count_only_the_other_team():
    games_raw = [
        {"match_id": mid(1), "start_time": T0, "map": "Live Fire", "mode": "Slayer",
         "teams": [{"team_id": 0, "outcome": "win", "score": 50},
                   {"team_id": 1, "outcome": "loss", "score": 40}],
         "players": [{"xuid": A, "gamertag": "Alpha", "team_id": 0, "outcome": "win",
                      "kills": 10, "deaths": 5},
                     {"xuid": B, "gamertag": "Bravo", "team_id": 0, "outcome": "win",
                      "kills": 8, "deaths": 6}]},
        {"match_id": mid(2), "start_time": T0 + dt.timedelta(hours=1), "map": "Aquarius",
         "mode": "CTF", "teams": [], "players": [            # solo: not a group game
             {"xuid": A, "gamertag": "Alpha", "team_id": 0, "outcome": "loss"}]},
    ]
    rows = [{"match_id": mid(1), "xuid": R1, "team_id": 1, "kills": 7, "deaths": 9},
            {"match_id": mid(1), "xuid": R2, "team_id": 0, "kills": 3, "deaths": 3},  # teammate
            {"match_id": mid(1), "xuid": C, "team_id": 1, "kills": 1, "deaths": 1},   # member
            {"match_id": mid(2), "xuid": R3, "team_id": 1, "kills": 5, "deaths": 5}]
    aggs = mw.encounters(nights.group_games(games_raw, 2), rows, members=[A, B, C])
    assert list(aggs) == [R1]
    a = aggs[R1]
    assert (a["encounters"], a["wins"], a["losses"]) == (1, 1, 0)
    assert a["them"]["kills"] == 7 and a["faced"] == {"Alpha": 1, "Bravo": 1}
    assert a["modes"] == {"Slayer": [1, 0, 0]} and a["maps"] == {"Live Fire": [1, 0, 0]}


def test_board_declared_first_and_threshold():
    cfg = {**mw.config(), "min_encounters": 2}
    agg = {R1: {"xuid": R1, "encounters": 3, "wins": 1, "losses": 2, "ties": 0,
                "first_seen": T0, "last_seen": T0, "recent": {}, "faced": {}, "modes": {},
                "maps": {}, "matches": [],
                "them": {"games": 3, "kills": 30, "deaths": 15, "assists": 0, "damage": 0,
                         "score": 0}, "us": {"player_games": 0, "kills": 0, "deaths": 0}}}
    agg[R2] = {**agg[R1], "xuid": R2, "encounters": 5, "wins": 4, "losses": 1}
    agg[R3] = {**agg[R1], "xuid": R3, "encounters": 1}
    profiles = {R1: {"gamertag": "Sniper"}, R2: {"gamertag": "Sword Guy"}, R3: {"gamertag": "x"}}
    nem = [{"gamertag": "Sniper", "xuid": R1, "alias": "The tower", "notes": None,
            "declared_by": "Hidan MX", "declared_on": None},
           {"gamertag": "Ghost", "xuid": None, "alias": None, "notes": None,
            "declared_by": None, "declared_on": None}]
    b = mw.build_board(agg, profiles, nem, cfg)
    assert [c["gamertag"] for c in b["declared"]] == ["Sniper", "Ghost"]
    assert b["declared"][0]["bounty"] == 300 + 500 - 150
    assert b["declared"][0]["record"] == "1-2-0" and b["declared"][0]["alias"] == "The tower"
    assert b["declared"][1]["encounters"] == 0           # declared, never met (or not found)
    assert [c["gamertag"] for c in b["earned"]] == ["Sword Guy"]   # R1 declared, R3 below 2
    assert b["earned"][0]["label"] == "customer"


def test_needs_profile_new_and_stale():
    now = T0
    aggs = {R1: {"encounters": 9}, R2: {"encounters": 6}, R3: {"encounters": 2}}
    profiles = {R2: {"profile_at": now - dt.timedelta(days=1)}}
    assert mw.needs_profile(aggs, profiles, [], now) == [R1]
    profiles[R2]["profile_at"] = now - dt.timedelta(days=30)
    assert mw.needs_profile(aggs, profiles, [R3], now) == [R1, R2, R3]


def test_parse_most_wanted_sheet():
    rows = [["Apodo", "Gamertag", "Notas", "Declarado por", "Fecha"],
            ["The tower", "Sniper Guy", "Always on top", "Hidan MX", "29/11/2026"],
            ["", "sniper guy", "", "", ""],          # repeated
            ["", "", "", "", ""],
            ["", "Ghost"]]
    out = sheets.parse_most_wanted(rows)
    assert [r["gamertag"] for r in out] == ["Sniper Guy", "Ghost"]
    assert out[0]["alias"] == "The tower" and out[0]["declared_by"] == "Hidan MX"
    assert out[0]["declared_on"] == dt.date(2026, 11, 29) and out[1]["position"] == 1
    assert sheets.parse_most_wanted([["Sniper Guy", "Tower"]])[0]["alias"] == "Tower"
    assert sheets.parse_most_wanted([]) == []


# ---------- database ----------
def test_ingest_saves_rivals(database):
    halo = FakeHalo({A: [group_game(1, T0)], B: [group_game(1, T0)]})
    run(ingest.run(halo, MEMBERS, days=3650, refresh_wanted=False))
    with database.connection() as conn:
        assert conn.execute("SELECT count(*) FROM match_rivals").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM match_players").fetchone()[0] == 2
        assert conn.execute("SELECT bool_and(rivals_saved) FROM matches").fetchone()[0]


def test_rivals_backfill_refetches_old_group_games_once(database):
    g = group_game(1, T0)
    solo = match(2, T0 + dt.timedelta(hours=1), [(A, 0, "win", 3), (R3, 1, "loss", 1)])
    halo = FakeHalo({A: [solo, g], B: [g]})
    run(ingest.run(halo, MEMBERS, days=3650, refresh_wanted=False))
    with database.connection() as conn:       # as if stored before migration 005
        conn.execute("DELETE FROM match_rivals")
        conn.execute("UPDATE matches SET rivals_saved = false")

    halo.stats_calls.clear()
    res = run(ingest.run(halo, MEMBERS, days=3650, rivals=True, refresh_wanted=False))
    assert halo.stats_calls == [mid(1)]       # the group game only, never the solo one
    assert res["new_matches"] == 0 and res["new_rows"] == 0
    with database.connection() as conn:
        assert conn.execute("SELECT count(*) FROM match_rivals").fetchone()[0] == 2

    halo.stats_calls.clear()
    run(ingest.run(halo, MEMBERS, days=3650, rivals=True, refresh_wanted=False))
    assert halo.stats_calls == []             # nothing left: a second run asks Halo nothing


def test_rivals_backfill_limit_leaves_the_rest(database):
    games = [group_game(n, T0 + dt.timedelta(hours=n)) for n in range(1, 4)]
    halo = FakeHalo({A: list(reversed(games)), B: list(reversed(games))})
    res = run(ingest.run(halo, MEMBERS, days=3650, rivals=True, limit=2, refresh_wanted=False))
    assert res["fetched"] == 2 and res["pending"] == 1
    assert halo.stats_calls == [mid(3), mid(2)]          # newest first
    res = run(ingest.run(halo, MEMBERS, days=3650, rivals=True, refresh_wanted=False))
    assert res["fetched"] == 1


def _no_carry(monkeypatch):
    """These tests check the board flow, not the skill filter (fake kills are arbitrary)."""
    monkeypatch.setenv("WANTED_MIN_CARRY", "0")
    monkeypatch.setenv("WANTED_CARRY_MIN_MULT", "1")
    monkeypatch.setenv("WANTED_CARRY_MAX_MULT", "1")


def test_refresh_syncs_sheet_and_builds_board(database, monkeypatch):
    _no_carry(monkeypatch)
    now = dt.datetime.now(dt.timezone.utc)
    games = [group_game(n, now - dt.timedelta(days=n), "win" if n % 3 == 0 else "loss")
             for n in range(1, 13)]
    halo = FakeHalo({A: list(games), B: list(games)},
                    gamerpics={R1: "https://pic/r1.png", R2: "https://pic/r2.png"},
                    gamertags={"Ghost Rider": R3})
    run(ingest.run(halo, MEMBERS, days=30, refresh_wanted=False))
    monkeypatch.setattr(sheets, "get_most_wanted", lambda: sheets.parse_most_wanted(
        [["Gamertag", "Alias"], ["gt" + R1, "The tower"], ["Ghost Rider", ""], ["Nobody", ""]]))
    monkeypatch.setenv("WANTED_MIN_ENCOUNTERS", "10")

    run(mw.refresh(halo, MEMBERS, now=now))      # 1st: profiles; the sheet finds R1 next time
    run(mw.refresh(halo, MEMBERS, now=now))
    b = mw.board(now)
    names = [c["gamertag"] for c in b["declared"]]
    assert names == ["gt" + R1, "Ghost Rider", "Nobody"]
    tower = b["declared"][0]
    assert tower["xuid"] == R1 and tower["alias"] == "The tower"
    assert tower["encounters"] == 12 and tower["record"] == "4-8-0"
    assert tower["bounty"] == 1200 + 8 * 250 - 4 * 150
    assert tower["gamerpic"] == "https://pic/r1.png"
    assert b["declared"][1]["xuid"] == R3 and b["declared"][1]["encounters"] == 0
    assert b["declared"][2]["xuid"] is None
    assert [c["gamertag"] for c in b["earned"]] == ["gt" + R2]   # R1 is declared


def test_refresh_never_raises(database, monkeypatch, sent_alerts):
    def boom():
        raise RuntimeError("sheet down")
    monkeypatch.setattr(sheets, "get_most_wanted", boom)
    monkeypatch.setattr(mw, "compute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    run(mw.refresh(FakeHalo({}), MEMBERS))
    assert sent_alerts and sent_alerts[0][1] == "most-wanted"


# ---------- part 2: pages, wanted!, recap sightings ----------
import pytest


def test_bounty_history_and_downsampling():
    enc = [{"outcome": o} for o in ("loss", "loss", "win", "tie")]
    assert mw.bounty_history(enc) == [350, 700, 650, 750]
    many = [{"outcome": "loss"}] * 100
    h = mw.bounty_history(many, points=10)
    assert len(h) == 10 and h[-1] == 100 * 350


def _card(gt, x, bounty, enc=10, declared=False, rec=(5, 5, 0)):
    w, l, t = rec
    return {"gamertag": gt, "xuid": x, "bounty": bounty, "encounters": enc, "declared": declared,
            "record": f"{w}-{l}-{t}", "label_text": "Even rival", "wins": w, "losses": l,
            "ties": t}


def test_wanted_message_top_bounties():
    b = {"declared": [_card("Nemo", R1, 900, declared=True), _card("Ghost", None, 0, enc=0,
                                                                     declared=True)],
         "earned": [_card("Big", R2, 4050), _card("Small", R3, 100)]}
    msg = mw.wanted_message(b, top=2)
    lines = msg.splitlines()
    assert lines[1].startswith("1. Big — 4,050 cR") and lines[2].startswith("2. Nemo ⭐")
    assert "Ghost" not in msg and msg.endswith("/most-wanted")
    assert mw.wanted_message({"declared": [], "earned": []}).startswith("No outlaws")


def test_sighting_lines_declared_first_and_capped():
    b = {"declared": [_card("Nemo", R1, 900, declared=True)],
         "earned": [_card("Big", R2, 4050), _card("Small", R3, 100), _card("Mid", "9", 500)]}
    tonight = {x: {"encounters": 2, "wins": 1, "losses": 1, "ties": 0} for x in (R1, R2, R3, "9")}
    tonight["777"] = tonight[R1]                     # not tracked: never shown
    lines = mw.sighting_lines(tonight, b, limit=3)
    assert len(lines) == 1                           # one line, never a block
    assert lines[0].startswith("🎯 Most Wanted spotted: Nemo ⭐ (1-1), Big (1-1), Mid (1-1) +1 more: ")
    assert lines[0].endswith("/most-wanted") and "Small" not in lines[0]
    assert mw.sighting_lines({R2: tonight[R2]}, b) == ["🎯 Most Wanted spotted: Big (1-1)"]
    assert mw.sighting_lines({}, b) == []


def test_recap_shows_extra_lines_before_the_link():
    s = {"games": 1, "wins": 1, "losses": 0, "ties": 0, "matches": [
        {"outcome": "win", "mode": "Slayer", "map": "Live Fire", "ranked": False,
         "score": "50-40"}], "leaders": []}
    msg = nights.format_recap(dt.date(2026, 11, 27), s, extra=["🎯 Most Wanted spotted: X"])
    lines = msg.splitlines()
    assert lines[-3] == "🎯 Most Wanted spotted: X" and lines[-1].startswith("Full night:")


@pytest.fixture
def web(monkeypatch):
    import app as bot
    mw.clear_cache()
    yield bot.app.test_client()
    mw.clear_cache()


def test_pages_without_database_are_503(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/most-wanted").status_code == 503
    assert web.get("/api/blacklist").status_code == 503


def test_most_wanted_and_blacklist_pages(web, database, monkeypatch):
    _no_carry(monkeypatch)
    now = dt.datetime.now(dt.timezone.utc)
    games = [group_game(n, now - dt.timedelta(days=n), "win" if n % 3 == 0 else "loss")
             for n in range(1, 13)]
    halo = FakeHalo({A: list(games), B: list(games)},
                    gamerpics={R1: "https://pic/r1.png", R2: "https://pic/r2.png"})
    run(ingest.run(halo, MEMBERS, days=30, refresh_wanted=False))
    run(mw.refresh_profiles(halo, [R1, R2]))
    database.sync_nemeses([{"gamertag": "gt" + R1, "xuid": R1, "alias": "The tower",
                            "notes": "Always on top", "declared_by": "Hidan MX",
                            "declared_on": None, "position": 0}])
    monkeypatch.setattr(mw, "POSTERS", 0)            # R2 goes to the compact list

    r = web.get("/api/most-wanted")
    assert r.status_code == 200
    d = r.get_json()
    assert [c["gamertag"] for c in d["declared"]] == ["gt" + R1]
    assert d["posters"] == [] and [c["gamertag"] for c in d["others"]] == ["gt" + R2]
    assert "history" not in d["declared"][0]          # posters stay small
    html = web.get("/most-wanted").get_data(as_text=True)
    assert 'href="/most-wanted" aria-current="page"' in html and "MOST WANTED" in html

    b = web.get("/api/blacklist").get_json()
    n = b["nemeses"][0]
    assert n["alias"] == "The tower" and n["notes"] == "Always on top"
    assert n["record"] == "4-8-0" and len(n["history"]) == 12
    assert n["modes_list"][0]["games"] == 12 and n["faced_list"][0]["games"] == 12
    assert len(n["encounters_list"]) == 10 and n["encounters_list"][0]["night"]
    assert web.get("/blacklist").status_code == 200


def test_wanted_command(web, database, monkeypatch):
    import app as bot
    sent = []
    monkeypatch.setattr(bot, "send_message", sent.append)
    monkeypatch.setattr(mw, "board", lambda *a, **k: {
        "declared": [], "earned": [_card("Big", R2, 4050)]})
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    bot.handle_message({"text": "Wanted!", "name": "Hidan", "sender_id": "1"})
    assert sent and sent[0].startswith("🤠 MOST WANTED") and "Big — 4,050 cR" in sent[0]


def test_refresh_stores_snapshot_and_pages_read_it(web, database, monkeypatch):
    _no_carry(monkeypatch)
    now = dt.datetime.now(dt.timezone.utc)
    games = [group_game(n, now - dt.timedelta(days=n), "win" if n % 3 == 0 else "loss")
             for n in range(1, 13)]
    halo = FakeHalo({A: list(games), B: list(games)},
                    gamerpics={R1: "https://pic/r1.png", R2: "https://pic/r2.png"})
    run(ingest.run(halo, MEMBERS, days=30, refresh_wanted=False))
    monkeypatch.setattr(sheets, "get_most_wanted", lambda: sheets.parse_most_wanted(
        [["Gamertag", "Alias"], ["gt" + R1, "The tower"]]))
    run(mw.refresh(halo, MEMBERS, now=now))          # 1st: profiles; the sheet finds R1 next time
    run(mw.refresh(halo, MEMBERS, now=now))          # stores the snapshot with R1 declared
    snap = database.get_snapshot(mw.SNAPSHOT_KEY)
    assert [c["gamertag"] for c in snap["page"]["declared"]] == ["gt" + R1]
    assert [c["gamertag"] for c in snap["page"]["posters"]] == ["gt" + R2]
    assert snap["page"]["posters"][0]["gamerpic"] == "https://pic/r2.png"

    # the site never rebuilds the board while there is a snapshot
    monkeypatch.setattr(mw, "board", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    mw.clear_cache()
    d = web.get("/api/most-wanted").get_json()
    assert [c["gamertag"] for c in d["posters"]] == ["gt" + R2]
    assert web.get("/most-wanted").status_code == 200
    assert web.get("/api/blacklist").get_json()["nemeses"][0]["record"] == "4-8-0"
    msg = mw.wanted_message(mw.wanted_board())
    assert msg.startswith("🤠 MOST WANTED") and "gt" + R1 + " ⭐" in msg


def test_pages_build_live_without_snapshot_table(web, database, monkeypatch):
    monkeypatch.setattr(database, "get_snapshot",
                        lambda key: (_ for _ in ()).throw(RuntimeError("no table")))
    monkeypatch.setattr(mw, "board", lambda *a, **k: {"declared": [],
                                                      "earned": [_card("Big", R2, 4050)]})
    d = web.get("/api/most-wanted").get_json()
    assert d["posters"][0]["gamertag"] == "Big"


def test_carry_filters_average_players_and_scales_bounty():
    games_raw = [{"match_id": mid(9), "start_time": T0, "map": "Live Fire", "mode": "Slayer",
                  "teams": [{"team_id": 0, "outcome": "loss", "score": 40},
                            {"team_id": 1, "outcome": "win", "score": 50}],
                  "players": [{"xuid": A, "gamertag": "Alpha", "team_id": 0, "outcome": "loss",
                               "kills": 10, "deaths": 20},
                              {"xuid": B, "gamertag": "Bravo", "team_id": 0, "outcome": "loss",
                               "kills": 8, "deaths": 15}]}]
    rows = [{"match_id": mid(9), "xuid": R1, "team_id": 1, "kills": 24, "deaths": 6},   # carry
            {"match_id": mid(9), "xuid": R2, "team_id": 1, "kills": 6, "deaths": 10}]   # average
    aggs = mw.encounters(nights.group_games(games_raw, 2), rows, members=[A, B])
    assert mw._carry(aggs[R1]["them"]) == 1.6 and mw._carry(aggs[R2]["them"]) == 0.4
    cfg = {**mw.config(), "min_encounters": 1}
    b = mw.build_board(aggs, {R1: {"gamertag": "Sniper"}, R2: {"gamertag": "Filler"}}, [], cfg)
    assert [c["gamertag"] for c in b["earned"]] == ["Sniper"]
    c = b["earned"][0]
    assert c["base_bounty"] == 350 and c["bounty"] == 550     # 350 x 1.6 = 560 -> 550
    assert c["kills_pg"] == 24.0 and c["carrier"] is False
    assert mw.carry_mult(None) == 1.0 and mw.carry_mult(5) == 2.0 and mw.carry_mult(0.1) == 0.5
