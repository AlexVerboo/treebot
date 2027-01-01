"""Trees Wrapped (wrapped.py): the year's numbers, titles, the reveal and who sees what."""

import datetime as dt

import app as bot
import db
import wrapped
from test_clips import A, B, NIGHT, _store_night
from test_portal import site  # noqa: F401  (fixture)

C = db.CDMX
X, Y, Z = "1", "2", "3"


def row(night, mid, xuid, gt, outcome="win", kills=10, deaths=5, assists=3, map_="Recharge",
        mode="Slayer", hour=21, acc=50.0, spree=3):
    st = dt.datetime(night.year, night.month, night.day, hour, 0, tzinfo=C)
    if hour < 6:
        st += dt.timedelta(days=1)
    return {"night_date": night, "match_id": mid, "start_time": st, "duration_s": 600, "map": map_,
            "mode": mode, "outcome": outcome, "xuid": xuid, "gamertag": gt, "kills": kills,
            "deaths": deaths, "assists": assists, "damage_dealt": 3000, "accuracy": acc,
            "personal_score": 900, "max_killing_spree": spree}


D1, D2, D3, D4 = dt.date(2026, 2, 1), dt.date(2026, 2, 3), dt.date(2026, 3, 5), dt.date(2026, 3, 6)
ROWS = [
    # night 1: two wins, X + Y
    row(D1, "m1", X, "Hidan MX", kills=20), row(D1, "m1", Y, "Man Of War"),
    row(D1, "m2", X, "Hidan MX", map_="Streets"), row(D1, "m2", Y, "Man Of War", map_="Streets"),
    # night 2: a loss with Z
    row(D2, "m3", X, "Hidan MX", "loss", assists=9), row(D2, "m3", Z, "cam 680", "loss", kills=2, assists=12),
    # night 3: X + Y, late game
    row(D3, "m4", X, "Hidan MX", hour=1), row(D3, "m4", Y, "Man Of War", hour=1, kills=30, deaths=2, spree=8),
    # night 4: X + Y + Z
    row(D4, "m5", X, "Hidan MX", "tie"), row(D4, "m5", Y, "Man Of War", "tie"), row(D4, "m5", Z, "cam 680", "tie"),
]


def build(**kw):
    return wrapped.build(2026, dt.date(2026, 1, 1), dt.date(2026, 12, 17), ROWS, **kw)


def test_group_numbers():
    w = build(mvps=["Hidan MX", "Hidan MX", "Man Of War"], sixty_nine=1,
              firsts={Z: dt.date(2026, 2, 3), X: dt.date(2023, 1, 1)},
              media=({"clips": 4, "captures": 2}, {X: 3}), min_n=2)
    g = w["group"]
    assert (g["nights"], g["games"], g["wins"], g["losses"], g["ties"]) == (4, 5, 3, 1, 1)
    assert g["win_pct"] == 60 and g["hours"] == 1
    assert g["best_night"]["date"] == D1.isoformat() and g["best_night"]["wins"] == 2
    assert g["busiest_month"]["month"] in ("2026-02", "2026-03") and g["busiest_month"]["nights"] == 2
    assert g["top_maps"][0] == {"map": "Recharge", "games": 4, "wins": 2, "win_pct": 50}
    assert g["iron_tree"] == {"gamertags": ["Hidan MX"], "nights": 4, "games": 5}
    assert g["mvp"] == {"gamertags": ["Hidan MX"], "count": 2}
    assert g["best_game"]["gamertag"] == "Man Of War" and g["best_game"]["kills"] == 30
    assert g["new_trees"] == ["cam 680"] and g["sixty_nine"] == 1
    assert g["media"] == {"clips": 4, "captures": 2}


def test_trees_and_wingmen():
    w = build(mvps=["Hidan MX"], media=({}, {X: 3}), min_n=3)
    assert [t["gamertag"] for t in w["trees"]] == ["Hidan MX", "Man Of War"]
    assert w["others"] == ["cam 680"]
    h, m = w["trees"]
    assert (h["nights"], h["games"], h["wins"], h["losses"], h["ties"]) == (4, 5, 3, 1, 1)
    assert h["nights_rank"] == 1 and m["nights_rank"] == 2
    assert h["wingman"]["gamertag"] == "Man Of War" and h["wingman"]["games"] == 4
    assert m["wingman"]["gamertag"] == "Hidan MX"
    assert h["media"] == 3 and h["mvps"] == 1 and h["longest_streak"] == 4
    assert m["best_game"]["kills"] == 30 and h["late_pct"] == 20
    assert h["fav_map"]["map"] == "Recharge"
    # every star gets a title; two Trees never share one while titles are left
    assert h["title"] and m["title"] and h["title"]["key"] != m["title"]["key"]


