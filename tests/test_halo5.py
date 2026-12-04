"""Halo 5 archive (/halo5): sync, resumable history, snapshot, page, images (no network)."""

import datetime as dt

import pytest

import app as bot
import halo5

D = dt.date
SWORD, MAGNUM, HEADSHOT = "2650887244", "4096745987", "3261908037"
SLAYER = "257a305e-4dd3-41f1-9824-dfe7e8bd59e1"
TRUTH_VARIANT, ALPINE_BASE = "e067ab67-2c9c-4444-b597-1e05d98dcedc", "c74c9d0f-f206-11e4-8330-24be05e24f7e"


@pytest.fixture(autouse=True)
def fresh_cache():
    halo5.clear_cache()
    yield
    halo5.clear_cache()


# ---------- pure ----------
def test_names_table_resolves_probe_ids():
    n = halo5.names()
    assert n["weapons"][SWORD] == "Energy Sword" and n["medals"][HEADSHOT] == "Headshot"
    assert n["modes"][SLAYER] == "Slayer" and n["map_variants"][TRUTH_VARIANT] == "Truth"
    assert n["maps"][ALPINE_BASE] == "Alpine"


def match(mid, day, result=3, variant=TRUTH_VARIANT, base=ALPINE_BASE, mode=SLAYER):
    return {"Id": {"MatchId": mid}, "MatchCompletedDate": {"ISO8601Date": f"{day}T00:00:00Z"},
            "MapId": base, "MapVariant": {"ResourceId": variant}, "GameBaseVariantId": mode,
            "Players": [{"Result": result}]}


def test_page_rows():
    rows = halo5.page_rows([match("m1", "2016-03-04", 2), {"Id": {}}, {"MatchCompletedDate": {}}])
    assert rows == [("m1", D(2016, 3, 4), ALPINE_BASE, TRUTH_VARIANT, SLAYER, 2)]


def arena(games, wins, kills, deaths, hours, weapon=SWORD, medal=HEADSHOT):
    return {"games": games, "wins": wins, "win_pct": round(100 * wins / games, 1), "kills": kills,
            "deaths": deaths, "hours": hours, "top_weapon": {"id": weapon, "kills": 10},
            "top_medals": [{"id": medal, "count": 5}]}


def test_build_snapshot():
    raw = {
        "trees": [
            (1, "Hidan MX", "Hidan Mx", 148, arena(500, 260, 1100, 1000, 70.0, MAGNUM),
             {"games": 100, "wins": 50, "hours": 20.0}, True, True),
            (2, "Dark Samurai112", "Dark Samurai112", 152, arena(400, 260, 1420, 1000, 60.0),
             {"games": 300, "wins": 200, "hours": 90.4}, False, False),
            (3, "Newbie", "Newbie", 20, arena(10, 9, 100, 10, 2.0), None, False, False),
        ],
        "span": (D(2015, 10, 27), D(2022, 12, 3), 900),
        "group_span": (D(2015, 11, 2), D(2022, 1, 1), 120),
        "years": [(2015, 20), (2016, 100)],
        "since": [(1, D(2015, 11, 2), 120), (2, D(2015, 11, 2), 120)],
        "maps": [(TRUTH_VARIANT, ALPINE_BASE, 50), (None, ALPINE_BASE, 30), ("unknown", "unknown", 40)],
        "modes": [(SLAYER, 100), ("nope", 20)],
        "scan": (3, 2),
    }
    d = halo5.build(raw)
    assert [t["gamertag"] for t in d["trees"]] == ["Dark Samurai112", "Hidan MX", "Newbie"]  # by hours
    hidan = d["trees"][1]
    assert hidan["weapon"] == "Magnum" and hidan["medal"] == "Headshot" and hidan["since"] == "2015-11-02"
    assert hidan["hours"] == 90 and hidan["games"] == 600 and hidan["kd"] == 1.1
    assert hidan["spartan"] == "/halo5/img/1/spartan.png" and d["trees"][0]["spartan"] is None
    assert d["trees"][2]["since"] is None
    assert d["totals"] == {"trees": 3, "games": 1310, "hours": 242, "kills": 2620, "group_games": 120}
    assert d["first_group_day"] == "2015-11-02" and d["first_day"] == "2015-10-27"
    assert d["maps"] == [{"name": "Truth", "games": 50}, {"name": "Alpine", "games": 30}]   # unknown dropped
    assert d["modes"] == [{"name": "Slayer", "games": 100}]
    assert hidan["tree_since"] is None and hidan["tree_era"] is None    # before migration 014
    assert d["history"] == {"trees": 3, "done": 2, "matches": 900}
    fame = {f["title"]: f for f in d["fame"]}
    assert fame["Most hours"]["who"] == "Dark Samurai112"
    assert fame["Best K/D"]["who"] == "Dark Samurai112"           # Newbie: under 100 games
    assert fame["Best win rate"]["who"] == "Dark Samurai112"
    assert fame["King of Warzone"]["stat"] == "90 h in Warzone"
    assert fame["Max rank"]["who"] == "Dark Samurai112"
    assert fame["Energy Sword club"]["who"] == "2 Trees"


