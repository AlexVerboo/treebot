"""
Saved copies of the pages: visitors read these, not the database.

Every page template carries its data inside the HTML, so a saved page works on its own. The data
only changes when a job or an upload writes it, so the copies are renewed then ("publish on
write") and page visits cost the database nothing:
  - every GitHub job that writes ends with publish.py, which asks for new copies (POST /publish);
  - uploads and edits made through the bot or /manage ask for them too (ask());
  - once a day, right after the site closes (site_hours.py), and after a deploy.
After a job only what a new night changes is renewed (front pages, this month, the last nights and
the Trees who played them); the daily renewal does everything.
If nothing changed since the last time, one tiny query says so and the copies stay.

Copied: the front pages, every Tree's page and Wrapped, the calendar (this month, last month, this
year and last year) and those two months' nights. Older nights are kept when somebody opens them
(note()). Pages that fail keep their previous copy.

Live, with the database: pages with no copy, search and calendar filters, anyone logged in to
/manage, and whoever pressed "Wake the site". Outside opening hours those need the button.

Copies live in memory (compressed) and, when R2 is configured, in one private object
(still/pages.json.gz) so they survive a restart or a deploy. The pictures they use that are stored
in Neon (maps, Halo 5) are copied to R2 once.

CDN: copies go out with EDGE_CACHE, so Cloudflare may keep them (docs/cdn.md).
"""

import base64
import datetime as dt
import gzip
import json
import os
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
RECENT_NIGHTS = 3                  # nights renewed after a job (all of both months once a day)
ASK_WAIT = 90                      # seconds after the last write, so several edits make one copy
MAX_AGE = 30 * 3600                # while open, an older copy means something is broken: go live
MAX_AGE_NIGHT = 7 * 24 * 3600      # the same for a night
# Browsers always ask; Cloudflare keeps a copy 10 minutes and may show it while it gets a new one
EDGE_CACHE = "public, max-age=0, s-maxage=600, stale-while-revalidate=3600"

FRONT = ("/", "/members", "/calendar", "/most-wanted", "/blacklist", "/wingmen", "/roots",
         "/shenanigans", "/media", "/halo5", "/mcc", "/maps", "/modes", "/records", "/roles",
         "/wrapped")
# Long history that one more night barely changes, and the most expensive to read: renewed once a
# day (after closing) and after a deploy, not after every job
DAILY = ("/blacklist", "/roots", "/halo5", "/mcc", "/maps", "/modes", "/wrapped")
DAILY_CACHES = ("maps", "roots", "roots_h5", "halo5", "mcc_site", "wrapped")
NIGHTS = ("/night/", "/mcc/night/", "/roots/h5/")
IMG_RE = re.compile(r"/(?:maps|halo5)/img/[\w%.~/-]+\.(?:webp|png)(?:\?v=\w+)?")
IGNORED_ARGS = ("source", "fbclid", "gclid")     # they do not change the page

_pages = {}          # key -> {"at": epoch, "gz": bytes}, oldest first
_images = {}         # path -> {"key": R2 key, "v": the address it was copied from}
_START = {"made": 0.0, "loaded": False, "tried": 0.0, "running": False, "asked": 0.0,
          "force": False, "gallery": False, "version": None, "build": ""}
_state = dict(_START)
_lock = threading.RLock()


def _log(msg):
    print(msg, flush=True)


def build():
    """The deployed version: new templates need new copies."""
    return (os.getenv("RENDER_GIT_COMMIT") or "").strip()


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
    """An older night somebody opened: keep it for the next visitor."""
    key = page_key(path, query)
    if path.startswith(NIGHTS) and "?" not in key:
        _keep(key, html)


def ask(force=False, gallery=False):
    """Something was written: renew the copies soon. force: even if the database did not change
    (the Google Sheet did). gallery: a clip of any night may have changed, so older nights are
    forgotten (they are kept again when somebody opens them)."""
    with _lock:
        _state["asked"] = time.time()
        _state["force"] = _state["force"] or bool(force)
        _state["gallery"] = _state["gallery"] or bool(gallery)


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
            if saved["made"] > _state["made"]:
                _state.update(made=saved["made"], version=saved.get("version"),
                              build=saved.get("build") or "")
        except Exception as e:
            _log(f"still: the saved copies cannot be read: {e!r}")


def _save():
    if not r2.configured():
        return
    with _lock:
        body = {"made": _state["made"], "version": _state["version"], "build": _state["build"],
                "images": dict(_images),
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


def page(path, query, target, is_open=False, now=None):
    """The saved HTML, or None. While the site is closed it says it is a saved copy and offers
    "Wake the site"; while open, only recent copies count. Never touches the database."""
    _load()
    with _lock:
        saved = _pages.get(page_key(path, query))
    if not saved:
        return None
    if is_open:
        age = (now or time.time()) - saved["at"]
        if age > (MAX_AGE_NIGHT if path.startswith(NIGHTS) else MAX_AGE):
            return None
        return gzip.decompress(saved["gz"]).decode()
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
    """Is it time to renew the copies? Marks them as started, so only one runs."""
    if not db.enabled() or site_hours.hours() is None:
        return False
    with _lock:
        if _state["running"]:
            return False
        if _state["asked"]:
            ready = time.time() - _state["asked"] >= ASK_WAIT
        else:
            closed_at = last_closing(now)
            daily = closed_at is not None and _state["made"] < closed_at
            ready = (daily or _state["build"] != build()) and \
                time.time() - _state["tried"] >= RETRY_AFTER
        if ready:
            _state.update(running=True, tried=time.time())
        return ready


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
    with _lock:
        asked, force, gallery = _state["asked"], _state["force"], _state["gallery"]
        _state.update(asked=0.0, force=False, gallery=False)
    try:
        _load()
        closed_at = last_closing()
        daily = closed_at is not None and _state["made"] < closed_at
        same_build = _state["build"] == build()
        if not (daily or asked) and same_build and _state["made"]:
            return 0                              # a restart: the copies in R2 are current
        version = sitecache.data_version()        # the database answers, or nothing is replaced
        if version == _state["version"] and same_build and not (daily or force):
            return 0
        full = daily or not same_build or not _pages
        sitecache.clear_all(keep=() if full else DAILY_CACHES)
        if gallery or not same_build:
            with _lock:                           # older nights: kept again when somebody opens them
                for key in [k for k in _pages if k.startswith(NIGHTS)]:
                    del _pages[key]
        today = dt.datetime.now(site_hours.CDMX).date()
        this = f"{today:%Y-%m}"
        prev = f"{today.replace(day=1) - dt.timedelta(days=1):%Y-%m}"
        paths = [p for p in FRONT if full or p not in DAILY] + [f"/calendar?month={this}"]
        if full:
            paths += [f"/calendar?month={prev}", f"/calendar?year={today.year}",
                      f"/calendar?year={today.year - 1}"]
        nights = _night_paths(calendar_page.calendar_data({"month": m})[0] for m in (this, prev))
        if not full and not gallery:
            nights = nights[:RECENT_NIGHTS]
        for _xuid, gamertag in db.active_players() if full else db.recent_group_players(RECENT_NIGHTS):
            paths.append(f"/player/{quote(gamertag)}")
            if full:
                paths.append(f"/wrapped/{quote(gamertag)}")
        paths += nights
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
            _state.update(made=time.time(), version=version, build=build())
        _save()
        _log(f"still: {'full' if full else 'light'} renewal, {done} of {len(paths)} pages and {images} new pictures copied in "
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
        _state.update(_START)
