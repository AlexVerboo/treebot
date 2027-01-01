import datetime as dt
import gzip

import pytest

import app as bot
import site_hours
import still


@pytest.fixture
def store(monkeypatch):
    """A fake R2 bucket; copies start empty."""
    objects = {}
    monkeypatch.setattr(still.r2, "configured", lambda: True)
    monkeypatch.setattr(still.r2, "get", lambda key: objects.get(key))
    monkeypatch.setattr(still.r2, "put",
                        lambda key, data, ctype="", attempts=3: objects.__setitem__(key, (data, ctype)))
    monkeypatch.setenv("SITE_HOURS", "18-03")
    still.reset()
    yield objects
    still.reset()


@pytest.fixture
def closed(store, monkeypatch):
    """A closed site whose database must not be touched."""
    monkeypatch.setattr(bot.db, "enabled", lambda: True)
    monkeypatch.setattr(bot.db, "connection", lambda *a, **k: pytest.fail("touched the database"))
    monkeypatch.setattr(bot.site_hours, "is_open", lambda now=None: False)
    monkeypatch.setattr(bot.scheduler, "maybe_run_all", lambda: None)
    monkeypatch.setattr(bot.still, "due", lambda now=None: False)
    return bot.app.test_client()


@pytest.fixture
def site(monkeypatch):
    """What make() reads from the database."""
    import calendar_page
    import sitecache
    monkeypatch.setattr(sitecache, "data_version", lambda: 1)
    monkeypatch.setattr(bot.db, "active_players", lambda: [(1, "Hidan MX")])
    monkeypatch.setattr(calendar_page, "calendar_data", lambda args: (
        {"days": [{"date": f"{args['month']}-{d:02d}", "games": 3} for d in range(1, 6)]
         + [{"date": f"{args['month']}-07", "games": 0, "mcc": 2}]}, 200))


def fake_get(seen, text="v1"):
    def get(path):
        seen.append(path)
        if "/img/" in path:
            return 200, b"PNG", "image/webp"
        return 200, f'<body>{path} {text} <img src="/maps/img/live%20fire.webp?v=3">'.encode(), "text/html"
    return get


def test_page_key():
    assert still.page_key("/Player/Hidan MX", "utm_source=x&source=app") == "/player/hidan mx"
    assert still.page_key("/calendar", "month=2026-11") == "/calendar?month=2026-11"


def test_last_closing(monkeypatch):
    monkeypatch.setenv("SITE_HOURS", "18-03")
    at = lambda d, h: dt.datetime(2027, 1, d, h, 5, tzinfo=site_hours.CDMX)
    three = dt.datetime(2027, 1, 5, 3, tzinfo=site_hours.CDMX).timestamp()
    assert still.last_closing(at(5, 3)) == three and still.last_closing(at(5, 17)) == three
    assert still.last_closing(at(5, 20)) is None


def test_make_then_show_after_a_restart(store, site, closed):
    seen = []
    assert still.make(fake_get(seen), pause=0) > 20
    assert "/player/Hidan%20MX" in seen and any(p.startswith("/mcc/night/") for p in seen)
    still.reset()                                            # the instance restarted
    r = closed.get("/player/Hidan%20MX?source=app")
    assert r.status_code == 200 and b"Saved copy" in r.data and b"Wake the site" in r.data
    assert closed.get("/player/hidan%20mx").status_code == 200
    img = closed.get("/maps/img/live%20fire.webp?v=3")
    assert img.status_code == 200 and img.data == b"PNG"


def test_no_copy_shows_the_asleep_page_and_search_says_so(closed):
    assert closed.get("/night/2022-01-01").status_code == 503
    r = closed.get("/api/search?q=hidan")
    assert r.status_code == 503 and "wake the site" in r.get_json()["error"]
    assert closed.get("/maps/img/x.webp").status_code == 404


def test_old_nights_are_copied_once(store, site, monkeypatch):
    monkeypatch.setattr(still, "last_closing", lambda now=None: None)
    first, second = [], []
    still.make(fake_get(first), pause=0)
    still.make(fake_get(second), pause=0)
    nights = lambda seen: [p for p in seen if p.startswith(("/night/", "/mcc/night/"))]
    assert len(nights(first)) == 12 and len(nights(second)) == still.RECENT_NIGHTS
    assert not any("/img/" in p for p in second)


def test_failures_keep_the_previous_copy(store, site, monkeypatch):
    monkeypatch.setattr(still, "last_closing", lambda now=None: None)
    still.make(fake_get([]), pause=0)
    still.make(lambda path: (503, b"<body>broken", "text/html"), pause=0)
    assert " v1 " in still.page("/", "", "/")
    import sitecache
    monkeypatch.setattr(sitecache, "data_version", lambda: 1 / 0)
    assert still.make(fake_get([], "v2"), pause=0) == 0
    assert " v1 " in still.page("/", "", "/") and not still._state["running"]


def test_due_once_per_closing(store, monkeypatch):
    monkeypatch.setattr(still.db, "enabled", lambda: True)
    night = dt.datetime(2027, 1, 5, 3, 5, tzinfo=site_hours.CDMX)
    assert still.due(night) and not still.due(night)         # one at a time
    still._state.update(running=False, tried=0.0, made=night.timestamp())
    assert not still.due(night)
    assert still.due(night + dt.timedelta(days=1))
    still._state.update(running=False, tried=0.0, made=0.0)
    assert not still.due(night.replace(hour=20))             # open


def test_memory_limit_drops_old_nights_only(store, monkeypatch):
    monkeypatch.setattr(still, "MAX_BYTES", 400)
    import random
    noise = lambda: bytes(random.randrange(256) for _ in range(150))
    for key in ("/", "/night/a", "/night/b", "/night/c"):
        still._keep(key, noise())
    assert "/" in still._pages and "/night/a" not in still._pages and "/night/c" in still._pages


def test_nights_seen_while_open_are_kept(store):
    still.note("/night/2022-01-01", "", b"<body>old night")
    still.note("/player/x", "", b"<body>no")
    assert list(still._pages) == ["/night/2022-01-01"]


def test_strip_escapes_the_address(store):
    still._keep("/", b"<body>x")
    assert '"><script>' not in still.page("/", "", '/?a="><script>')


def test_real_pages_through_the_whole_path(database, store, monkeypatch):
    """The real app, a real (empty) database: copies are made, then shown without it."""
    monkeypatch.setattr(bot.scheduler, "maybe_run_all", lambda: None)
    monkeypatch.setattr(bot, "site_data", lambda: {"records": {}})
    monkeypatch.setattr(bot.site_hours, "is_open", lambda now=None: False)
    database.sync_players({"2533274800000001": "Hidan MX"})
    assert still.make(bot._still_get, pause=0) >= 5
    monkeypatch.setattr(bot.db, "connection", lambda *a, **k: pytest.fail("touched the database"))
    monkeypatch.setattr(bot.still, "due", lambda now=None: False)
    r = bot.app.test_client().get("/")
    assert r.status_code == 200 and b"Saved copy" in r.data
    assert b"Saved copy" not in gzip.decompress(still._pages["/"]["gz"])
