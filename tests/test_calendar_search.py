"""Search, calendar filters, the year view, streaks / Iron Tree and the monthly recap."""

import asyncio
import datetime as dt

import pytest

import app as bot
import attendance
import calendar_page
import db
import ingest
import monthly_recap
import nights
import search
from fakes import match

UTC = dt.timezone.utc
A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
R1, R2 = "2533274811111111", "2533274822222222"
MEMBERS = {A: "Alpha Wolf", B: "Bravo", C: "Snake Magic"}
D = dt.date


def cdmx(y, mo, d, h, mi=0):
    return dt.datetime(y, mo, d, h, mi, tzinfo=db.CDMX).astimezone(UTC)


# (n, start, squad, outcome, rivals on the other team, rivals on our team, map, mode)
GAMES = [
    (1, cdmx(2025, 12, 30, 21), (A, B), "win", (R1,), (), "Aquarius", "Slayer"),
    (2, cdmx(2026, 1, 2, 21), (A, B, C), "win", (R1,), (), "Live Fire", "Capture the Flag"),
    (3, cdmx(2026, 1, 2, 22), (A, C), "loss", (R2,), (R1,), "Aquarius", "Slayer"),
    (4, cdmx(2026, 1, 5, 21), (B, C), "loss", (), (), "Streets", "Oddball"),
    (5, cdmx(2026, 1, 5, 22), (B, C), "loss", (R1,), (), "Streets", "Oddball"),
    (6, cdmx(2026, 1, 7, 21), (A, B), "tie", (R1,), (), "Aquarius", "Slayer"),
    (7, cdmx(2026, 1, 8, 0, 30), (A, B), "win", (R1,), (), "Aquarius", "Slayer"),  # after midnight
    (8, cdmx(2026, 1, 4, 21), (A,), "win", (R1,), (), "Aquarius", "Slayer"),       # solo: no night
]
OTHER = {"win": "loss", "loss": "win", "tie": "tie"}


def seed(database):
    hist = {x: [] for x in MEMBERS}
    for n, start, squad, outcome, opp, mates, _map, _mode in GAMES:
        players = ([(x, 0, outcome, 10) for x in squad] + [(r, 0, outcome, 5) for r in mates]
                   + [(r, 1, OTHER[outcome], 7) for r in opp])
        m = match(n, start, players, teams=((0, outcome, 50), (1, OTHER[outcome], 40)))
        for x in squad:
            hist[x].insert(0, m)
    asyncio.run(ingest.run(_Halo(hist), MEMBERS, days=3650, refresh_wanted=False))
    with database.connection() as conn:
        for n, _s, _q, _o, _r, _m, map_name, mode in GAMES:
            conn.execute("UPDATE matches SET map_name = %s, mode = %s WHERE match_id = %s",
                         (map_name, mode, db._uuid(_mid(n))))
    nights.recompute_range(cdmx(2025, 12, 1, 0), cdmx(2026, 2, 1, 0))
    database.save_rival_profiles({R1: ("Dark Lord", None), R2: ("Ghost Rider", None)})


def _mid(n):
    from fakes import mid
    return mid(n)


def _Halo(hist):
    from fakes import FakeHalo
    return FakeHalo(hist)


JAN = D(2026, 1, 1)
TODAY = D(2026, 2, 10)


@pytest.fixture
def web():
    calendar_page.clear_cache()
    search.clear_cache()
    yield bot.app.test_client()
    calendar_page.clear_cache()
    search.clear_cache()


# ---------- streaks and Iron Tree (pure) ----------
def test_streak_survives_nights_nobody_played():
    group = [D(2026, 1, 2), D(2026, 1, 5), D(2026, 1, 9)]       # Jan 3, 4, 6-8: nobody played
    s = attendance.streaks(group, set(group))
    assert s["current"] == 3 and s["longest"] == 3
    assert (s["longest_from"], s["longest_to"]) == (D(2026, 1, 2), D(2026, 1, 9))


def test_streak_breaks_on_a_group_night_missed_and_keeps_the_longest():
    group = [D(2026, 1, d) for d in (1, 2, 3, 5, 6, 8)]
    s = attendance.streaks(group, {D(2026, 1, d) for d in (1, 2, 3, 6, 8)})
    assert s["current"] == 2 and s["current_from"] == D(2026, 1, 6)
    assert s["longest"] == 3 and s["longest_to"] == D(2026, 1, 3)
    s = attendance.streaks(group, {D(2026, 1, d) for d in (1, 2, 5, 6)})
    assert s["current"] == 0 and s["current_from"] is None
    assert s["longest_from"] == D(2026, 1, 5)            # equal runs: the most recent one


