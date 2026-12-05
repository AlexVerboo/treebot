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


ROWS = {
    "games": [
        ("Live Fire", "Slayer", "SLAYER", 10, 7, 3, 0, 4, dt.date(2026, 10, 1), dt.date(2026, 11, 27), 6000),
        ("Live Fire", "Capture the Flag", "CTF", 4, 1, 2, 1, 2, dt.date(2026, 10, 5), dt.date(2026, 11, 20), 4000),
        ("Aquarius", "Slayer", "SLAYER", 2, 2, 0, 0, 1, dt.date(2026, 11, 3), dt.date(2026, 11, 3), 1200),
    ],
    "trees": [
        ("Live Fire", "Slayer", "Alpha", "pic-a", 10, 7, 150, 100, 40),
        ("Live Fire", "Capture the Flag", "Alpha", "pic-a", 4, 1, 40, 50, 10),
        ("Live Fire", "Slayer", "Bravo", "", 3, 2, 60, 20, 5),
        ("Aquarius", "Slayer", "Bravo", "", 2, 2, 30, 10, 2),
    ],
    "media": [("Live Fire", 7), ("Live Fire", 8)],
}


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
    assert data["totals"] == {"maps": 2, "modes": 2, "games": 16, "with_art": 1}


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
    run(ingest.run(halo, MEMBERS, days=30, refresh_wanted=False))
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
