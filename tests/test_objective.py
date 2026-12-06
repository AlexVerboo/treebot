"""Objective shout-outs: the 🎯 Objective block of the recap and the 🛡️ Objective MVP
(objective.py, nights.py, awards.py)."""

import asyncio
import datetime as dt

import awards
import calendar_page
import db as dbmod
import ingest
import nights
import objective
from fakes import FakeHalo, match
from spnkr.models.refdata import GameVariantCategory as Cat

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}
NAMES = MEMBERS
NIGHT = dt.date(2026, 11, 27)
T = dt.datetime(2026, 11, 28, 3, 0, tzinfo=dt.timezone.utc)      # Nov 27, 9 pm CDMX


def p(x, stats=None, kills=10):
    return {"xuid": x, "gamertag": NAMES[x], "team_id": 0, "outcome": "win", "kills": kills,
            "deaths": 5, "assists": 3, "damage_dealt": 3000, "personal_score": 1000,
            "mode_stats": stats}


def g(*players):
    return ({"match_id": "m"}, list(players), "win", 3, 1)


def ctf(caps=0, steals=0, returns=0, carry=0.0):
    return {"capture_the_flag": {"flag_captures": caps, "flag_steals": steals,
                                 "flag_returns": returns, "time_as_flag_carrier": carry}}


def zones(caps=0, secs=0.0):
    return {"zones": {"stronghold_captures": caps, "stronghold_occupation_time": secs}}


# ---------- leaders (pure) ----------
def test_leaders_per_game_of_that_mode():
    games = [g(p(A, ctf(caps=2, steals=1)), p(B, ctf(caps=0, steals=4, returns=2))),
             g(p(A, ctf(caps=1)), p(B, ctf(steals=2))),
             g(p(A), p(B)),                                  # Slayer: no block
             g(p(A, zones(caps=1, secs=120.0)), p(C, zones(caps=3, secs=95.0)))]
    by = {ld["key"]: ld for ld in objective.leaders(games)}
    assert by["flag_caps"]["gamertag"] == "Alpha" and by["flag_caps"]["text"] == "1.5/game"
    assert by["flag_steals"]["gamertag"] == "Bravo" and by["flag_steals"]["value"] == 3.0
    assert by["flag_returns"]["gamertag"] == "Bravo"
    assert by["zone_caps"]["gamertag"] == "Charlie"
    assert by["zone_time"]["gamertag"] == "Alpha" and by["zone_time"]["text"] == "2:00/game"
    assert "ball_time" not in by and "seeds" not in by          # modes not played that night


def test_leaders_need_half_of_that_modes_games_and_a_value_above_zero():
    games = [g(p(A, ctf(caps=1)), p(B, ctf(caps=0))),
             g(p(A, ctf(caps=1)), p(B, ctf(caps=0))),
             g(p(A, ctf(caps=1)), p(C, ctf(caps=9))),           # C: 1 of 3 CTFs, not enough
             g(p(A, ctf()), p(B, ctf()))]
    by = {ld["key"]: ld for ld in objective.leaders(games)}
    assert by["flag_caps"]["gamertag"] == "Alpha"
    assert "flag_steals" not in by                               # nobody stole: no line


def test_leaders_without_mode_stats_are_empty():
    assert objective.leaders([g(p(A), p(B))]) == []
    assert objective.leaders([]) == []


# ---------- Objective MVP (pure) ----------
def test_objective_mvp_goes_to_the_flag_runner_not_the_slayer():
    games = [g(p(A, ctf(caps=0), kills=30), p(B, ctf(caps=2, returns=1, carry=90.0), kills=4)),
             g(p(A, ctf(caps=0), kills=25), p(B, ctf(caps=1, steals=2), kills=3))]
    m = objective.mvp(games)
    assert m["gamertag"] == "Bravo" and m["games"] == 2
    assert m["highlights"][0] == "3 caps"
    assert m["points_pg"] == round((3 * 3 + 1 + 2 + 90 / 30) / 2, 1)


def test_objective_mvp_skips_the_mvp_when_someone_else_qualifies():
    games = [g(p(A, ctf(caps=3)), p(B, ctf(caps=1))), g(p(A, ctf(caps=3)), p(B, ctf(caps=1)))]
    assert objective.mvp(games)["gamertag"] == "Alpha"
    assert objective.mvp(games, exclude=A)["gamertag"] == "Bravo"
    only_a = [g(p(A, ctf(caps=3)), p(B, ctf())), g(p(A, ctf(caps=3)), p(B, ctf()))]
    assert objective.mvp(only_a, exclude=A)["gamertag"] == "Alpha"    # nobody else: still A


