"""Game nights (Phase 3.5): the night definition, the recap, ggs the next day, the 6 am rule
and the /calendar and /night pages."""

import asyncio
import datetime as dt

import pytest

import app as bot
import calendar_page
import db
import ingest
import morning_ggs
import nights
from fakes import FakeHalo, match

UTC = dt.timezone.utc
A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}


def cdmx(y, mo, d, h, mi=0):
    return dt.datetime(y, mo, d, h, mi, tzinfo=db.CDMX).astimezone(UTC)


def run(coro):
    return asyncio.run(coro)


def row(xuid, gt, team=0, kills=10, deaths=5, assists=3, damage=3000):
    return {"xuid": xuid, "gamertag": gt, "team_id": team, "outcome": None, "kills": kills,
            "deaths": deaths, "assists": assists, "damage_dealt": damage}


def game(players, outcome="win", start=None, n=1):
    return {"match_id": f"m{n}", "start_time": start or cdmx(2026, 11, 27, 21), "map": "Aquarius",
            "mode": "Slayer", "ranked": False, "players": players,
            "teams": [{"team_id": 0, "outcome": outcome, "score": 50},
                      {"team_id": 1, "outcome": "loss" if outcome == "win" else "win",
                       "score": 40}]}


# ---------- one definition of the night ----------
def test_night_edges_at_4pm_and_10am():
    assert nights.night_of(cdmx(2026, 11, 27, 15, 59)) == dt.date(2026, 11, 26)
    assert nights.night_of(cdmx(2026, 11, 27, 16, 0)) == dt.date(2026, 11, 27)
    assert nights.night_of(cdmx(2026, 11, 28, 9, 59)) == dt.date(2026, 11, 27)
    assert nights.in_window(cdmx(2026, 11, 28, 9, 59), dt.date(2026, 11, 27))
    assert not nights.in_window(cdmx(2026, 11, 28, 10, 0), dt.date(2026, 11, 27))
    assert not nights.in_window(cdmx(2026, 11, 27, 15, 59), dt.date(2026, 11, 27))


def test_night_across_the_month_change():
    nov30 = dt.date(2026, 11, 30)
    assert nights.night_of(cdmx(2026, 12, 1, 1, 30)) == nov30
    start, end = nights.window(nov30)
    assert start == dt.datetime(2026, 11, 30, 22, 0, tzinfo=UTC)
    assert end == dt.datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    assert nights.night_of(cdmx(2027, 1, 1, 2, 0)) == dt.date(2026, 12, 31)


def test_awards_use_the_same_night():
    import awards
    now = cdmx(2026, 11, 28, 2, 47)
    assert awards.night_of(now) == nights.night_of(now)
    assert awards.window(dt.date(2026, 11, 27)) == nights.window(dt.date(2026, 11, 27))


def test_only_a_ggs_before_6am_counts():
    assert nights.counts_as_ggs(cdmx(2026, 11, 27, 23, 0))
    assert nights.counts_as_ggs(cdmx(2026, 11, 28, 5, 59))
    assert not nights.counts_as_ggs(cdmx(2026, 11, 28, 6, 0))
    assert not nights.counts_as_ggs(cdmx(2026, 11, 28, 15, 0))


# ---------- the recap (pure) ----------
def test_summary_counts_group_games_only():
    night = [game([row(A, "Alpha", kills=20), row(B, "Bravo")], "win", n=1),
             game([row(A, "Alpha"), row(B, "Bravo"), row(C, "Charlie", team=1)], "loss", n=2),
             game([row(C, "Charlie")], "win", n=3)]               # solo: not a group game
    s = nights.summarize(night, 2)
    assert (s["games"], s["wins"], s["losses"], s["ties"]) == (2, 1, 1, 0)
    assert [p["gamertag"] for p in s["players"]] == ["Alpha", "Bravo"]   # Charlie: not with the squad
    kills = next(ld for ld in s["leaders"] if ld["key"] == "kills")
    assert kills["gamertag"] == "Alpha" and kills["text"] == "15.0/game"
    assert nights.summarize([game([row(A, "Alpha")])], 2) is None