def test_titles_go_to_the_best():
    trees = [{"xuid": str(i), "gamertag": f"T{i}", "games": 50, "nights": 10 + i, "kills_pg": 5.0,
              "assists_pg": 2.0, "deaths_pg": 9.0, "win_pct": 50, "accuracy": 40.0, "spree": 3,
              "damage_pg": 3000, "maps_played": 5, "late_pct": 10, "mvps": 0, "kills": 250}
             for i in range(3)]
    trees[0]["kills_pg"] = 12.5
    wrapped.assign_titles(trees)
    assert trees[2]["title"]["key"] == "iron" and trees[2]["title"]["rank"] == 1
    assert trees[0]["title"]["key"] == "slayer" and "12.5 kills" in trees[0]["title"]["why"]
    assert all(t["title"] for t in trees)


def test_empty():
    assert wrapped.build(2026, dt.date(2026, 1, 1), dt.date(2026, 12, 17), []) is None


def test_window_and_reveal(monkeypatch):
    monkeypatch.delenv("WRAPPED_REVEAL", raising=False)
    monkeypatch.setenv("WRAPPED_YEAR", "2026")
    at = lambda *a: dt.datetime(*a, tzinfo=C)
    first, dec17 = dt.date(2026, 1, 1), dt.date(2026, 12, 17)
    assert wrapped.window(at(2026, 12, 10, 12)) == (first, dec17)
    assert wrapped.window(at(2026, 12, 18, 23)) == (first, dec17)
    assert wrapped.window(at(2026, 12, 19, 5)) == (first, dec17)          # the night is not over
    assert wrapped.window(at(2026, 12, 19, 7)) == (first, dt.date(2026, 12, 18))   # the finale
    assert wrapped.window(at(2027, 1, 3, 12)) == (first, dt.date(2026, 12, 31))
    assert not wrapped.revealed(at(2026, 12, 18, 19, 59))
    assert wrapped.revealed(at(2026, 12, 18, 20, 0))
    monkeypatch.setenv("WRAPPED_REVEAL", "2026-12-06T09:00")
    assert wrapped.revealed(at(2026, 12, 6, 9, 0))


# ==============================
# With the database
# ==============================
def test_compute_from_db(database, monkeypatch):
    _store_night()
    monkeypatch.setenv("WRAPPED_YEAR", "2026")
    monkeypatch.setenv("WRAPPED_MIN_NIGHTS", "1")
    w = wrapped.compute(dt.datetime(2026, 12, 10, 12, tzinfo=C))
    assert w["group"]["nights"] == 1 and w["group"]["games"] == 2
    assert {t["gamertag"] for t in w["trees"]} == {"Hidan MX", "Dark Samurai112"}
    assert w["group"]["best_night"]["date"] == NIGHT.isoformat()
    assert w["finale"] is False
    assert sorted(w["group"]["new_trees"]) == ["Dark Samurai112", "Hidan MX"]   # first night: 2026
    with db.connection() as conn:                                      # an old Tree (Halo 5)
        conn.execute("UPDATE players SET tree_since = '2015-11-11' WHERE xuid = %s", (int(B),))
    w = wrapped.compute(dt.datetime(2026, 12, 10, 12, tzinfo=C))
    assert w["group"]["new_trees"] == ["Hidan MX"]
    hidan = wrapped.find_tree(w, "hidanmx")
    assert hidan["wingman"]["gamertag"] == "Dark Samurai112" and hidan["xuid"] == A
    assert wrapped.find_tree(w, "Dark Samurai112")["xuid"] == B


