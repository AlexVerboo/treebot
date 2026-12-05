"""/shenanigans: perfect games, Hold the Flag and the 69 Club (shenanigans.py, migration 011)."""

import asyncio
import datetime as dt

import app as bot
import db as dbmod
import ingest
import nights
import shenanigans
from fakes import FakeHalo, match, mid
from spnkr.models.refdata import GameVariantCategory as Cat

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
R1, R2, R3 = "2533274800009001", "2533274800009002", "2533274800009003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}
T = dt.datetime(2026, 11, 28, 3, 0, tzinfo=dt.timezone.utc)      # Nov 27, 9 pm CDMX


def _store(games):
    hist = {x: [] for x in MEMBERS}
    for g in games:
        n, cat, mins, players, res, mine, theirs = g[:7]
        extra = g[7] if len(g) > 7 else {}
        other = {"win": "loss", "loss": "win", "tie": "tie"}[res]
        rows = [(x, 0, res, 10) for x in players] + \
               [(r, 1, other, 5) for r in extra.get("rivals", ())]
        m = match(n, T + dt.timedelta(minutes=30 * n), rows,
                  teams=((0, res, mine), (1, other, theirs)), category=cat, minutes=mins,
                  left=extra.get("left", ()), mode_stats=extra.get("mode_stats"))
        for x in players:
            hist[x].insert(0, m)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))


GAMES = [  # (n, category, minutes, members, our result, our score, their score, extra)
    (1, Cat.SLAYER, 7, [A, B], "win", 30, 12, {"rivals": [R1, R2], "left": [R1, R2]}),   # perfect
    (2, Cat.SLAYER, 12, [A, B], "win", 50, 40, {"rivals": [R1, R2], "left": [R1]}),      # one stayed
    (3, Cat.CTF, 41, [A, B, C], "win", 1, 0, {"mode_stats": {                            # hold
        A: {"capture_the_flag_stats": {"time_as_flag_carrier": 600.0}},
        B: {"capture_the_flag_stats": {"time_as_flag_carrier": 1500.0}}}}),
    (4, Cat.CTF, 14, [A, B], "win", 3, 1),                                               # normal CTF
    (5, Cat.SLAYER, 10, [A, B], "loss", 50, 69),                                         # 69, loss
    (6, Cat.FIESTA, 10, [A, C], "win", 75, 69),                                          # 69, Fiesta
    (7, Cat.ODDBALL, 10, [A, B], "win", 100, 69),                                        # not Slayer
    (8, Cat.SLAYER, 10, [C], "win", 50, 69),                                             # solo
]


def test_rival_participation_and_variant_are_stored(database):
    _store(GAMES[:1])
    with database.connection() as conn:
        rows = conn.execute("SELECT xuid, present_at_completion, left_in_progress "
                            "FROM match_rivals ORDER BY xuid").fetchall()
        variant = conn.execute("SELECT variant_name FROM matches").fetchone()[0]
    assert [(str(x), p, l) for x, p, l in rows] == [(R1, False, True), (R2, False, True)]
    assert variant == "Team Slayer"


def test_page_tabs(database):
    _store(GAMES)
    data = shenanigans.build(shenanigans.games())
    assert data["counts"] == {"perfect": 1, "hold": 1, "sixty_nine": 2}
    perfect = data["tabs"]["perfect"]["games"][0]
    assert (perfect["match_id"], perfect["night"], perfect["last_left_s"]) == \
        (mid(1), "2026-11-27", 210)
    hold = data["tabs"]["hold"]
    assert hold["games"][0]["mode"] == "CTF"
    assert hold["games"][0]["held_by"] == {"gamertag": "Bravo", "seconds": 1500.0}
    assert hold["records"]["holder"]["gamertag"] == "Bravo"
    assert hold["records"]["longest_ctf"]["length_s"] == 41 * 60
    s69 = data["tabs"]["sixty_nine"]
    assert sorted(g["mode"] for g in s69["games"]) == ["Fiesta", "Slayer"]
    assert s69["records"]["wins"] == 1
    assert data["trees"] == ["Alpha", "Bravo", "Charlie"]


def test_threshold_from_env(database, monkeypatch):
    _store(GAMES[2:4])
    monkeypatch.setenv("HTF_MIN_MINUTES_CTF", "10")
    assert shenanigans.build(shenanigans.games())["counts"]["hold"] == 2


def test_recap_lines_and_extras(database, monkeypatch):
    _store(GAMES)
    lines = shenanigans.night_lines(dt.date(2026, 11, 27))
    assert lines[0].startswith("🏳️ 1 perfect game: the other team left")
    assert any(l.startswith("🚩 Hold the Flag: 41:00") for l in lines)
    assert sum(l.startswith("😏 69 Club") for l in lines) == 2
    assert lines[-1].endswith("/shenanigans")
    assert shenanigans.night_lines(dt.date(2026, 11, 20)) == []
    assert "🚩 Hold the Flag" in "\n".join(nights.recap_extras(dt.date(2026, 11, 27)))