def test_build_snapshot_with_tree_since():
    raw = {
        "trees": [(1, "Hidan MX", "Hidan Mx", 148, arena(500, 260, 1100, 1000, 70.0), None, False, False),
                  (2, "ElPrimoJorge", "ElPrimoJorge", 60, arena(50, 20, 100, 100, 5.0), None, False, False)],
        "span": (D(2015, 10, 27), D(2022, 12, 3), 900), "group_span": (D(2015, 11, 2), D(2022, 1, 1), 120),
        "years": [], "since": [(1, D(2018, 11, 24), 300), (2, D(2016, 11, 24), 4)],
        "maps": [], "modes": [], "scan": (2, 2),
        "tree": [(1, D(2021, 6, 24), "Halo 5", "calculated"), (2, D(2023, 4, 8), "Infinite", "manual")],
    }
    by = {t["gamertag"]: t for t in halo5.build(raw)["trees"]}
    assert by["Hidan MX"]["tree_since"] == "2021-06-24" and by["Hidan MX"]["tree_era"] == "Halo 5"
    assert by["Hidan MX"]["since"] == "2018-11-24" and not by["Hidan MX"]["tree_since_manual"]
    assert by["ElPrimoJorge"]["tree_era"] == "Infinite" and by["ElPrimoJorge"]["tree_since_manual"]


# ---------- fakes ----------
class Resp:
    def __init__(self, status=200, body=None, headers=None, content=b""):
        self.status_code, self._body, self.headers, self.content = status, body, headers or {}, content

    def json(self):
        return self._body


class FakeApi:
    """Service records for every gamertag but 'Ghost'; histories from `hist` (pages of 25)."""
    calls = throttled = 0

    def __init__(self, hist):
        self.hist = hist

    def json(self, path, params=None):
        out = []
        key = "ArenaStats" if path.endswith("arena") else "WarzoneStat"
        for gt in params["players"].split(","):
            if gt == "Ghost":
                out.append({"Id": gt, "ResultCode": 1})
                continue
            out.append({"Id": gt.lower(), "ResultCode": 0, "Result": {
                "PlayerId": {"Gamertag": gt}, "SpartanRank": 150,
                key: {"TotalGamesCompleted": 200, "TotalGamesWon": 120, "TotalKills": 300,
                      "TotalDeaths": 200, "TotalTimePlayed": "PT10H",
                      "WeaponWithMostKills": {"WeaponId": {"StockId": int(SWORD)}, "TotalKills": 90},
                      "MedalAwards": [{"MedalId": int(HEADSHOT), "Count": 40}]}}})
        return {"Results": out}

    def get(self, path, params=None, redirects=True):
        self.calls += 1
        if "/profile/" in path:
            return Resp(302, headers={"Location": "https://img.example/x.png"})
        gt = path.split("/players/")[1].split("/")[0].replace("%20", " ")
        if gt not in self.hist:
            return Resp(404)
        rows = self.hist[gt][params["start"]:params["start"] + params["count"]]
        return Resp(200, {"Results": rows})


@pytest.fixture
def png(monkeypatch):
    monkeypatch.setattr(halo5.requests, "get", lambda url, timeout=None: Resp(
        200, headers={"Content-Type": "image/png"}, content=b"\x89PNG fake"))


def seed_players(db):
    db.sync_players({1: "Hidan MX", 2: "Dark Samurai112", 3: "Ghost", 4: "Lone Wolf"})


def history_for(n_shared=30):
    shared = [match(f"00000000-0000-0000-0000-{i:012d}", "2016-01-%02d" % (i % 28 + 1)) for i in range(n_shared)]
    solo = [match("00000000-0000-0000-0001-000000000001", "2015-10-27")]
    return {"Hidan MX": shared + solo, "Dark Samurai112": shared,
            "Lone Wolf": [match("00000000-0000-0000-0002-000000000001", "2015-12-01")]}