def test_pages(site, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WRAPPED_YEAR", "2026")
    monkeypatch.setenv("WRAPPED_MIN_NIGHTS", "1")
    monkeypatch.setenv("WRAPPED_REVEAL", "2099-01-01T00:00")
    wrapped.clear_cache()
    anon = bot.app.test_client()
    page = anon.get("/wrapped")
    assert page.status_code == 200 and b'"mode": "teaser"' in page.data
    assert anon.get("/api/wrapped").get_json()["mode"] == "teaser"
    assert "wrapped" not in anon.get("/api/wrapped/Hidan%20MX").get_json()   # nothing leaks
    tree = site("222")                                   # not an admin: still the teaser
    assert tree.get("/api/wrapped").get_json()["mode"] == "teaser"
    admin = site("111")
    data = admin.get("/api/wrapped").get_json()
    assert data["mode"] == "group" and data["preview"] is True and data["me"] == "hidanmx"
    assert admin.get("/api/wrapped/hidan%20mx").get_json()["tree"]["gamertag"] == "Hidan MX"
    assert admin.get("/wrapped/nobody").status_code == 404
    say = lambda txt: bot.handle_message({"id": "w", "text": txt, "name": "n", "sender_id": "111",
                                          "sender_type": "user", "attachments": []})
    say("wrapped!")
    assert "not out yet" in site.posted[-1]["text"]
    assert b"Trees Wrapped" not in anon.get("/").data
    monkeypatch.setenv("WRAPPED_REVEAL", "2020-01-01T00:00")     # revealed: everybody
    open_ = anon.get("/api/wrapped/Dark%20Samurai112").get_json()
    assert open_["mode"] == "tree" and open_["preview"] is False
    say("wrapped!")
    assert site.posted[-1]["text"].endswith("/wrapped/Hidan%20MX")
    assert b"Trees Wrapped 2026" in anon.get("/").data


def test_ex_members_get_no_story():
    gone = [dict(r, active=(r["xuid"] != Z)) for r in ROWS]
    w = wrapped.build(2026, dt.date(2026, 1, 1), dt.date(2026, 12, 17), gone, min_n=1)
    assert [t["gamertag"] for t in w["trees"]] == ["Hidan MX", "Man Of War"]
    assert "cam 680" not in w["others"] and w["group"]["games"] == 5 and w["group"]["trees"] == 2


# ==============================
# Tips for next year
# ==============================
def tree(**kw):
    t = {"gamertag": "T", "games": 80, "nights": 30, "win_pct": 50, "kills_pg": 12.0,
         "assists_pg": 6.0, "deaths_pg": 10.0, "accuracy": 48.0, "kd": 1.2, "longest_streak": 5,
         "best_map": None, "worst_map": None, "best_partner": None, "fav_mode": None, "modes": [],
         "early": {"games": 0, "win_pct": 0}, "late": {"games": 0, "win_pct": 0}, "title": None}
    t.update(kw)
    return t


BASE = {"nights": 30, "win_pct": 50, "kills_pg": 12.0, "assists_pg": 6.0, "deaths_pg": 10.0,
        "accuracy": 48.0, "kd": 1.2}


def test_tips_pick_the_strongest_one_per_kind():
    t = tree(deaths_pg=13.0, accuracy=41.0, nights=12,
             best_map={"map": "Recharge", "games": 20, "win_pct": 70},
             worst_map={"map": "Streets", "games": 15, "win_pct": 20},
             best_partner={"gamertag": "Man Of War", "games": 30, "win_pct": 65})
    tips = wrapped.tips_for(t, BASE, 120, 2026)
    keys = [x["key"] for x in tips]
    assert keys[0] == "deaths"                                # 30% more deaths than a typical Tree
    assert set(keys) == {"deaths", "worst_map", "accuracy"}   # one map tip; weaker ones wait
    crack = next(x for x in tips if x["key"] == "worst_map")
    assert crack["head"] == "Crack Streets in 2027" and "20% wins in 15 games" in crack["body"]


def test_tips_never_empty_for_a_solid_tree():
    t = tree(title={"key": "iron", "emoji": "🌲", "name": "Iron Tree", "why": "30 game nights", "rank": 1})
    tips = wrapped.tips_for(t, BASE, 120, 2026)
    assert [x["key"] for x in tips] == ["streak", "title", "kd"]
    assert tips[0]["head"] == "6 nights in a row" and tips[2]["head"] == "K/D over 1.30"
    assert tips[1]["body"].startswith("30 game nights this year")


def test_tips_modes_night_and_partner():
    t = tree(fav_mode={"mode": "Slayer", "games": 50},
             modes=[{"mode": "Slayer", "games": 50, "win_pct": 40}, {"mode": "CTF", "games": 20, "win_pct": 65}],
             early={"games": 40, "win_pct": 60}, late={"games": 40, "win_pct": 35},
             best_partner={"gamertag": "cam 680", "games": 9, "win_pct": 70})
    keys = [x["key"] for x in wrapped.tips_for(t, BASE, 120, 2026)]
    assert keys == ["mode", "early", "partner"]


def test_every_story_gets_tips():
    w = build(min_n=1)
    for t in w["trees"]:
        assert 1 <= len(t["tips"]) <= 3
        assert all(x["head"] and x["body"] for x in t["tips"])


def test_wrapped_is_archived_when_its_year_ends(monkeypatch):
    """From Jan 1 at 6 am the Wrapped is final: one computation, then only R2 or memory."""
    for var in ("WRAPPED_YEAR", "WRAPPED_REVEAL"):
        monkeypatch.delenv(var, raising=False)
    at = lambda y, m, d, h: dt.datetime(y, m, d, h, tzinfo=wrapped.db.CDMX)
    assert wrapped.year(at(2027, 3, 1, 12)) == 2026                # stays until the next reveal
    assert not wrapped.archived(at(2026, 12, 31, 23)) and not wrapped.archived(at(2027, 1, 1, 5))
    assert wrapped.archived(at(2027, 1, 1, 6))
    store, runs = {}, []
    monkeypatch.setattr(wrapped.r2, "configured", lambda: True)
    monkeypatch.setattr(wrapped.r2, "get", lambda key: store.get(key))
    monkeypatch.setattr(wrapped.r2, "put", lambda k, data, ctype="": store.__setitem__(k, (data, ctype)))
    monkeypatch.setattr(wrapped, "compute", lambda now=None: runs.append(1) or {"year": 2026, "trees": []})
    wrapped._archive.clear()
    later = at(2027, 3, 1, 12)
    assert wrapped.cached(later)["year"] == 2026
    wrapped._archive.clear(); wrapped.clear_cache()                 # the instance restarted
    assert wrapped.cached(later)["year"] == 2026 and runs == [1]
    wrapped._archive.clear()