def test_streak_across_month_and_year():
    group = [D(2025, 12, 30), D(2025, 12, 31), D(2026, 1, 2), D(2026, 2, 1)]
    s = attendance.streaks(group, set(group))
    assert s["longest"] == 4 and s["longest_from"] == D(2025, 12, 30)
    assert s["longest_to"] == D(2026, 2, 1)
    assert attendance.streaks([], set())["current"] == 0


def test_iron_tree_most_nights_then_most_games_then_shared():
    hist = lambda rows: [{"night_date": D(2026, 1, d), "xuid": x, "gamertag": g, "active": True,
                          "games": n} for d, x, g, n in rows]
    t = attendance.month_table(hist([(1, "1", "Ann", 2), (2, "1", "Ann", 2), (1, "2", "Ben", 5),
                                     (2, "2", "Ben", 1), (3, "3", "Cy", 9)]))
    assert [e["gamertag"] for e in t] == ["Ben", "Ann", "Cy"]       # 2 nights: Ben 6 > Ann 4
    assert attendance.iron_tree(t) == {"gamertags": ["Ben"], "nights": 2, "games": 6}
    t = attendance.month_table(hist([(1, "1", "Ann", 3), (1, "2", "Ben", 3)]))
    assert attendance.iron_tree(t)["gamertags"] == ["Ann", "Ben"]
    assert attendance.iron_tree([]) is None
    assert attendance.names(["A", "B", "C"]) == "A, B & C"
    assert attendance.names(["A", "B", "C", "D", "E"]) == "A, B, C & 2 more"


def test_month_series_last_twelve_months():
    s = attendance.month_series({D(2025, 3, 1): 4, D(2026, 1, 2): 2, D(2026, 1, 9): 3},
                                D(2026, 2, 10))
    assert len(s) == 12 and s[0]["month"] == "2025-03" and s[-1]["month"] == "2026-02"
    assert s[-2] == {"month": "2026-01", "label": "Jan", "nights": 2, "games": 5}
    assert s[0]["nights"] == 1


# ---------- dates and filters (pure) ----------
def test_search_dates():
    today = D(2026, 11, 30)
    p = search.parse_dates
    assert p("2026-11-27", today) == [("night", D(2026, 11, 27))]
    assert p("nov 27", today) == [("night", D(2026, 11, 27))]
    assert p("27th November", today) == [("night", D(2026, 11, 27))]
    assert p("Dec 24", today) == [("night", D(2025, 12, 24))]           # most recent past one
    assert p("november 2026", today) == [("month", D(2026, 11, 1))]
    assert p("novmber 2026", today) == [("month", D(2026, 11, 1))]     # typo
    assert p("2026-11", today) == [("month", D(2026, 11, 1))]
    assert p("december", today) == [("month", D(2025, 12, 1))]
    assert p("2026", today) == [("year", 2026)]
    assert p("11/27", today) == [("night", D(2026, 11, 27))]
    assert p("feb 30", today) == [] and p("alpha", today) == [] and p("mars", today) == []
    assert p("2026-13-01", today) == []


def test_parse_filters():
    f = calendar_page.parse_filters({"player": ["Alpha Wolf", "bravo,  Alpha Wolf"],
                                     "result": "WON", "min_games": "3"})
    assert f["player"] == ["Alpha Wolf", "bravo"] and f["result"] == "won"
    assert f["min_games"] == 3 and calendar_page.is_active(f)
    assert calendar_page.query_string(f) == "player=Alpha+Wolf&player=bravo&result=won&min_games=3"
    assert not calendar_page.is_active(calendar_page.parse_filters({}))
    for bad in ({"player": "a,b,c"}, {"result": "maybe"}, {"min_games": "0"},
                {"min_games": "x"}):
        with pytest.raises(ValueError):
            calendar_page.parse_filters(bad)
    passes = calendar_page.night_passes
    assert passes({"games": 3, "wins": 2, "losses": 1}, {"result": "won", "min_games": 3})
    assert not passes({"games": 2, "wins": 1, "losses": 1}, {"result": "won"})
    assert not passes({"games": 2, "wins": 1, "losses": 1}, {"result": "lost"})
    assert not passes({"games": 2, "wins": 2, "losses": 0}, {"min_games": 3})


