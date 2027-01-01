import datetime as dt

import pytest

import app as bot
import site_hours


def at(hour, minute=0):
    return dt.datetime(2027, 1, 5, hour, minute, tzinfo=site_hours.CDMX)


@pytest.fixture
def closed(monkeypatch):
    """The site with a database, outside opening hours; nothing may reach the database."""
    ran = []
    monkeypatch.setattr(bot.db, "enabled", lambda: True)
    monkeypatch.setattr(bot.db, "connection", lambda *a, **k: ran.append("db") or 1 / 0)
    monkeypatch.setattr(bot.site_hours, "is_open", lambda now=None: False)
    monkeypatch.setattr(bot.sitecache, "run_check", lambda: ran.append("check"))
    monkeypatch.setattr(bot.scheduler, "maybe_run_all", lambda: None)
    monkeypatch.setenv("SITE_HOURS", "18-03")
    monkeypatch.setattr(bot.still, "due", lambda now=None: False)
    bot.sitecache.reset()
    bot.still.reset()
    yield ran
    bot.still.reset()
    bot.sitecache.reset()


def test_window_past_midnight(monkeypatch):
    monkeypatch.setenv("SITE_HOURS", "18-03")
    assert [site_hours.is_open(at(h)) for h in (17, 18, 23, 0, 2, 3, 9)] == \
        [False, True, True, True, True, False, False]
    assert site_hours.label() == "6 pm - 3 am"
    assert site_hours.seconds_to_open(at(17)) == 3600
    assert site_hours.seconds_to_open(at(4)) == 14 * 3600


def test_same_day_window_off_and_bad_values(monkeypatch):
    monkeypatch.setenv("SITE_HOURS", "9-17")
    assert site_hours.is_open(at(9)) and not site_hours.is_open(at(17))
    monkeypatch.setenv("SITE_HOURS", "off")
    assert site_hours.is_open(at(9))
    monkeypatch.setenv("SITE_HOURS", "nonsense")
    assert site_hours.hours() == (18, 3)


@pytest.mark.parametrize("path", ["/", "/night/2026-11-27", "/player/Hidan%20MX", "/calendar?month=2026-11"])
def test_closed_pages_do_not_touch_the_database(closed, path):
    r = bot.app.test_client().get(path)
    assert r.status_code == 503 and int(r.headers["Retry-After"]) > 0
    assert b"Wake the site" in r.data and b"6 pm - 3 am" in r.data
    bot._side_executor.submit(lambda: None).result()
    assert closed == []


def test_closed_api_answers_json(closed):
    r = bot.app.test_client().get("/api/home")
    assert r.status_code == 503 and r.get_json()["asleep"] is True


@pytest.mark.parametrize("path", ["/health", "/robots.txt", "/faq", "/privacy", "/static/logo.png"])
def test_light_pages_never_close(closed, path):
    assert bot.app.test_client().get(path).status_code == 200


def test_groupme_works_while_closed(closed, monkeypatch):
    monkeypatch.setattr(bot, "WEBHOOK_TOKEN", "")
    monkeypatch.setattr(bot, "_handle_safely", lambda data: None)
    assert bot.app.test_client().post("/", json={"text": "bot?", "name": "x"}).status_code == 200
    bot._side_executor.submit(lambda: None).result()
    assert closed == []


def test_wake_button_opens_the_site_for_that_browser(closed, monkeypatch):
    monkeypatch.setattr(bot, "members_data", lambda: {"members": []})
    monkeypatch.setattr(bot.sitecache, "due", lambda path, now=None: False)
    c = bot.app.test_client()
    assert c.get("/api/members").status_code == 503
    r = c.post("/wake", data={"next": "/api/members"})
    assert r.status_code == 303 and r.headers["Location"] == "/api/members"
    assert c.get("/api/members").status_code == 200
    assert bot.app.test_client().get("/api/members").status_code == 503


def test_wake_never_redirects_elsewhere():
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "", None, "/a\r\nb"):
        assert site_hours.safe_next(bad) == "/"
    assert site_hours.safe_next("/night/2026-11-27?x=1") == "/night/2026-11-27?x=1"


def test_logged_in_trees_are_always_let_in():
    assert not site_hours.asleep("GET", "/", False, True, at(9))


def test_without_database_the_site_never_closes(monkeypatch):
    monkeypatch.setattr(bot.db, "enabled", lambda: False)
    monkeypatch.setenv("SITE_HOURS", "18-03")
    with bot.app.test_request_context("/"):
        assert bot._asleep() is False