def test_recap_title_has_the_date_and_ends_with_the_link(monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://trees.example/")
    s = nights.summarize([game([row(A, "Alpha"), row(B, "Bravo")], n=i) for i in range(20)], 2)
    text = nights.format_recap(dt.date(2026, 11, 27), s)
    assert text.startswith("🌴 GGs — Fri Nov 27 · 20 games · 20W-0L")
    assert text.endswith("Full night: https://trees.example/night/2026-11-27")
    assert "…and 5 earlier games" in text


def test_calendar_pure_helpers():
    today = dt.date(2026, 11, 29)
    assert calendar_page.parse_month("", today) == dt.date(2026, 11, 1)
    assert calendar_page.parse_month("2026-02", today) == dt.date(2026, 2, 1)
    with pytest.raises(ValueError):
        calendar_page.parse_month("2026-13", today)
    assert calendar_page.shift_month(dt.date(2026, 12, 1), 1) == dt.date(2027, 1, 1)
    assert [calendar_page.level(n) for n in (0, 1, 3, 6, 12)] == [0, 1, 2, 3, 4]
    m = calendar_page.build_month(dt.date(2026, 11, 1),
                                  [{"date": "2026-11-27", "games": 6, "wins": 4, "losses": 1,
                                    "ties": 1, "players": 5}], today,
                                  (dt.date(2026, 9, 1), dt.date(2026, 11, 27)))
    assert len(m["days"]) == 30 and m["next"] is None and m["prev"] == "2026-10"
    assert m["days"][26]["level"] == 3 and m["totals"]["nights"] == 1
    assert m["first_weekday"] == 6                         # Nov 1 2026 is a Sunday


# ---------- with the database ----------
def seed(database, games, first=1):
    """games: [(start, [(xuid, team, outcome, kills)])] -> stored through the real ingestion."""
    hist = {x: [] for x in MEMBERS}
    for i, (start, players) in enumerate(games, first):
        won = players[0][2]
        teams = ((0, won, 50), (1, {"win": "loss", "loss": "win"}.get(won, won), 43))
        m = match(i, start, players, teams=teams)
        for x, *_ in players:
            hist[x].insert(0, m)
    run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))


FRI = dt.date(2026, 11, 27)


def friday(database):
    seed(database, [
        (cdmx(2026, 11, 27, 21, 0), [(A, 0, "win", 12), (B, 0, "win", 8)]),
        (cdmx(2026, 11, 27, 23, 30), [(A, 0, "loss", 5), (B, 0, "loss", 4), (C, 0, "loss", 9)]),
        (cdmx(2026, 11, 28, 1, 40), [(A, 0, "win", 15), (C, 0, "win", 3)]),     # after midnight
        (cdmx(2026, 11, 28, 12, 0), [(A, 0, "win", 1), (B, 0, "win", 1)]),      # 10-16: no night
        (cdmx(2026, 11, 27, 22, 0), [(C, 0, "win", 2)]),                         # solo
    ])


def test_ingestion_fills_the_night_and_attendance(database):
    friday(database)
    night = database.get_night(FRI)
    assert (night["games"], night["wins"], night["losses"]) == (3, 2, 1)
    assert [a["gamertag"] for a in database.night_attendance(FRI)] == ["Alpha", "Bravo", "Charlie"]
    assert [a["games"] for a in database.night_attendance(FRI)] == [3, 2, 2]
    assert database.get_night(dt.date(2026, 11, 28)) is None
    assert database.nights_played(A, dt.date(2026, 11, 1)) == 1


def test_backfill_recomputes_from_the_database_only(database):
    friday(database)
    with database.connection() as conn:
        conn.execute("DELETE FROM game_nights")
    dates = nights.recompute_range(cdmx(2026, 11, 20, 0), cdmx(2026, 11, 29, 0))
    assert FRI in dates and database.get_night(FRI)["games"] == 3