# ---------- the database ----------
def test_migration_fills_night_games_from_stored_recaps(database):
    seed(database)
    with database.connection() as conn:
        before = conn.execute("SELECT night_date, match_id, team_id, map, mode, outcome "
                              "FROM night_games ORDER BY 1, 2").fetchall()
        conn.execute("DELETE FROM night_games")
        import migrate
        import os
        sql = open(os.path.join(migrate.MIGRATIONS_DIR, "006_search_streaks_recaps.sql")).read()
        conn.execute(sql[sql.index("INSERT INTO night_games"):sql.index("ON CONFLICT")])
        after = conn.execute("SELECT night_date, match_id, team_id, map, mode, outcome "
                             "FROM night_games ORDER BY 1, 2").fetchall()
    assert len(before) == 7 and after == before


def test_search_typos_case_spaces_and_nicknames(database, web):
    seed(database)

    def find(q):
        r = web.get("/api/search", query_string={"q": q})
        assert r.status_code == 200
        return {g["key"]: g["results"] for g in r.get_json()["groups"]}

    assert find("alpa wolf")["members"][0]["url"] == "/player/Alpha%20Wolf"      # typo
    assert find("ALPHAWOLF")["members"][0]["label"] == "Alpha Wolf"              # case, spaces
    assert find("snakemagik")["members"][0]["label"] == "Snake Magic"
    rival = find("dark lrd")["rivals"][0]                                        # 5 encounters
    assert rival["label"] == "Dark Lord" and rival["url"] == "/calendar?rival=Dark+Lord"
    assert "5 encounters" in rival["sub"]
    assert "rivals" not in find("ghost rider")                                   # 1 encounter
    database.sync_nemeses([{"gamertag": "Ghost Rider", "xuid": R2, "alias": "The Tower",
                            "notes": None, "declared_by": None, "declared_on": None,
                            "position": 0}])
    search.clear_cache()
    hit = find("the towr")["rivals"][0]                                          # nickname typo
    assert hit["label"] == "Ghost Rider “The Tower”"
    assert hit["url"] == "/blacklist#nemesis-ghostrider"
    assert find("aquarius")["maps"][0] == {"kind": "map", "label": "Aquarius",
                                           "sub": "Map · 4 group games",
                                           "url": "/calendar?map=Aquarius"}
    assert find("stret")["maps"][0]["label"] == "Streets"
    assert find("oddbal")["modes"][0]["url"] == "/calendar?mode=Oddball"
    assert find("zzqx") == {}


def test_search_dates_short_and_empty(database, web):
    seed(database)
    r = search.run("2026-01-02", today=TODAY)[0]
    assert r["groups"][0]["key"] == "dates"
    assert r["groups"][0]["results"][0]["url"] == "/night/2026-01-02"
    res = search.run("jan 3", today=TODAY)[0]["groups"][0]["results"][0]
    assert res["url"] == "/calendar?month=2026-01" and "No group games" in res["sub"]
    assert search.run("january 2026", today=TODAY)[0]["groups"][0]["results"][0]["url"] == \
        "/calendar?month=2026-01"
    assert search.run("2026", today=TODAY)[0]["groups"][0]["results"][0]["url"] == \
        "/calendar?year=2026"
    for q in ("", "a", " a "):
        r = web.get("/api/search", query_string={"q": q})
        assert r.status_code == 200 and r.get_json()["groups"] == []


