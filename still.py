"""
Still copies: what the site shows outside its opening hours (site_hours.py), without the database.

Every page template carries its data inside the HTML, so a saved page works on its own. Once the
site closes, the first uptime ping makes the copies (the database is still awake from the 02:47
ingestion): the front pages, every Tree's page and Wrapped, the calendar (this month, last month
and the year) and those two months' nights. Older nights opened while the site is open are kept
too (note()). Pages that fail keep their previous copy.

Copies live in memory (compressed) and, when R2 is configured, in one private object
(still/pages.json.gz) so they survive a restart or a deploy. The pictures they use that are stored
in Neon (maps, Halo 5) are copied to R2 once.

A page with no copy, or a search or a filter, still needs "Wake the site".
"""

import base64
import datetime as dt
import gzip
import json
import re
import threading
import time
from urllib.parse import parse_qsl, quote, urlencode

import db
import r2
import site_hours

KEY = "still/pages.json.gz"
IMG_PREFIX = "still/img/"
MAX_BYTES = 16 * 1024 * 1024       # compressed pages kept in memory
RETRY_AFTER = 1800                 # seconds before trying again after a failure
RECENT_NIGHTS = 3                  # these are copied again every day; older nights do not change

FRONT = ("/", "/members", "/calendar", "/most-wanted", "/blacklist", "/wingmen", "/roots",
         "/shenanigans", "/media", "/halo5", "/mcc", "/maps", "/modes", "/records", "/roles",
         "/wrapped")
NIGHTS = ("/night/", "/mcc/night/", "/roots/h5/")
IMG_RE = re.compile(r"/(?:maps|halo5)/img/[\w%.~/-]+\.(?:webp|png)(?:\?v=\w+)?")
IGNORED_ARGS = ("source", "fbclid", "gclid")     # they do not change the page

_pages = {}          # key -> {"at": epoch, "gz": bytes}, oldest first
_images = {}         # path -> {"key": R2 key, "v": the address it was copied from}
_state = {"made": 0.0, "loaded": False, "tried": 0.0, "running": False}
_lock = threading.RLock()


def _log(msg):
    print(msg, flush=True)


def page_key(path, query=""):
    args = [(k, v) for k, v in parse_qsl(query or "")
            if k not in IGNORED_ARGS and not k.startswith("utm_")]
    return path.lower() + ("?" + urlencode(sorted(args)) if args else "")


def _keep(key, html, at=None):
    data = html if isinstance(html, bytes) else html.encode()
    with _lock:
        _pages.pop(key, None)
        _pages[key] = {"at": at or time.time(), "gz": gzip.compress(data, 6)}
        used = sum(len(p["gz"]) for p in _pages.values())
        for old in [k for k in _pages if k.startswith(NIGHTS)]:      # oldest nights go first
            if used <= MAX_BYTES:
                break
            used -= len(_pages.pop(old)["gz"])


def note(path, query, html):
    """A night page opened while the site is open: keep it (once; recent ones are renewed daily)."""
    key = page_key(path, query)
    if path.startswith(NIGHTS) and "?" not in key and key not in _pages:
        _keep(key, html)


# ==============================
# R2: one object with every page
# ==============================
def _load():
    """Reads the saved copies once after a start. Newer pages already in memory win."""
    with _lock:
        if _state["loaded"]:
            return
        if not r2.configured():
            _state["loaded"] = True
            return
        if time.time() - _state.get("load_tried", 0) < 60:
            return
        _state["load_tried"] = time.time()
        try:
            got = r2.get(KEY)
        except Exception as e:
            _log(f"still: could not read the copies: {e!r}")
            return
        _state["loaded"] = True
        if got is None:
            return
        try:
            saved = json.loads(gzip.decompress(got[0]))
            for key, p in saved["pages"].items():
                _pages.setdefault(key, {"at": p["at"], "gz": base64.b64decode(p["gz"])})
            for path, img in saved.get("images", {}).items():
                _images.setdefault(path, img)
            _state["made"] = max(_state["made"], saved["made"])
        except Exception as e:
            _log(f"still: the saved copies cannot be read: {e!r}")


def _save():
    if not r2.configured():
        return
    with _lock:
        body = {"made": _state["made"], "images": dict(_images),
                "pages": {k: {"at": p["at"], "gz": base64.b64encode(p["gz"]).decode()}
                          for k, p in _pages.items()}}
    r2.put(KEY, gzip.compress(json.dumps(body).encode(), 1), "application/gzip")


# ==============================
# Showing a copy
# ==============================
STRIP = """<style>
.still-note{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:6px 14px;padding:8px 16px;
background:#131e33;border-bottom:1px solid #24324f;color:#e6ecf5;font:14px/1.4 "IBM Plex Sans","Segoe UI",system-ui,sans-serif;position:relative;z-index:30}
.still-note form{margin:0}
.still-note button{font:700 14px "Chakra Petch","Segoe UI",system-ui,sans-serif;min-height:36px;padding:4px 16px;border:0;
border-radius:99px;background:#5fd08a;color:#0c1424;cursor:pointer}
.still-note button:focus-visible{outline:3px solid #f0b94a;outline-offset:2px}
</style><div class="still-note" role="note"><span>Saved copy · %s</span>
<form method="post" action="/wake"><input type="hidden" name="next" value="%s"><button type="submit">Wake the site</button></form></div>"""