def test_ggs_next_day_shows_the_last_night_played(database, monkeypatch):
    friday(database)
    monkeypatch.setenv("PUBLIC_URL", "https://treesinspace.net")
    # Saturday 3 pm: still "Friday night" by the clock
    when, s = nights.recap_night(cdmx(2026, 11, 28, 15, 0))
    assert when == FRI and s["games"] == 3
    # Saturday 7 pm, nobody playing yet: Friday again, with its date
    when, s = nights.recap_night(cdmx(2026, 11, 28, 19, 0))
    assert when == FRI
    text = nights.format_recap(when, s)
    assert "GGs — Fri Nov 27" in text and text.endswith("/night/2026-11-27")
    # Saturday night with a group game: tonight wins
    seed(database, [(cdmx(2026, 11, 28, 21, 0), [(A, 0, "win", 1), (B, 0, "win", 1)])], first=50)
    when, s = nights.recap_night(cdmx(2026, 11, 28, 22, 0))
    assert when == dt.date(2026, 11, 28) and s["games"] == 1


def test_ggs_recap_from_db_and_fallback(database, monkeypatch, sent_alerts):
    import ggs_summary
    friday(database)
    now = cdmx(2026, 11, 28, 1, 50)
    text = run(ggs_summary.recap(FakeHalo({}), MEMBERS, now))
    assert text.startswith("🌴 GGs — Fri Nov 27 · 3 games · 2W-1L")

    async def broken(*a, **kw):
        raise ConnectionError("neon down")

    async def from_halo(client, members, since):
        return [], {}

    monkeypatch.setattr(ingest, "run", broken)
    monkeypatch.setattr(ggs_summary, "build_summary", from_halo)
    assert "No Trees in Space games" in run(ggs_summary.recap(None, {}, now))
    assert sent_alerts and sent_alerts[-1][1] == "db-ggs"


def test_ggs_is_remembered_only_once_and_only_at_night(database):
    friday(database)
    assert bot.remember_ggs(cdmx(2026, 11, 27, 23, 0)) is True
    assert bot.remember_ggs(cdmx(2026, 11, 28, 0, 30)) is False          # keeps the first
    assert database.get_night(FRI)["ggs_requested_at"] == cdmx(2026, 11, 27, 23, 0)
    assert bot.remember_ggs(cdmx(2026, 11, 28, 7, 0)) is False           # after 6 am
    # a ggs before any game creates the row; the next recompute keeps it
    assert bot.remember_ggs(cdmx(2026, 11, 28, 17, 0)) is True
    nights.recompute(dt.date(2026, 11, 28))
    sat = database.get_night(dt.date(2026, 11, 28))
    assert sat["games"] == 0 and sat["ggs_requested_at"] is not None


# ---------- the 6 am rule ----------
@pytest.fixture
def morning(monkeypatch):
    monkeypatch.setenv("MORNING_GGS", "1")
    sent = []
    return sent


def test_morning_posts_once_when_nobody_said_ggs(database, morning):
    friday(database)
    six = cdmx(2026, 11, 28, 6, 0)
    assert morning_ggs.run(now=six, sender=morning.append) == "posted"
    assert morning[0].startswith("☀️ Nobody said ggs") and "GGs — Fri Nov 27" in morning[0]
    assert morning_ggs.run(now=six + dt.timedelta(minutes=5), sender=morning.append) == "already-posted"
    assert len(morning) == 1
    assert database.get_night(FRI)["auto_posted_at"] is not None


def test_morning_skips_when_ggs_was_said(database, morning):
    friday(database)
    bot.remember_ggs(cdmx(2026, 11, 28, 1, 0))
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 6, 0), sender=morning.append) == "ggs-said"
    assert morning == []


def test_morning_releases_the_night_if_groupme_fails(database, morning):
    friday(database)

    def broken(text):
        raise ConnectionError("groupme down")

    with pytest.raises(ConnectionError):
        morning_ggs.run(now=cdmx(2026, 11, 28, 6, 0), sender=broken)
    assert database.get_night(FRI)["auto_posted_at"] is None
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 6, 10), sender=morning.append) == "posted"


def test_morning_time_limits_and_switch(database, morning, monkeypatch):
    friday(database)
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 5, 0), sender=morning.append) == "too-early"
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 10, 0), sender=morning.append) == "too-late"
    assert morning_ggs.run(now=cdmx(2026, 11, 29, 6, 0), sender=morning.append) == "no-games"
    monkeypatch.setenv("MORNING_GGS", "0")
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 6, 0), sender=morning.append) == "off"
    assert morning == []