def test_mode_label():
    assert shenanigans.mode_label({"mode_category": "CTF", "variant_name": "One Flag CTF"}) == "One Flag"
    assert shenanigans.mode_label({"mode_category": "CTF", "variant_name": None}) == "CTF"
    assert shenanigans.mode_label({"mode_category": "STOCKPILE", "mode": "Stockpile"}) == "Stockpile"


def test_backfill_fills_old_rows(database):
    _store(GAMES[:1])
    with database.connection() as conn:     # as if stored before migration 011
        conn.execute("UPDATE match_rivals SET present_at_completion = NULL, left_in_progress = NULL")
        conn.execute("UPDATE matches SET variant_name = NULL")
    assert shenanigans.build(shenanigans.games())["counts"]["perfect"] == 0
    assert dbmod.shenanigans_backfill_targets(2, 1500, 1500, 10) == [mid(1)]
    hist = {A: [], B: []}
    m = match(1, T + dt.timedelta(minutes=30), [(A, 0, "win", 10), (B, 0, "win", 10),
                                                (R1, 1, "loss", 5), (R2, 1, "loss", 5)],
              teams=((0, "win", 30), (1, "loss", 12)), minutes=7, left=[R1, R2])
    hist[A].append(m)
    out = asyncio.run(shenanigans.backfill(FakeHalo(hist), MEMBERS, limit=10))
    assert out == {"updated": 1, "errors": 0, "more": False}
    assert shenanigans.build(shenanigans.games())["counts"]["perfect"] == 1
    assert dbmod.shenanigans_backfill_targets(2, 1500, 1500, 10) == []


def test_routes(database, monkeypatch):
    _store(GAMES)
    shenanigans.clear_cache()
    client = bot.app.test_client()
    page = client.get("/shenanigans")
    assert page.status_code == 200 and b"Shenanigans" in page.data
    api = client.get("/api/shenanigans").get_json()
    assert api["counts"]["sixty_nine"] == 2


def test_routes_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    shenanigans.clear_cache()
    client = bot.app.test_client()
    assert client.get("/shenanigans").status_code == 503
    assert client.get("/api/shenanigans").status_code == 503
    assert shenanigans.night_lines(dt.date(2026, 11, 27)) == []


def test_marks_for_night_calendar_and_player(database):
    _store(GAMES)
    shenanigans.clear_cache()
    marks = shenanigans.night_marks(dt.date(2026, 11, 27))
    assert marks == {mid(1): ["perfect"], mid(3): ["hold"], mid(5): ["sixty_nine"],
                     mid(6): ["sixty_nine"]}
    assert shenanigans.night_marks(dt.date(2026, 11, 20)) == {}
    days = shenanigans.calendar_days(dt.date(2026, 11, 1), dt.date(2026, 11, 30))
    assert days == {"2026-11-27": ["perfect", "hold", "sixty_nine"]}
    assert shenanigans.calendar_days(dt.date(2026, 12, 1), dt.date(2026, 12, 31)) == {}
    assert shenanigans.player_counts("charlie") == {"perfect": 0, "hold": 1, "sixty_nine": 1}
    assert shenanigans.player_counts("Al pha") == {"perfect": 1, "hold": 1, "sixty_nine": 2}


def test_marks_reach_the_pages(database, monkeypatch):
    import calendar_page
    import player_page
    _store(GAMES)
    shenanigans.clear_cache()
    calendar_page.clear_cache()
    player_page.clear_cache()
    night, status = calendar_page.night_data("2026-11-27")
    assert status == 200 and night["shenanigans"][mid(3)] == ["hold"]
    month, status = calendar_page.month_data("2026-11", today=dt.date(2026, 12, 5))
    day = next(d for d in month["days"] if d["date"] == "2026-11-27")
    assert status == 200 and day["shenanigans"] == ["perfect", "hold", "sixty_nine"]
    assert player_page.load("Bravo")["shenanigans"] == {"perfect": 1, "hold": 1, "sixty_nine": 1}
    client = bot.app.test_client()
    assert client.get("/night/2026-11-27").status_code == 200
    assert client.get("/player/Bravo").status_code == 200


def test_marks_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    shenanigans.clear_cache()
    assert shenanigans.night_marks(dt.date(2026, 11, 27)) == {}
    assert shenanigans.calendar_days(dt.date(2026, 11, 1), dt.date(2026, 11, 30)) == {}
    assert shenanigans.player_counts("Alpha") is None
