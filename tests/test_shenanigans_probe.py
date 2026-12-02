"""shenanigans_probe.py: read-only queries for Hold the Flag, perfect games and the 69 Club."""

import asyncio
import datetime as dt

import ingest
import shenanigans_probe as probe
from fakes import FakeHalo, match, mid
from spnkr.models.refdata import GameVariantCategory as Cat

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}
T = dt.datetime(2026, 11, 27, 3, 0, tzinfo=dt.timezone.utc)


def test_mmss():
    assert probe.mmss(None) == "—"
    assert probe.mmss(65) == "1:05"
    assert probe.mmss(3725) == "1:02:05"


def test_probe_reads_the_stored_games(database):
    games = [  # (n, category, minutes, players, our result, our score, their score)
        (1, Cat.CTF, 12, [A, B], "win", 3, 1),
        (2, Cat.CTF, 41, [A, B], "win", 1, 0),          # longest CTF
        (3, Cat.STOCKPILE, 33, [A, B, C], "loss", 2, 5),
        (4, Cat.SLAYER, 10, [A, B], "win", 50, 69),     # 69, win
        (5, Cat.FIESTA, 10, [A, C], "loss", 69, 69),    # 69 as a loss/tie still counts
        (6, Cat.SLAYER, 10, [C], "win", 50, 69),        # solo: not a group game
        (7, Cat.SLAYER, 6, [A, B], "win", 30, 12),      # perfect game candidate
    ]
    hist = {x: [] for x in MEMBERS}
    for n, cat, mins, players, res, mine, theirs in games:
        other = {"win": "loss", "loss": "win"}[res]
        m = match(n, T + dt.timedelta(minutes=15 * n), [(x, 0, res, 10) for x in players],
                  teams=((0, res, mine), (1, other, theirs)), category=cat, minutes=mins)
        for x in players:
            hist[x].insert(0, m)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))

    with database.connection() as conn:   # two rivals on the other team of game 7, both left
        conn.execute("INSERT INTO rivals (xuid) VALUES (9001), (9002)")
        for x, played in ((9001, 60), (9002, 200)):
            conn.execute("INSERT INTO match_rivals (match_id, xuid, start_time, team_id, "
                         "time_played_s) SELECT match_id, %s, start_time, 1, %s FROM matches "
                         "WHERE match_id = %s", (x, played, mid(7)))
        conn.execute("UPDATE matches SET rivals_saved = true")
        params = {"min": 2}
        htf = probe.hold_the_flag(conn, params)
        pg = probe.perfect_games(conn, params)
        sn = probe.sixty_nine(conn, params)
        cov = probe.coverage(conn)

    assert htf["CTF"]["stats"]["games"] == 2
    assert [g["duration_s"] for g in htf["CTF"]["longest"]] == [41 * 60, 12 * 60]
    assert htf["STOCKPILE"]["stats"]["games"] == 1
    assert pg["summary"]["candidates"] == 1
    assert pg["recent"][0]["rivals"] == 2
    assert sorted((r["mode_category"], r["outcome"]) for r in sn["by_category"]) == \
        [("FIESTA", "loss"), ("SLAYER", "win")]
    assert len(sn["recent"]) == 2
    text = probe.markdown({"coverage": cov, "hold_the_flag": htf, "perfect_games": pg,
                           "sixty_nine": sn})
    assert "Hold the Flag" in text and "69 Club" in text
