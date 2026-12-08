import calendar_page
import home
import sitecache


def test_apply_raises_ttls_but_never_lowers(monkeypatch):
    monkeypatch.setattr(home, "CACHE_TTL", 120)
    monkeypatch.setattr(calendar_page, "CACHE_TTL", 99999)
    monkeypatch.setenv("SITE_CACHE_TTL", "3600")
    sitecache.apply()
    assert home.CACHE_TTL == 3600 and calendar_page.CACHE_TTL == 99999


def test_apply_off_keeps_module_ttls(monkeypatch):
    monkeypatch.setattr(home, "CACHE_TTL", 120)
    monkeypatch.setenv("SITE_CACHE_TTL", "0")
    sitecache.apply()
    assert home.CACHE_TTL == 120


def test_due_skips_health_static_and_waits_between_checks(monkeypatch):
    monkeypatch.setattr(sitecache.db, "enabled", lambda: True)
    monkeypatch.setenv("SITE_CACHE_CHECK", "300")
    sitecache.reset()
    assert not sitecache.due("/health", now=1000)
    assert not sitecache.due("/static/logo.png", now=1000)
    assert sitecache.due("/calendar", now=1000)
    assert not sitecache.due("/calendar", now=1001)          # one check at a time
    sitecache._state["running"] = False
    assert not sitecache.due("/calendar", now=1200)          # too soon
    assert sitecache.due("/calendar", now=1301)
    sitecache.reset()


def test_due_without_database(monkeypatch):
    monkeypatch.setattr(sitecache.db, "enabled", lambda: False)
    sitecache.reset()
    assert not sitecache.due("/calendar", now=1000)


def test_check_clears_caches_only_when_data_changed(monkeypatch):
    versions = iter([5, 5, 7])
    monkeypatch.setattr(sitecache, "data_version", lambda: next(versions))
    cleared = []
    monkeypatch.setattr(sitecache, "clear_all", lambda: cleared.append(1))
    sitecache.reset()
    assert sitecache.check() is False and cleared == []      # first read only remembers
    assert sitecache.check() is False and cleared == []
    assert sitecache.check() is True and cleared == [1]
    sitecache.reset()


def test_check_never_raises(monkeypatch):
    monkeypatch.setattr(sitecache, "data_version",
                        lambda: (_ for _ in ()).throw(RuntimeError("neon down")))
    sitecache.reset()
    assert sitecache.check() is False


def test_data_version_moves_with_writes(database):
    before = sitecache.data_version()
    database.sync_players({"2533274800000001": "Someone"})
    import time
    for _ in range(50):                                      # stats are flushed asynchronously
        if sitecache.data_version() != before:
            break
        time.sleep(0.1)
    assert sitecache.data_version() != before


def test_clear_all_empties_page_caches():
    home._cache["x"] = (0, 1)
    calendar_page._cache["y"] = (0, 1)
    sitecache.clear_all()
    assert not home._cache and not calendar_page._cache