def _when(epoch):
    at = dt.datetime.fromtimestamp(epoch, site_hours.CDMX)
    return f"{at:%b} {at.day}, {at.hour % 12 or 12}:{at:%M} {'am' if at.hour < 12 else 'pm'}"


def page(path, query, target):
    """The saved HTML with the "Saved copy" strip, or None. Never touches the database."""
    _load()
    with _lock:
        saved = _pages.get(page_key(path, query))
    if not saved:
        return None
    from markupsafe import escape
    html = gzip.decompress(saved["gz"]).decode()
    strip = STRIP % (_when(saved["at"]), escape(target))
    return html.replace("<body>", "<body>" + strip, 1)


def image(path):
    """(bytes, content type) of a picture copied to R2, or None. Never touches the database."""
    _load()
    with _lock:
        img = _images.get(path)
    if not img:
        return None
    try:
        return r2.get(img["key"])
    except Exception as e:
        _log(f"still: picture {path} failed: {e!r}")
        return None


# ==============================
# Making the copies
# ==============================
def last_closing(now=None):
    """Epoch of the last time the site closed, or None when it is open now (or never closes)."""
    window = site_hours.hours()
    if window is None or site_hours.is_open(now):
        return None
    local = (now or dt.datetime.now(dt.timezone.utc)).astimezone(site_hours.CDMX)
    closing = local.replace(hour=window[1], minute=0, second=0, microsecond=0)
    if closing > local:
        closing -= dt.timedelta(days=1)
    return closing.timestamp()


def due(now=None):
    """Is it time to make the copies? Marks them as started, so only one runs."""
    closed_at = last_closing(now) if db.enabled() else None
    if closed_at is None or _state["made"] >= closed_at:
        return False
    with _lock:
        if _state["running"] or time.time() - _state["tried"] < RETRY_AFTER:
            return False
        _state.update(running=True, tried=time.time())
    return True


def _night_paths(months):
    """Every night of those months' calendar data, newest first."""
    out = []
    for data in months:
        for d in (data or {}).get("days", []):
            if d.get("games"):
                out.append((d["date"], f"/night/{d['date']}"))
            elif d.get("mcc"):
                out.append((d["date"], f"/mcc/night/{d['date']}"))
            elif d.get("h5"):
                out.append((d["date"], f"/roots/h5/{d['date']}"))
    return [path for _, path in sorted(out, reverse=True)]


def _copy_images(client_get):
    """Pictures in the copies that are not in R2 yet."""
    if not r2.configured():
        return 0
    with _lock:
        pages = [p["gz"] for p in _pages.values()]
    found = set()
    for gz in pages:
        found.update(IMG_RE.findall(gzip.decompress(gz).decode()))
    n = 0
    for address in sorted(found):
        from urllib.parse import unquote
        path = unquote(address.split("?")[0])
        if (_images.get(path) or {}).get("v") == address:
            continue
        status, body, ctype = client_get(address)
        if status != 200:
            continue
        key = IMG_PREFIX + quote(address.strip("/"), safe="").replace("%", "_")
        try:
            r2.put(key, body, ctype)
        except Exception as e:
            _log(f"still: could not copy {address}: {e!r}")
            continue
        with _lock:
            _images[path] = {"key": key, "v": address}
        n += 1
    return n


def make(client_get, pause=0.2):
    """Makes the copies. client_get(path) -> (status, bytes, content type), already past the
    opening hours. Returns how many pages were copied; 0 when the database does not answer."""
    import calendar_page
    import sitecache
    started = time.time()
    try:
        _load()
        closed_at = last_closing()
        if closed_at is not None and _state["made"] >= closed_at:
            return 0                              # a restart: today's copies were in R2
        sitecache.data_version()                  # the database answers, or nothing is replaced
        sitecache.clear_all()
        today = dt.datetime.now(site_hours.CDMX).date()
        this = f"{today:%Y-%m}"
        prev = f"{today.replace(day=1) - dt.timedelta(days=1):%Y-%m}"
        paths = list(FRONT) + [f"/calendar?month={this}", f"/calendar?month={prev}",
                               f"/calendar?year={today.year}", f"/calendar?year={today.year - 1}"]
        for _xuid, gamertag in db.active_players():
            paths += [f"/player/{quote(gamertag)}", f"/wrapped/{quote(gamertag)}"]
        nights = _night_paths(calendar_page.calendar_data({"month": m})[0] for m in (this, prev))
        paths += [p for i, p in enumerate(nights)
                  if i < RECENT_NIGHTS or page_key(p) not in _pages]
        done = 0
        for path in paths:
            try:
                status, body, ctype = client_get(path)
            except Exception as e:
                _log(f"still: {path} failed: {e!r}")
                continue
            if status == 200 and ctype.startswith("text/html"):
                from urllib.parse import unquote
                name, _, query = path.partition("?")
                _keep(page_key(unquote(name), query), body)
                done += 1
            time.sleep(pause)
        images = _copy_images(client_get)
        with _lock:
            _state["made"] = time.time()
        _save()
        _log(f"still: {done} of {len(paths)} pages and {images} new pictures copied in "
             f"{time.time() - started:.0f} s")
        return done
    except Exception as e:
        _log(f"still: copies not made: {e!r}")
        return 0
    finally:
        with _lock:
            _state["running"] = False


def reset():
    """Only for tests."""
    with _lock:
        _pages.clear()
        _images.clear()
        _state.clear()
        _state.update(made=0.0, loaded=False, tried=0.0, running=False)