def test_search_without_database(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/api/search?q=a").status_code == 200
    assert web.get("/api/search?q=alpha").status_code == 503


def _cal(web, **args):
    r = web.get("/api/calendar", query_string=args)
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    days = d["days"] if d["view"] == "month" else [x for m in d["months"] for x in m["days"]]
    return d, [x["date"][5:] for x in days if x.get("match")]


def test_calendar_filters_and_totals(database, web):
    seed(database)
    rec = lambda t: (t["nights"], t["games"], t["wins"], t["losses"], t["ties"])
    d, hits = _cal(web, month="2026-01", player="alpha wolf")
    assert hits == ["01-02", "01-07"] and rec(d["totals"]) == (2, 4, 2, 1, 1)
    assert d["filters"]["player"] == ["Alpha Wolf"]                     # canonical name
    assert d["days"][4]["games"] == 2 and d["days"][4]["match"] is False  # dimmed, numbers kept
    d, hits = _cal(web, month="2026-01", player=["Alpha Wolf", "Snake Magic"])
    assert hits == ["01-02"] and rec(d["totals"]) == (1, 2, 1, 1, 0)    # together only
    d, hits = _cal(web, month="2026-01", rival="dark lord")             # encounters only
    assert hits == ["01-02", "01-05", "01-07"] and rec(d["totals"]) == (3, 4, 2, 1, 1)
    d, hits = _cal(web, month="2026-01", map="AQUARIUS")
    assert hits == ["01-02", "01-07"] and d["totals"]["games"] == 3
    d, hits = _cal(web, month="2026-01", mode="Oddball", result="lost")
    assert hits == ["01-05"] and rec(d["totals"]) == (1, 2, 0, 2, 0)
    d, hits = _cal(web, month="2026-01", result="won")                  # the night's own games
    assert hits == ["01-07"]
    d, hits = _cal(web, month="2026-01", rival="Dark Lord", min_games="2")
    assert hits == ["01-07"]
    d, hits = _cal(web, month="2026-01", player="Bravo", rival="Dark Lord", result="won")
    assert hits == ["01-02", "01-07"] and rec(d["totals"]) == (2, 3, 2, 0, 1)
    assert d["filters"]["query"] == "player=Bravo&rival=Dark+Lord&result=won"
    assert web.get("/api/calendar?month=2026-01&player=Nobody").status_code == 404
    assert web.get("/api/calendar?month=2026-01&result=maybe").status_code == 400
    assert web.get("/calendar?month=2026-01&player=a,b,c").status_code == 400
    assert "know that Tree" in web.get("/calendar?rival=Nobody").get_data(as_text=True)


def test_calendar_without_filters_answers_as_before(database, web):
    seed(database)
    d = web.get("/api/calendar?month=2026-01").get_json()
    for k in ("month", "title", "prev", "next", "first_weekday", "days", "totals",
              "first_night", "last_night", "updated"):
        assert k in d
    assert d["totals"] == {"nights": 3, "games": 6, "wins": 2, "losses": 3, "ties": 1}
    assert d["prev"] == "2025-12" and d["filters"]["active"] is False
    day = d["days"][1]
    assert set(day) == {"date", "day", "weekday", "games", "wins", "losses", "ties", "players",
                        "level", "today", "future", "clips", "shenanigans", "mcc", "h5"}   # 🎬 + 🏳️🚩😏 + MCC + Halo 5
    assert (day["games"], day["players"], day["level"]) == (2, 3, 1)


def test_year_view(database, web):
    seed(database)
    d, _ = _cal(web, year="2026")
    assert d["view"] == "year" and len(d["months"]) == 12
    assert d["totals"]["nights"] == 3 and d["prev"] == "2025" and d["next"] in (None, "2027")
    assert d["months"][0]["totals"]["games"] == 6 and d["months"][1]["totals"]["nights"] == 0
    assert d["months"][0]["days"][1]["level"] == calendar_page.level(2)     # same scale
    d, hits = _cal(web, year="2026", map="Aquarius")
    assert hits == ["01-02", "01-07"] and d["totals"]["games"] == 3
    assert d["months"][0]["totals"]["nights"] == 2
    d, _ = _cal(web, year="2025")
    assert d["totals"]["nights"] == 1 and d["prev"] is None and d["next"] == "2026"
    assert _cal(web, year="2025", month="2026-01")[0]["view"] == "month"     # month wins
    assert web.get("/api/calendar?year=1999").status_code == 400
    html = web.get("/calendar?year=2026&player=Bravo").get_data(as_text=True)
    assert '"view": "year"' in html


def test_month_attendance_iron_tree_and_recap_on_the_page(database, web):
    seed(database)
    d = web.get("/api/calendar?month=2026-01").get_json()
    assert d["attendance"] == [{"gamertag": "Bravo", "nights": 3, "games": 5},
                               {"gamertag": "Alpha Wolf", "nights": 2, "games": 4},
                               {"gamertag": "Snake Magic", "nights": 2, "games": 4}]
    assert d["iron_tree"]["gamertags"] == ["Bravo"]
    assert d["recap"]["title"] == "January 2026"                 # the month is over
    assert web.get("/api/calendar").get_json()["recap"] is None  # this month is not
    html = web.get("/calendar?month=2026-01").get_data(as_text=True)
    assert "Iron Tree" in html


def test_player_page_streaks(database):
    import player_page
    player_page.clear_cache()
    seed(database)
    a = player_page.load("Bravo", now=cdmx(2026, 2, 10, 12))["attendance"]
    assert (a["current"], a["longest"]) == (4, 4)
    assert (a["longest_from"], a["longest_to"]) == ("2025-12-30", "2026-01-07")
    assert a["total_nights"] == 4 and len(a["months"]) == 12
    assert a["months"][-2] == {"month": "2026-01", "label": "Jan", "nights": 3, "games": 5}
    player_page.clear_cache()
    a = player_page.load("Alpha Wolf", now=cdmx(2026, 2, 10, 12))["attendance"]
    assert (a["current"], a["longest"], a["longest_to"]) == (1, 2, "2026-01-02")   # across years
    player_page.clear_cache()


# ---------- monthly recap ----------
def awards(database):
    for d, gt in ((D(2026, 1, 2), "Alpha Wolf"), (D(2026, 1, 5), "Bravo"),
                  (D(2026, 1, 7), "Alpha Wolf")):
        database.claim_awards(d, 2, {"mvp": {"gamertag": gt}, "improved": None, "duo": None}, "🏆")


def test_monthly_recap_content(database, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://trees.example")
    seed(database)
    awards(database)
    p = monthly_recap.compute(JAN)
    assert (p["nights"], p["games"], p["wins"], p["losses"], p["ties"]) == (3, 6, 2, 3, 1)
    assert p["win_pct"] == 33
    assert p["best_night"]["date"] == "2026-01-07"        # 1 win each: fewer losses wins
    assert p["longest_night"]["date"] == "2026-01-02"     # 2 games each: more wins, then earliest
    assert p["iron_tree"]["gamertags"] == ["Bravo"]
    assert p["mvp"] == {"gamertags": ["Alpha Wolf"], "count": 2}
    assert p["streak"] == {"nights": 4, "gamertags": ["Bravo"]}
    assert p["rival"]["gamertag"] == "Dark Lord" and p["rival"]["encounters"] == 4
    text = monthly_recap.format_message(p)
    assert text.splitlines()[0] == "📅 January 2026 recap"
    assert "🎮 3 game nights · 6 games · 2W - 3L - 1T (33% wins)" in text
    assert "🌲 Iron Tree: Bravo — 3 nights, 5 games" in text
    assert "👑 Most MVPs: Alpha Wolf (2)" in text
    assert "🔥 Longest active streak: Bravo — 4 nights in a row" in text
    assert "🎯 Most faced rival: Dark Lord — 4 games, we went 2-1-1" in text
    assert text.endswith("Full month: https://trees.example/calendar?month=2026-01")
    assert monthly_recap.compute(D(2026, 3, 1)) is None


def test_monthly_recap_posts_once_and_retries_until_day_three(database, monkeypatch):
    seed(database)
    sent = []
    monkeypatch.setenv("MONTHLY_RECAP", "1")

    def broken(text):
        raise ConnectionError("groupme down")

    feb = lambda day: cdmx(2026, 2, day, 6, 5)
    with pytest.raises(ConnectionError):
        monthly_recap.run(now=feb(1), sender=broken)
    assert database.monthly_recap_for(JAN) is None                  # released
    assert monthly_recap.run(now=feb(2), sender=sent.append) == "posted"
    assert monthly_recap.run(now=feb(3), sender=sent.append) == "already-posted"
    assert len(sent) == 1 and sent[0].startswith("📅 January 2026 recap")
    assert database.monthly_recap_for(JAN)["message"] == sent[0]


def test_monthly_recap_day_limit_switch_and_manual(database, monkeypatch):
    seed(database)
    sent = []
    run = lambda **kw: monthly_recap.run(sender=sent.append, **kw)
    monkeypatch.setenv("MONTHLY_RECAP", "1")
    assert run(now=cdmx(2026, 2, 4, 6)) == "too-late"
    monkeypatch.setenv("MONTHLY_RECAP_MAX_DAY", "5")
    assert run(now=cdmx(2026, 3, 5, 6)) == "no-games"              # February: nobody played
    monkeypatch.setenv("MONTHLY_RECAP", "0")
    assert run(now=cdmx(2026, 2, 1, 6)) == "off"
    assert run(now=cdmx(2026, 2, 1, 6), dry_run=True) == "dry-run"
    assert database.monthly_recap_for(JAN) is None                  # a preview reserves nothing
    # by hand, after day 3 and with the switch off (Database -> recap-post)
    assert run(month=JAN, now=cdmx(2026, 2, 20, 12), manual=True) == "posted"
    assert run(month=JAN, now=cdmx(2026, 2, 21, 12), manual=True) == "already-posted"
    assert run(month=D(2026, 2, 1), now=cdmx(2026, 2, 21, 12), manual=True) == "not-finished"
    assert len(sent) == 1


def test_monthly_recap_cli_month():
    assert monthly_recap.parse_args(["--month", "2026-11"]).month == D(2026, 11, 1)
    with pytest.raises(SystemExit):
        monthly_recap.parse_args(["--month", "2026-13"])
    assert monthly_recap.previous_month(D(2026, 1, 1)) == D(2025, 12, 1)


# ---------- the top bar ----------
def test_search_box_is_on_every_page(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for path in ("/calendar", "/most-wanted", "/player/Alpha", "/night/2026-01-02"):
        html = web.get(path).get_data(as_text=True)
        assert 'id="site-search"' in html and 'role="combobox"' in html, path
