"""
Opening hours of the site: outside them, a page visit does not wake the database up.

Why: Neon bills (and the Free plan limits) the hours its compute is awake. It sleeps after 5
minutes without queries, but any page visit, including search engines crawling old nights and
players, wakes it again. In late December 2026 it was awake practically all day (~5 CU-hours and
~0.34 GB a day; the Free plan allows 100 CU-hours and 5 GB a month).

How:
  - Open: SITE_HOURS in Mexico City time, default 18-03 (the group plays ~8 pm - 2 am). The site
    works as always.
  - Closed: a visit to a database page gets its saved copy (still.py), or a light "the Trees are
    asleep" page (503) when there is none. Both have a "Wake the site" button. The button leaves a cookie for WAKE_MINUTES (60), and that browser
    uses the site normally. Crawlers do not press buttons.
  - Never closed: GroupMe commands (POST /), /health, static files, gallery images in R2, the
    gallery manager and /status (they need a login), pages that do not read the database, and
    anyone logged in to the gallery manager.

GitHub's jobs (ingestion, ggs, recaps) connect to the database on their own: not affected.

Environment (Render): SITE_HOURS ("18-03"; "off" = always open). Whole hours, Mexico City.
"""

import datetime as dt
import os

CDMX = dt.timezone(dt.timedelta(hours=-6))   # Mexico City has no DST since 2022
DEFAULT = "18-03"
COOKIE = "site_awake"
WAKE_MINUTES = 60

OPEN_PATHS = {"/health", "/favicon.ico", "/robots.txt", "/manifest.webmanifest", "/sw.js",
              "/privacy", "/terms", "/faq", "/howto", "/soundboard", "/api/soundboard",
              "/manage", "/api/manage", "/status", "/api/status", "/wake",
              "/clips"}
OPEN_PREFIXES = ("/static/", "/m/", "/howto/", "/manage/", "/api/manage/")

# Old nights and players are thousands of pages: crawlers stay on the front pages.
ROBOTS = """User-agent: *
Disallow: /api/
Disallow: /night/
Disallow: /player/
Disallow: /roots/h5/
Disallow: /mcc/night/
Disallow: /wrapped/
Disallow: /calendar
Disallow: /media
Disallow: /clips
Disallow: /m/
Disallow: /manage
Disallow: /status
Disallow: /wake
"""


def hours():
    """(start, end) whole hours, or None when the site is always open. A value that cannot be
    read uses the default."""
    raw = (os.getenv("SITE_HOURS") or DEFAULT).strip().lower()
    if raw in ("off", "always", "no", "false"):
        return None
    for value in (raw, DEFAULT):
        try:
            start, end = (int(x) for x in value.split("-"))
        except ValueError:
            continue
        if 0 <= start < 24 and 0 <= end <= 24:
            return None if start == end % 24 else (start, end % 24)
    return None


def is_open(now=None):
    window = hours()
    if window is None:
        return True
    start, end = window
    hour = (now or dt.datetime.now(dt.timezone.utc)).astimezone(CDMX).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def light(path):
    """Pages that never close: they do not read the database, or need a login."""
    return path in OPEN_PATHS or path.startswith(OPEN_PREFIXES)


def asleep(method, path, awake_cookie, logged_in, now=None):
    """Does this request get the "asleep" page instead of the real one?"""
    if method not in ("GET", "HEAD") or light(path):
        return False
    return not (awake_cookie or logged_in or is_open(now))


def seconds_to_open(now=None):
    """Seconds until the next opening (for Retry-After)."""
    window = hours()
    if window is None:
        return 0
    local = (now or dt.datetime.now(dt.timezone.utc)).astimezone(CDMX)
    opening = local.replace(hour=window[0], minute=0, second=0, microsecond=0)
    if opening <= local:
        opening += dt.timedelta(days=1)
    return int((opening - local).total_seconds())


def _ampm(hour):
    return f"{hour % 12 or 12} {'am' if hour < 12 else 'pm'}"


def label():
    """'6 pm - 3 am' (empty when always open)."""
    window = hours()
    return f"{_ampm(window[0])} - {_ampm(window[1])}" if window else ""


def safe_next(target):
    """Only paths of this site: never a redirect to somewhere else."""
    target = target or "/"
    if not target.startswith("/") or target.startswith("//") or "\\" in target \
            or any(ord(c) < 32 for c in target):
        return "/"
    return target
