"""Maps & Modes catalog (/maps, /modes): pictures from the Halo map metadata and the page data."""

import asyncio
import datetime as dt
import io
from types import SimpleNamespace as NS

import pytest

import ingest
import maps
import sheets
from fakes import T0, FakeHalo, match

A, B = "2533274800000001", "2533274800000002"
MEMBERS = {A: "Alpha", B: "Bravo"}


def run(coro):
    return asyncio.run(coro)


def png(w=1920, h=1080, color=(30, 120, 200)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


# ---------- pure ----------
def test_keys_and_slugs():
    assert maps.key("Live Fire") == "livefire"
    assert maps.slug("Live Fire") == "live-fire"
    assert maps.slug("Behemoth (Forge) ") == "behemoth-forge"


def test_pick_image_prefers_hero():
    paths = ["images/thumbnail.jpg", "images/screenshot1.jpg", "images/hero.jpg", "map.mvar"]
    assert maps.pick_image(paths) == "images/hero.jpg"
    assert maps.pick_image(["images/thumbnail.jpg", "x.mvar"]) == "images/thumbnail.jpg"
    assert maps.pick_image(["map.mvar"]) is None
    assert maps.pick_image(None) is None


def test_image_url_only_on_halo_hosts():
    prefix = "https://blobs-infiniteugc.svc.halowaypoint.com/ugcstorage/map/abc/def"
    assert maps.image_url(prefix, "images/hero.jpg") == prefix + "/images/hero.jpg"
    assert maps.image_url("https://evil.example.com/x/", "images/hero.jpg") is None
    assert maps.image_url("http://blobs-infiniteugc.svc.halowaypoint.com/x/", "a.jpg") is None
    assert maps.image_url(prefix, None) is None


def test_to_webp_shrinks_both_sizes():
    image, thumb, w, h = maps.to_webp(png())
    assert (w, h) == (1280, 720)
    assert image[:4] == b"RIFF" and thumb[:4] == b"RIFF" and len(thumb) < len(image)


QP = ("Quick Play", None, 4, 2, True)          # playlist, variant, biggest team, teams, rivals
BTB = ("Big Team Battle", None, 12, 2, True)
ROWS = {
    "games": [
        ("Live Fire", "Slayer", "SLAYER", *QP, 10, 7, 3, 0, 4, dt.date(2026, 10, 1), dt.date(2026, 11, 27), 6000),
        ("Live Fire", "Capture the Flag", "CTF", *QP, 4, 1, 2, 1, 2, dt.date(2026, 10, 5), dt.date(2026, 11, 20), 4000),
        ("Aquarius", "Slayer", "SLAYER", *BTB, 2, 2, 0, 0, 1, dt.date(2026, 11, 3), dt.date(2026, 11, 3), 1200),
    ],
    "trees": [
        ("Live Fire", "Slayer", "SLAYER", *QP, "Alpha", "pic-a", 10, 7, 150, 100, 40),
        ("Live Fire", "Capture the Flag", "CTF", *QP, "Alpha", "pic-a", 4, 1, 40, 50, 10),
        ("Live Fire", "Slayer", "SLAYER", *QP, "Bravo", "", 3, 2, 60, 20, 5),
        ("Aquarius", "Slayer", "SLAYER", *BTB, "Bravo", "", 2, 2, 30, 10, 2),
    ],
    "media": [("Live Fire", 7), ("Live Fire", 8)],
}


@pytest.mark.parametrize("args, size", [
    (("Big Team Battle", None, None, None, False), "12v12"),
    (("Ranked Arena", None, None, None, False), "4v4"),
    (("Quick Play", None, 9, 2, True), "4v4"),            # the playlist wins over join-in-progress
    (("Squad Battle", None, 4, 2, True), "8v8"),
    ((None, "Heavies", 8, 2, True), "12v12"),
    ((None, "Slayer", 12, 2, True), "12v12"),             # customs: their roster
    ((None, None, 8, 2, True), "8v8"),
    ((None, None, 4, 2, True), "4v4"),
    (("FFA Slayer", None, 8, 1, True), "other"),
    (("Team Doubles", None, 2, 2, True), "other"),
    ((None, None, 4, 3, True), "other"),
    ((None, None, None, None, False), "other"),
])
def test_team_size(args, size):
    assert maps.team_size(*args) == size


def test_build_splits_by_team_size():
    data = maps.build(ROWS)
    live, aqua = data["maps"]
    assert live["size_list"] == ["4v4"] and aqua["size_list"] == ["12v12"]
    slayer = data["modes"][0]
    assert slayer["size_list"] == ["4v4", "12v12"]
    assert slayer["sizes"]["12v12"]["games"] == 2 and slayer["sizes"]["4v4"]["games"] == 10
    assert [m["map"] for m in slayer["sizes"]["12v12"]["maps"]] == ["Aquarius"]
    assert [t["gamertag"] for t in slayer["sizes"]["12v12"]["trees"]["regulars"]] == ["Bravo"]
    assert data["totals"]["sizes"] == {"4v4": 14, "8v8": 0, "12v12": 2, "other": 0}


def test_build_counts_maps_modes_trees_and_records():
    records = {"btb": [{"tier": "best", "date": "Nov 2", "mode": "CTF", "map": "Live Fire",
                        "result": "3:12", "link": ""}],
               "squad": [{"tier": "good", "date": "", "mode": "Slayer", "map": "Aquarius",
                          "result": "50-21", "link": "https://x"}]}
    art = {"livefire": {"public_name": "Live Fire - Ranked", "description": "A UNSC facility.",
                        "has_image": True, "version": 5}}
    items = {7: {"id": 7, "title": "Clip"}}
    data = maps.build(ROWS, art, records, items, item=lambda c: {"id": c["id"]})

    live = data["maps"][0]
    assert live["name"] == "Live Fire" and live["slug"] == "live-fire"
    assert (live["games"], live["wins"], live["losses"], live["ties"]) == (14, 8, 5, 1)
    assert live["win_pct"] == 57 and live["hours"] == 2.8
    assert (live["first"], live["last"]) == ("2026-10-01", "2026-11-27")
    assert live["image"] == "/maps/img/livefire.webp?v=5"
    assert live["thumb"] == "/maps/img/livefire-thumb.webp?v=5"
    assert live["official_name"] == "Live Fire - Ranked" and live["description"]
    assert [m["mode"] for m in live["modes"]] == ["Slayer", "Capture the Flag"]
    assert live["records"][0]["result"] == "3:12" and live["records"][0]["kind"] == "Big Team"
    assert live["records"][0]["size"] == "12v12"
    assert live["media_count"] == 2 and live["media"] == [{"id": 7}]
    regulars = live["trees"]["regulars"]
    assert [t["gamertag"] for t in regulars] == ["Alpha", "Bravo"] and regulars[0]["games"] == 14
    assert [t["gamertag"] for t in live["trees"]["best"]] == ["Alpha"]       # Bravo: 3 games

    aqua = data["maps"][1]
    assert aqua["image"] is None and aqua["records"][0]["result"] == "50-21"

    slayer = data["modes"][0]
    assert slayer["name"] == "Slayer" and slayer["games"] == 12 and slayer["category"] == "SLAYER"
    assert [m["map"] for m in slayer["maps"]] == ["Live Fire", "Aquarius"]
    assert [t["gamertag"] for t in slayer["trees"]["best"]] == ["Bravo", "Alpha"]   # 5 games each
    ctf = data["modes"][1]
    assert ctf["records"][0]["map"] == "Live Fire"                       # "CTF" in the sheet
    assert {k: data["totals"][k] for k in ("maps", "modes", "games", "with_art")} == \
        {"maps": 2, "modes": 2, "games": 16, "with_art": 1}


def test_build_with_nothing():
    data = maps.build({"games": [], "trees": [], "media": []})
    assert data["maps"] == [] and data["modes"] == [] and data["totals"]["games"] == 0


# ---------- database ----------
class FakeSession:
    def __init__(self, body=None, status=200):
        self.body, self.status, self.urls = body, status, []

    async def get(self, url, headers=None):
        self.urls.append(url)
        return NS(status=self.status, read=self._read, release=lambda: None)

    async def _read(self):
        return self.body


def _meta(paths, prefix="https://blobs-infiniteugc.svc.halowaypoint.com/ugcstorage/map/1/2/"):
    async def get(asset_id, version_id):
        return NS(parse=_async(NS(public_name="Live Fire", description="Close quarters.",
                                  files=NS(prefix=prefix, file_relative_paths=paths))))
    return get


def _async(value):
    async def f():
        return value
    return f


def _seed(database, now):
    """Six group games of Alpha and Bravo at 9 pm Mexico City (T0), one per night."""
    games = [match(n, T0 - dt.timedelta(days=n), [(A, 0, "win" if n % 3 else "loss", 10),
                                                  (B, 0, "win" if n % 3 else "loss", 8)])
             for n in range(1, 7)]
    halo = FakeHalo({A: list(games), B: list(games)})
    run(ingest.run(halo, MEMBERS, days=3650, refresh_wanted=False))
    return halo


@pytest.fixture
def web(monkeypatch):
    import app as bot
    maps.clear_cache()
    monkeypatch.setattr(sheets, "get_records", lambda kind: [])
    yield bot.app.test_client()
    maps.clear_cache()


def test_pages_without_database_are_503(web, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert web.get("/maps").status_code == 503
    assert web.get("/modes").status_code == 503
    assert web.get("/api/maps").status_code == 503


def test_fetch_art_then_catalog_and_image(web, database, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    halo = _seed(database, now)
    assert [t["name"] for t in database.map_art_targets()] == ["Live Fire"]

    halo.discovery_ugc = NS(get_map=_meta(["images/thumbnail.jpg", "images/hero.png"]))
    session = FakeSession(png())
    assert run(maps.fetch_art(halo, session)) == 1
    assert session.urls[0].endswith("/images/hero.png")
    assert database.map_art_targets() == []                  # done: not asked again

    data = web.get("/api/maps").get_json()
    live = data["maps"][0]
    assert live["name"] == "Live Fire" and live["games"] == 6 and live["nights"] == 6
    assert live["description"] == "Close quarters." and live["image"].startswith("/maps/img/livefire.webp")
    assert data["modes"][0]["name"] == "Slayer"
    assert {t["gamertag"] for t in live["trees"]["regulars"]} == {"Alpha", "Bravo"}

    img = web.get("/maps/img/livefire.webp")
    assert img.status_code == 200 and img.mimetype == "image/webp" and img.data[:4] == b"RIFF"
    assert web.get("/maps/img/livefire-thumb.webp").status_code == 200
    assert web.get("/maps/img/nowhere.webp").status_code == 404

    page = web.get("/maps")
    assert page.status_code == 200 and b"Maps <span>&amp;</span> Modes" in page.data
    assert b'"Live Fire"' in page.data
    modes = web.get("/modes")
    assert modes.status_code == 200 and b'let tab = "modes"' in modes.data


def test_fetch_art_failures_are_counted_and_never_raise(database):
    now = dt.datetime.now(dt.timezone.utc)
    halo = _seed(database, now)
    halo.discovery_ugc = NS(get_map=_meta(["images/hero.jpg"]))
    for _ in range(3):                                        # the download keeps failing
        assert run(maps.fetch_art(halo, FakeSession(status=403))) == 0
    assert database.map_art_targets() == []                   # given up (retried in 7 days)
    with database.connection() as conn:
        tries, error = conn.execute("SELECT tries, error FROM map_art").fetchone()
    assert tries == 3 and "403" in error


def test_map_without_picture_is_not_asked_again(database):
    now = dt.datetime.now(dt.timezone.utc)
    halo = _seed(database, now)
    halo.discovery_ugc = NS(get_map=_meta(["map.mvar"]))
    assert run(maps.fetch_art(halo, FakeSession(png()))) == 0
    assert database.map_art_targets() == []
    assert database.map_art_index()["livefire"]["description"] == "Close quarters."


def test_home_links_to_the_catalog(web, monkeypatch):
    import home
    monkeypatch.setattr(home, "home_data", lambda: {})
    assert b'href="/maps"' in web.get("/").data


def test_home_favorites_come_from_the_catalog(web, database):
    import home
    _seed(database, None)
    fav = home.favorites()
    assert [m["name"] for m in fav["maps"]] == ["Live Fire"] and fav["maps"][0]["slug"] == "live-fire"
    assert [m["name"] for m in fav["modes"]] == ["Slayer"] and fav["modes"][0]["category"] == "SLAYER"
    assert fav["maps"][0]["sizes"] == ["4v4"] and fav["games"] == 6
    page = web.get("/").data
    assert b'id="favs-box"' in page and b"/static/maps-art.js" in page


def test_map_variants_and_assault_names():
    import maps as mp
    assert mp.base_map("Thunderhead Assault") == "Thunderhead"
    assert mp.base_map("Deadlock Sentry Defense") == "Deadlock"
    assert mp.base_map("Breaker") == "Breaker"
    assert mp.game_names("Fortitude Assault", "Minigame", "MINIGAME", "Big Team Battle",
                         "Assault:Multi-Bomb BTB") == ("Fortitude", "Assault: Multibomb")
    assert mp.game_names("Highpower Sentry Defense", "Minigame", "MINIGAME", "Big Team Battle",
                         "BTB:Sentry Defense") == ("Highpower", "Minigame")
    assert mp.team_size("Big Team Battle", "Assault:Multi-Bomb BTB", category="MINIGAME") == "12v12"
    assert mp.team_size("Big Team Battle", "BTB:Sentry Defense", category="MINIGAME") == "other"
    import datetime as dt
    d1, d2 = dt.date(2026, 6, 1), dt.date(2026, 6, 2)
    n = mp.nights_by_name([
        ("Thunderhead", "Slayer", "SLAYER", "Big Team Battle", None, d1),
        ("Thunderhead Assault", "Minigame", "MINIGAME", "Big Team Battle", "Assault:Multi-Bomb BTB", d2)])
    assert n[("map", "Thunderhead")] == 2 and n[("mode", "Assault: Multibomb")] == 1


def test_build_merges_assault_map_into_base():
    import maps as mp
    rows = {"games": [
        ("Thunderhead", "Slayer", "SLAYER", "Big Team Battle", None, 12, 2, True,
         10, 6, 4, 0, 3, None, None, 600),
        ("Thunderhead Assault", "Minigame", "MINIGAME", "Big Team Battle", "Assault:Multi-Bomb BTB",
         12, 2, True, 5, 4, 1, 0, 2, None, None, 300)],
        "trees": [], "media": []}
    out = mp.build(rows)
    names = [m["name"] for m in out["maps"]]
    assert names == ["Thunderhead"]
    th = out["maps"][0]
    assert th["games"] == 15 and th["sizes"]["12v12"]["games"] == 15
    assert {m["name"] for m in out["modes"]} == {"Slayer", "Assault: Multibomb"}


def test_stored_mode_names_assault():
    import ingest
    import records_updater as ru
    assert ingest.stored_mode("MINIGAME", "Assault:Multi-Bomb BTB", "Big Team Battle") == "Assault: Multibomb"
    assert ingest.stored_mode("MINIGAME", "BTB:Sentry Defense", "Big Team Battle") == "Minigame"
    assert ingest.stored_mode("MINIGAME", "Assault:One Bomb Squad Ranked", "Ranked Squad Battle") == "Minigame"
    assert ingest.stored_mode("CTF", "Assault:Multi-Bomb BTB", "") == "Capture the Flag"
    assert ru.clean_map_name("Deadlock Sentry Defense") == "Deadlock"


def test_migration_021_renames_stored_games(database):
    import os
    import uuid
    import migrate
    rows = [("Thunderhead Assault", "Minigame", "MINIGAME", "Assault:Multi-Bomb BTB", "Big Team Battle"),
            ("Deadlock Sentry Defense", "Minigame", "MINIGAME", "BTB:Sentry Defense", "Big Team Battle"),
            ("Refuge", "Minigame", "MINIGAME", "Assault:One Bomb Squad Ranked", "Ranked Squad Battle"),
            ("Gyre", "Minigame", "MINIGAME", "Assault:Neutral Bomb Squad", "Squad Battle"),
            ("Breaker", "Capture the Flag", "CTF", None, "Big Team Battle")]
    ids = [uuid.uuid4() for _ in rows]
    with database.connection() as conn:
        conn.execute("INSERT INTO game_nights (night_date, games) VALUES (current_date, 5)")
        for mid, (m, mode, cat, var, pl) in zip(ids, rows):
            conn.execute("INSERT INTO matches (match_id, start_time, map_name, mode, mode_category, "
                         "variant_name, playlist_name) VALUES (%s, now(), %s, %s, %s, %s, %s)",
                         (mid, m, mode, cat, var, pl))
            conn.execute("INSERT INTO night_games (night_date, match_id, start_time, team_id, map, "
                         "mode, outcome) VALUES (current_date, %s, now(), 0, %s, %s, 'win')",
                         (mid, m, mode))
        conn.execute(open(os.path.join(migrate.MIGRATIONS_DIR, "021_assault_names.sql")).read())
        got = {str(r[0]): r[1:] for r in conn.execute(
            "SELECT m.match_id, m.map_name, m.mode, ng.map, ng.mode FROM matches m "
            "JOIN night_games ng ON ng.match_id = m.match_id").fetchall()}
    assert [got[str(i)] for i in ids] == [
        ("Thunderhead", "Assault: Multibomb", "Thunderhead", "Assault: Multibomb"),
        ("Deadlock", "Minigame", "Deadlock", "Minigame"),
        ("Refuge", "Minigame", "Refuge", "Minigame"),
        ("Gyre", "Assault: Neutral Bomb", "Gyre", "Assault: Neutral Bomb"),
        ("Breaker", "Capture the Flag", "Breaker", "Capture the Flag")]