# ---------- with the database ----------
def test_sync_history_and_page(database, png):
    seed_players(database)
    api = FakeApi(history_for())
    found, missing = halo5.sync(api, database.h5_members())
    assert sorted(found) == ["Dark Samurai112", "Hidan MX", "Lone Wolf"] and missing == ["Ghost"]
    assert database.h5_image(1, "spartan") == b"\x89PNG fake"

    out = halo5.history(api, database.h5_members(), minutes=10)
    assert out["errors"] == [] and out["done"] == 4          # Ghost: 404, marked done
    data = halo5.rebuild()
    assert data["totals"]["group_games"] == 30
    assert data["first_day"] == "2015-10-27" and data["first_group_day"] == "2016-01-01"
    by = {t["gamertag"]: t for t in data["trees"]}
    assert by["Hidan MX"]["since"] == "2016-01-01" and by["Hidan MX"]["games_together"] == 30
    assert by["Lone Wolf"]["since"] is None                    # never played with another Tree
    assert data["maps"] == [{"name": "Truth", "games": 30}]
    assert data["modes"] == [{"name": "Slayer", "games": 30}]
    assert data["history"]["done"] == 4

    web = bot.app.test_client()
    r = web.get("/halo5")
    assert r.status_code == 200 and b"Where it all began" in r.data
    api_json = web.get("/api/halo5").get_json()
    assert api_json["totals"]["group_games"] == 30
    img = web.get("/halo5/img/1/spartan.png")
    assert img.status_code == 200 and img.mimetype == "image/png" and "max-age" in img.headers["Cache-Control"]
    assert web.get("/halo5/img/2/emblem.png").status_code == 200
    assert web.get("/halo5/img/1/other.png").status_code == 404
    assert web.get("/halo5/img/999/spartan.png").status_code == 404


def test_tree_since_saved_and_shown(database, png, monkeypatch):
    import sheets
    import tree_since
    seed_players(database)
    api = FakeApi(history_for())
    halo5.sync(api, database.h5_members())
    halo5.history(api, database.h5_members(), minutes=10)
    monkeypatch.setattr(sheets, "tree_since_overrides", lambda: {"Lone Wolf": "2019-05"})
    assert tree_since.refresh() is True
    info = database.tree_since_of(1)
    assert info == {"tree_since": "2016-01-01", "tree_era": "Halo 5", "source": "calculated",
                    "first_h5": "2016-01-01", "first_inf": None}
    assert database.tree_since_of(4)["source"] == "manual"
    by = {t["gamertag"]: t for t in database.get_snapshot("halo5")["trees"]}
    assert by["Hidan MX"]["tree_since"] == "2016-01-01" and by["Hidan MX"]["tree_era"] == "Halo 5"
    assert by["Lone Wolf"]["tree_since"] == "2019-05-01" and by["Lone Wolf"]["tree_since_manual"]

    monkeypatch.setattr(sheets, "tree_since_overrides", lambda: (_ for _ in ()).throw(OSError("Sheets down")))
    assert tree_since.refresh() is False                    # nothing saved: the manual date stays
    assert database.tree_since_of(4)["tree_since"] == "2019-05-01"


def test_history_resumes_where_it_stopped(database):
    seed_players(database)
    api = FakeApi(history_for(n_shared=60))          # Hidan: 61 matches = 3 pages
    ticks = iter([0, 0] + [10_000] * 50)             # deadline, one page, then out of time
    out = halo5.history(api, database.h5_members(), minutes=1, clock=lambda: next(ticks))
    assert out["pages"] == 1 and out["left"] >= 1
    assert database.h5_scan_state([2])[2] == (25, False)    # Dark Samurai112 goes first
    out = halo5.history(api, database.h5_members(), minutes=10)
    assert out["errors"] == []
    with database.connection() as conn:
        n = conn.execute("SELECT count(*) FROM h5_match_players WHERE xuid = 1").fetchone()[0]
    assert n == 61                                    # nothing lost or repeated
    assert database.h5_scan_state([1, 2]) == {1: (61, True), 2: (60, True)}


def test_page_not_built_yet(database):
    r = bot.app.test_client().get("/halo5")
    assert r.status_code == 404 and b"not been built yet" in r.data


# ---------- without a database ----------
def test_page_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    web = bot.app.test_client()
    assert web.get("/halo5").status_code == 503
    assert web.get("/api/halo5").status_code == 503
    assert web.get("/halo5/img/1/spartan.png").status_code == 404


def test_home_card_links_to_halo5_top_bar_does_not(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import re
    html = bot.app.test_client().get("/").get_data(as_text=True)
    links = re.search(r'<div class="links">(.*?)</div>', html, re.S).group(1)
    assert "/halo5" not in links                      # light top bar (PR #28)
    assert html.count('href="/halo5"') == 1           # the home card