def test_morning_needs_a_minimum_of_games(database, morning, monkeypatch):
    friday(database)                                   # 3 group games
    monkeypatch.setenv("MORNING_MIN_GAMES", "4")
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 6, 0), sender=morning.append) == "too-few-games"
    assert morning == [] and database.get_night(FRI)["auto_posted_at"] is None
    monkeypatch.delenv("MORNING_MIN_GAMES")            # default 3
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 6, 5), sender=morning.append) == "posted"


def test_one_post_per_night_awards_inside_the_recap(database, morning, monkeypatch):
    import awards
    friday(database)
    monkeypatch.setenv("NIGHT_AWARDS", "1")
    # 02:47: the night run only saves the awards
    assert awards.run(FRI, now=cdmx(2026, 11, 28, 2, 47),
                      sender=lambda t: pytest.fail("posted at 02:47")) == "saved"
    # 06:00: the only post of the night carries them, between the leaders and the link
    assert morning_ggs.run(now=cdmx(2026, 11, 28, 6, 0), sender=morning.append) == "posted"
    assert len(morning) == 1
    lines = morning[0].splitlines()
    mvp = next(i for i, x in enumerate(lines) if x.startswith("👑 MVP: Alpha"))
    assert lines[-1].startswith("Full night:") and mvp < len(lines) - 2
    assert "Night awards" not in morning[0] and "MVP page" not in morning[0]
    # the ggs answer carries them too
    import ggs_summary
    assert "👑 MVP: Alpha" in ggs_summary.recap_message(cdmx(2026, 11, 28, 1, 50))


def test_recap_extras_blocks_are_separated(monkeypatch):
    import awards
    import most_wanted
    monkeypatch.setattr(awards, "recap_lines", lambda d: ["👑 MVP: X"])
    monkeypatch.setattr(most_wanted, "night_sightings", lambda d: ["🎯 Most Wanted spotted: Y"])
    assert nights.recap_extras(FRI) == ["👑 MVP: X", "", "🎯 Most Wanted spotted: Y"]
    monkeypatch.setattr(awards, "recap_lines", lambda d: [])
    assert nights.recap_extras(FRI) == ["🎯 Most Wanted spotted: Y"]


def test_morning_preview_without_date_shows_the_last_night_played(database, monkeypatch):
    friday(database)
    monkeypatch.delenv("MORNING_GGS", raising=False)
    shown = []
    monkeypatch.setattr(morning_ggs, "log", shown.append)
    # Sunday 4 pm: "tonight" (Sunday) has no games, the preview falls back to Friday
    assert morning_ggs.run(now=cdmx(2026, 11, 29, 16, 3), dry_run=True) == "dry-run"
    assert any("GGs — Fri Nov 27" in line for line in shown)
    assert database.get_night(FRI)["auto_posted_at"] is None     # a preview reserves nothing


# ---------- pages ----------
@pytest.fixture
def web():
    calendar_page.clear_cache()
    yield bot.app.test_client()
    calendar_page.clear_cache()


