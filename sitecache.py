"""
Site caches that last until the data changes (saves Neon network transfer).

Why: Neon's Free plan allows 5 GB of network transfer a month. Every page module keeps its
answer in memory for a few minutes (CACHE_TTL), so a page visited every few minutes was read
again from Neon each time, even though the tables only change after an ingestion, an upload
or a snapshot rebuild. In December 2026 the project used up the 5 GB in 8 days.

What this does:
  - apply(): raises every page module's cache to SITE_CACHE_TTL (default 6 hours).
  - maybe_check(): at most every SITE_CACHE_CHECK seconds (default 900), and only when a page
    is requested (never on /health or static files, so the uptime monitor does not wake Neon),
    reads one tiny number from Neon: how many rows the data tables have had inserted, updated
    or deleted (pg_stat_user_tables). When it changed since the last check, every page cache is
    cleared, so new games, clips and snapshots show up within a few minutes as before.
The check returns a single row (a few bytes), instead of the pages' full queries.

Environment (Render): SITE_CACHE_TTL (seconds, default 21600; 0 keeps each module's own TTL),
SITE_CACHE_CHECK (seconds, default 900; more than Neon's 5-minute sleep, so the check alone does
not keep the database awake).
"""

import os
import threading
import time

import db

# Tables written by the site itself on normal browsing (logins, logs): their writes must not
# clear the caches.
IGNORED_TABLES = ("portal_logins", "media_log", "coach_cache", "history_queue", "history_scan",
                  "h5_scan", "ingest_runs", "job_health", "groupme_media", "schema_migrations")

# (module name, name of its TTL constant, name of its clear function)
MODULES = (
    ("home", "CACHE_TTL", "clear_cache"),
    ("calendar_page", "CACHE_TTL", "clear_cache"),
    ("search", "CACHE_TTL", "clear_cache"),
    ("player_page", "CACHE_TTL", "clear_cache"),
    ("roots", "CACHE_TTL", "clear_cache"),
    ("roots_h5", "CACHE_TTL", "clear_cache"),
    ("maps", "CACHE_TTL", "clear_cache"),
    ("most_wanted", "CACHE_TTL", "clear_cache"),
    ("halo5", "CACHE_TTL", "clear_cache"),
    ("mcc_site", "CACHE_TTL", "clear_cache"),
    ("clips", "CACHE_TTL", "clear_cache"),
    ("shenanigans", "CACHE_TTL", "clear_cache"),
    ("wrapped", "CACHE_SECONDS", "clear_cache"),
)

_state = {"checked": 0.0, "version": None, "running": False}
_lock = threading.Lock()


def _log(msg):
    print(msg, flush=True)


def ttl():
    try:
        return max(0, int(os.getenv("SITE_CACHE_TTL", "21600")))
    except ValueError:
        return 21600


def check_every():
    try:
        return max(30, int(os.getenv("SITE_CACHE_CHECK", "900")))
    except ValueError:
        return 900


def _modules():
    import importlib
    for name, ttl_attr, clear_attr in MODULES:
        try:
            yield importlib.import_module(name), ttl_attr, clear_attr
        except Exception as e:            # a module that fails to import keeps working as before
            _log(f"sitecache: {name} unavailable ({type(e).__name__})")


def apply():
    """Raise every page cache to ttl(). Called once when the web app starts."""
    long_ttl = ttl()
    if not long_ttl:
        return
    for mod, ttl_attr, _clear in _modules():
        if getattr(mod, ttl_attr, 0) < long_ttl:
            setattr(mod, ttl_attr, long_ttl)


def clear_all(keep=()):
    """keep: names of modules whose cache stays."""
    for mod, _ttl, clear_attr in _modules():
        if mod.__name__ in keep:
            continue
        fn = getattr(mod, clear_attr, None)
        if fn:
            try:
                fn()
            except Exception as e:
                _log(f"sitecache: {mod.__name__}.{clear_attr} failed: {e!r}")


def data_version():
    """One number that changes whenever a data table is written (a few bytes from Neon)."""
    with db.connection() as conn:
        row = conn.execute(
            "SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0)::bigint "
            "FROM pg_stat_user_tables WHERE relname <> ALL(%s)",
            (list(IGNORED_TABLES),)).fetchone()
    return int(row[0]) if row else 0


def check(now=None):
    """Clears every page cache if the data changed since the last check. Never raises."""
    now = now or time.time()
    try:
        version = data_version()
    except Exception as e:
        _log(f"sitecache: version check failed: {e!r}")
        return False
    with _lock:
        previous = _state["version"]
        _state["version"] = version
        _state["checked"] = now
    if previous is not None and version != previous:
        clear_all()
        return True
    return False


def due(path, now=None):
    """Is a check due for a request to `path`? Marks it as started so only one runs."""
    if not ttl() or not db.enabled():
        return False
    if path in ("/health", "/favicon.ico", "/manifest.webmanifest", "/sw.js") or \
            path.startswith("/static/"):
        return False
    now = now or time.time()
    with _lock:
        if _state["running"] or now - _state["checked"] < check_every():
            return False
        _state["running"] = True
        _state["checked"] = now
    return True


def run_check():
    try:
        check()
    finally:
        with _lock:
            _state["running"] = False


def reset():
    with _lock:
        _state.update(checked=0.0, version=None, running=False)