def test_objective_mvp_needs_enough_objective_games():
    assert objective.mvp([g(p(A, ctf(caps=5)), p(B))]) is None       # 1 game < min 2
    assert objective.mvp([g(p(A, ctf(caps=5)), p(B))], min_games=1)["gamertag"] == "Alpha"
    assert objective.mvp([g(p(A), p(B)), g(p(A), p(B))]) is None      # Slayer only


def test_clock():
    assert objective.clock(0) == "0:00"
    assert objective.clock(95.4) == "1:35"
    assert objective.clock(3725) == "62:05"


# ---------- recap text ----------
def test_recap_has_the_objective_block_after_the_leaders():
    s = {"games": 2, "wins": 2, "losses": 0, "ties": 0,
         "matches": [{"outcome": "win", "mode": "CTF", "map": "Aquarius", "ranked": False,
                      "score": "3-1"}],
         "leaders": [{"key": "deaths", "emoji": "💀", "label": "Most deaths",
                      "gamertag": "Alpha", "text": "9.0/game"}],
         "objective": [{"key": "flag_caps", "emoji": "🚩", "label": "Most flag caps",
                        "gamertag": "Bravo", "text": "1.5/game"}]}
    text = nights.format_recap(NIGHT, s)
    assert "💀 Most deaths: Alpha (9.0/game) — thanks for your sacrifice\n\n🎯 Objective\n" \
           "🚩 Most flag caps: Bravo (1.5/game)" in text
    old = dict(s)
    old.pop("objective")                                     # nights saved before this change
    assert "🎯" not in nights.format_recap(NIGHT, old)


def test_awards_message_has_the_objective_mvp():
    payload = {"games": 4, "wins": 3, "losses": 1, "ties": 0, "mvp": None, "improved": None,
               "objective": {"gamertag": "Bravo", "games": 3, "points_pg": 4.2,
                             "highlights": ["5 caps", "2:30 flag time"]}, "duo": None}
    lines = awards.award_lines(payload)
    assert lines == ["🛡️ Objective MVP: Bravo (5 caps, 2:30 flag time in 3 objective games)"]
    payload["objective"] = None                              # old payloads without the key
    payload.pop("objective")
    assert awards.award_lines(payload) == []


# ---------- end to end with the database ----------
def _store():
    hist = {x: [] for x in MEMBERS}
    stats = [{A: {"capture_the_flag_stats": {"flag_captures": 0, "flag_steals": 1}},
              B: {"capture_the_flag_stats": {"flag_captures": 2, "flag_returns": 1,
                                             "time_as_flag_carrier": dt.timedelta(seconds=75)}}},
             {A: {"capture_the_flag_stats": {"flag_captures": 1, "flag_steals": 2}},
              B: {"capture_the_flag_stats": {"flag_captures": 2}}},
             None]
    for n, ms in enumerate(stats, start=1):
        m = match(n, T + dt.timedelta(minutes=20 * n), [(A, 0, "win", 30), (B, 0, "win", 4)],
                  category=Cat.CTF if ms else Cat.SLAYER, mode_stats=ms)
        for x in (A, B):
            hist[x].insert(0, m)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))


def test_night_summary_page_and_awards_from_the_database(database, monkeypatch):
    _store()
    s = nights.recompute(NIGHT)
    by = {ld["key"]: ld for ld in s["objective"]}
    assert (by["flag_caps"]["gamertag"], by["flag_caps"]["value"]) == ("Bravo", 2.0)
    assert (by["flag_steals"]["gamertag"], by["flag_steals"]["value"]) == ("Alpha", 1.5)
    assert dbmod.get_night(NIGHT)["summary"]["objective"] == s["objective"]
    assert "🎯 Objective" in nights.format_recap(NIGHT, s)

    monkeypatch.setenv("AWARDS_MIN_GAMES", "2")
    payload, message = awards.build(NIGHT)
    assert payload["mvp"]["gamertag"] == "Alpha"                 # 30 kills a game
    assert payload["objective"]["gamertag"] == "Bravo"           # 4 caps
    assert "🛡️ Objective MVP: Bravo (4 caps" in message


def test_matches_since_only_brings_mode_stats_when_asked(database):
    _store()
    start, end = nights.window(NIGHT)
    plain = dbmod.matches_since(start, list(MEMBERS), until=end)
    full = dbmod.matches_since(start, list(MEMBERS), until=end, with_mode_stats=True)
    assert "mode_stats" not in plain[0]["players"][0]
    assert full[0]["players"][0]["mode_stats"]["capture_the_flag"]


def test_night_page_data_carries_the_objective(database):
    _store()
    nights.recompute(NIGHT)
    row = dbmod.get_night(NIGHT)
    data = calendar_page.build_night(row, [], {"payload": {"objective": None}})
    assert data["objective"][0]["key"] == "flag_caps"
    old = dict(row, summary={k: v for k, v in row["summary"].items() if k != "objective"})
    assert calendar_page.build_night(old, [], None)["objective"] == []