def test_pages_without_database_are_503(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/calendar").status_code == 503
    assert web.get("/api/night/2026-11-27").status_code == 503


def test_bad_dates_are_400(web, database):
    assert web.get("/api/calendar?month=2026-1").status_code == 400
    assert web.get("/api/night/yesterday").status_code == 400


def test_night_page_with_unreadable_date_is_404(web, database):
    # the HTML page answers 404 (with the friendly message); the API keeps its 400
    r = web.get("/night/yesterday")
    assert r.status_code == 404
    assert "That is not a date I understand" in r.get_data(as_text=True)
    r = web.get("/api/night/yesterday")
    assert r.status_code == 400
    assert r.get_json()["error"] == calendar_page.ERRORS[400]


def test_night_page_with_template_string_from_google_is_404(web, database):
    # Googlebot read "/night/${esc(N.date)}" out of the inline <script> of home.html
    r = web.get("/night/$%7Besc(N.date)%7D")
    assert r.status_code == 404
    assert "That is not a date I understand" in r.get_data(as_text=True)


def test_calendar_and_night_pages(web, database, monkeypatch):
    friday(database)
    database.save_gamerpics({A: "https://images.example/alpha.png"})
    r = web.get("/api/calendar?month=2026-11")
    assert r.status_code == 200
    day = r.get_json()["days"][26]
    assert day["date"] == "2026-11-27" and day["games"] == 3 and day["players"] == 3
    html = web.get("/calendar?month=2026-11").get_data(as_text=True)
    assert 'href="/calendar" aria-current="page"' in html and "Game <span>nights</span>" in html

    r = web.get("/api/night/2026-11-27")
    assert r.status_code == 200
    n = r.get_json()
    assert n["record"] == "2W - 1L" and n["title"] == "Fri Nov 27"
    assert [p["gamertag"] for p in n["attendance"]] == ["Alpha", "Bravo", "Charlie"]
    assert n["attendance"][0]["gamerpic"] == "https://images.example/alpha.png"
    assert len(n["matches"]) == 3 and n["leaders"]
    assert web.get("/night/2026-11-27").status_code == 200
    assert web.get("/api/night/2026-11-28").status_code == 404     # nobody played
    assert web.get("/night/2026-11-26").status_code == 404


def test_night_page_shows_that_nights_awards(web, database):
    friday(database)
    database.claim_awards(FRI, 3, {"mvp": {"gamertag": "Alpha", "score_pg": 1000, "kd": 2.0},
                                   "improved": None, "duo": None}, "🏆")
    assert web.get("/api/night/2026-11-27").get_json()["awards"]["mvp"]["gamertag"] == "Alpha"


def test_player_page_counts_nights_played(database):
    import player_page
    player_page.clear_cache()
    friday(database)
    data = player_page.load("Alpha", now=cdmx(2026, 11, 29, 12, 0))
    assert data["nights_played"] == 1
    player_page.clear_cache()


def test_night_lock_serializes_recomputes_of_the_same_night(database):
    """A history block and "Ingest matches" never rebuild the same night at the same time."""
    import threading
    import time
    night = dt.date(2025, 5, 14)
    entered = threading.Event()

    def other():
        with database.night_lock(night):
            entered.set()
    with database.night_lock(night):
        t = threading.Thread(target=other)
        t.start()
        time.sleep(0.3)
        assert not entered.is_set()                  # waits for the first one
        with database.night_lock(night + dt.timedelta(days=1)):
            pass                                     # another night is not blocked
    t.join(5)
    assert entered.is_set()


def test_concurrent_recompute_of_one_night_does_not_fail(database):
    """Smoke test: several writers on one night end with the right numbers."""
    import threading
    friday(database)
    errors = []

    def go():
        try:
            for _ in range(8):
                nights.recompute(FRI)
        except Exception as e:                       # pragma: no cover - the bug being guarded
            errors.append(e)
    threads = [threading.Thread(target=go) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    assert db.get_night(FRI)["games"] == 3
    assert len(db.night_attendance(FRI)) == 3


def test_recompute_range_in_chunks_matches_night_by_night(database):
    """The bulk recompute (one read + one save per chunk) gives the same rows as recompute()."""
    friday(database)
    seed(database, [
        (cdmx(2026, 11, 20, 22, 0), [(A, 0, "win", 9), (B, 0, "win", 4)]),
        (cdmx(2026, 11, 21, 2, 0), [(B, 0, "loss", 3), (C, 0, "loss", 6)]),
        (cdmx(2026, 11, 24, 21, 0), [(A, 0, "tie", 5), (C, 0, "tie", 5)]),
    ], first=10)
    since, until = cdmx(2026, 11, 18, 12), cdmx(2026, 11, 29, 12)

    def snapshot():
        with database.connection() as conn:
            q = lambda sql: conn.execute(sql).fetchall()
            return (q("SELECT night_date, games, wins, losses, ties, first_game_at, last_game_at, "
                      "summary FROM game_nights ORDER BY 1"),
                    q("SELECT * FROM night_attendance ORDER BY 1, 2"),
                    q("SELECT night_date, match_id, team_id, map, mode, outcome FROM night_games "
                      "ORDER BY 1, 2"))
    for d in sorted(set(db.night_dates_with_matches(nights.night_of(since),
                                                    nights.night_of(until)))):
        nights.recompute(d)
    one_by_one = snapshot()
    with database.connection() as conn:
        conn.execute("DELETE FROM night_attendance")
        conn.execute("DELETE FROM night_games")
        conn.execute("UPDATE game_nights SET games = 99, summary = NULL")
    dates = nights.recompute_range(since, until, chunk=2)      # several chunks
    assert dates == [dt.date(2026, 11, 20), dt.date(2026, 11, 24), FRI]
    assert snapshot() == one_by_one
    assert [r[1] for r in one_by_one[0]] == [2, 1, 3]          # 02:00 counts for the 20th


def test_a_full_night_recap_fits_in_one_groupme_message(monkeypatch):
    """The 11 Dec 2026 night (10 games, every block) was split in two; now it fits."""
    import awards
    import most_wanted
    from groupme_text import split_message
    monkeypatch.setenv("PUBLIC_URL", "https://treesinspace.net")
    games = [("loss", "Slayer", "Abundance", "48-50"), ("tie", "Capture the Flag", "Fragmentation", "2-2"),
             ("loss", "Capture the Flag", "Kusini Bay", "0-3"), ("win", "Capture the Flag", "Threshold", "3-1"),
             ("win", "Assault: Neutral Bomb", "Rendezvous", "3-1"), ("loss", "Capture the Flag", "Breaker", "2-3"),
             ("win", "Capture the Flag", "Refuge", "3-0"), ("win", "Assault: Multibomb", "Insolence", "3-0"),
             ("loss", "Capture the Flag", "Harvest", "1-2"), ("win", "Assault: Multibomb", "Insolence", "2-0")]
    ld = lambda key, emoji, label, gt, text: {"key": key, "emoji": emoji, "label": label,
                                              "gamertag": gt, "text": text}
    s = {"games": 10, "wins": 5, "losses": 4, "ties": 1,
         "matches": [{"outcome": o, "mode": m, "map": mp, "ranked": False, "score": sc}
                     for o, m, mp, sc in games],
         "leaders": [ld("kills", "🔥", "Most kills", "Hidan MX", "24.3/game"),
                     ld("kd", "🎯", "Best K/D", "Dem0nChi3f669", "1.84"),
                     ld("assists", "🤝", "Most assists", "Dem0nChi3f669", "6.8/game"),
                     ld("damage", "💥", "Most damage", "Vinndicationn", "7,116/game"),
                     ld("deaths", "💀", "Most deaths", "Hidan MX", "15.7/game")],
         "objective": [ld("flag_caps", "🚩", "Most flag caps", "lPHAT BURRITOl", "0.3/game"),
                       ld("flag_steals", "🏴", "Most flag steals", "Hidan MX", "1.2/game"),
                       ld("flag_returns", "↩️", "Most flag returns", "Hidan MX", "1.0/game")]}
    award = awards.recap_award_lines({
        "mvp": {"gamertag": "Hidan MX", "score_pg": 2725, "kd": 1.55},
        "improved": {"gamertag": "Dem0nChi3f669", "kda_pg": 11.4, "baseline_kda_pg": 6.1},
        "objective": {"gamertag": "lPHAT BURRITOl", "games": 6,
                      "highlights": ["6:00 flag time", "2 caps", "6 steals"]},
        "duo": {"gamertags": ["Dem0nChi3f669", "Verlock"], "wins": 4, "losses": 2, "win_pct": 67}})
    wanted = "🎯 Most Wanted: Cragslide ⭐ (1-0), DEMONIC ALI3N (1-0), xlMrDavid117 (1-1), +1 more"
    text = nights.format_recap(dt.date(2026, 12, 11), s, extra=award + ["", wanted])
    assert len(split_message(text)) == 1, len(text)
    assert text.startswith("🌴 GGs — Fri Dec 11 · 10 games · 5W-4L-1T")
    assert "❌ CTF · Kusini Bay 0-3" in text and "✅ Multibomb · Insolence 3-0" in text
    assert "🔥 Kills: Hidan MX 24.3" in text
    assert "🚩 Flag caps: lPHAT BURRITOl 0.3 · 🏴 Flag steals: Hidan MX 1.2" in text
    assert "👯 Duo: Dem0nChi3f669 + Verlock 4-2" in text
