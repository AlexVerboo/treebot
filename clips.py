"""Clips (/clips): the group's videos, from the Trees in Space YouTube channel.

Source: the channel's public RSS feed (latest 15 videos: id, title, description, publication date,
thumbnail), so there is no API key and no quota. The channel is YOUTUBE_CHANNEL_ID (starts with
UC...); without it /clips says "Coming soon" and the sync does nothing. The ingestion runs (night,
6 am, ggs) sync often enough that 15 videos per read is plenty; everything is kept in Neon
(migration 012), so the page shows the whole channel even after a video leaves the feed.

Rules (recomputed from the stored text after every sync, so a member added later or a night
filled by the history backfill links old clips too):
  - Players: a member's gamertag in the title or description (case and spaces ignored, "@" ok)
    links the clip to /player/<gamertag>.
  - Night: "#night 2026-11-27" (or "night: 2026-11-27") in the description or title wins; else
    the night it was published in (nights.night_of: an upload before 4 pm counts for the night
    before). Only nights with group games count; otherwise the clip has no night (it still shows
    on /clips and on the player pages).
  - Hidden: a video made private or deleted on YouTube leaves the feed and is hidden here (when
    it is newer than the feed's oldest entry); clips.hidden can also be set by hand in the DB.

Pages: /clips (+ /api/clips), a "Clips" section on /player/<gamertag> (last 6) and on
/night/<date>, a 🎬 on the calendar days with clips, a card on the home page.
GroupMe: no post of its own. The ggs / 6 am recap adds "🎬 2 new clips → .../clips" for clips
not announced yet, and marks them announced once the recap is posted (after_post()).

    python clips.py sync        # read the feed, store, link (never fails the workflow)
    python clips.py show        # print the stored clips and their links
"""

import argparse
import datetime as dt
import os
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET

import db
import nights

FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
FEED_SIZE = 15                   # YouTube's feed carries the latest 15 videos
CACHE_TTL = 300
PLAYER_CLIPS = 6
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
NIGHT_TAG = re.compile(r"(?:#\s*night\b\s*[:=]?|\bnight\s*[:=])\s*(\d{4}-\d{2}-\d{2})", re.I)
_CHANNEL_ID = re.compile(r"UC[0-9A-Za-z_-]{22}")

_cache = {}
_lock = threading.Lock()


def log(msg):
    print(msg, flush=True)


def clear_cache():
    with _lock:
        _cache.clear()


def channel_id():
    """The channel id from YOUTUBE_CHANNEL_ID (a full channel URL works too), or None."""
    m = _CHANNEL_ID.search(os.getenv("YOUTUBE_CHANNEL_ID") or "")
    return m.group(0) if m else None


def channel_url(cid=None):
    cid = cid or channel_id()
    return f"https://www.youtube.com/channel/{cid}" if cid else None


# ==============================
# The feed (pure: tested without network)
# ==============================
def _text(el, path):
    found = el.find(path, NS)
    return (found.text or "").strip() if found is not None and found.text else ""


def _when(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def parse_feed(xml):
    """[{video_id, title, description, published_at, thumbnail_url}] of an Atom feed (bytes/str)."""
    root = ET.fromstring(xml)
    out = []
    for e in root.findall("a:entry", NS):
        vid = _text(e, "yt:videoId")
        published = _when(_text(e, "a:published"))
        if not vid or not published:
            continue
        thumb = e.find("media:group/media:thumbnail", NS)
        out.append({
            "video_id": vid,
            "title": _text(e, "a:title") or _text(e, "media:group/media:title") or "Untitled clip",
            "description": _text(e, "media:group/media:description"),
            "published_at": published,
            "thumbnail_url": (thumb.get("url") if thumb is not None else None)
            or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        })
    return out


def fetch_feed(cid, attempts=3):
    """The feed's XML. YouTube's feed sometimes answers 404/5xx for a moment: retries."""
    import requests
    last = None
    for i in range(attempts):
        try:
            r = requests.get(FEED_URL.format(cid), timeout=15,
                             headers={"User-Agent": "treebot (+https://treesinspace.net)"})
            r.raise_for_status()
            return r.content
        except Exception as e:
            last = e
            time.sleep(3 * (i + 1))
    raise last


# ==============================
# Links: night and players (pure)
# ==============================
def explicit_night(*texts):
    """The date of a '#night YYYY-MM-DD' tag in any of the texts, or None."""
    for t in texts:
        for m in NIGHT_TAG.finditer(t or ""):
            try:
                return dt.date.fromisoformat(m.group(1))
            except ValueError:
                continue
    return None


def night_candidate(title, description, published_at):
    """The night a clip claims: its #night tag, else the night it was published in."""
    return explicit_night(description, title) or nights.night_of(published_at)


def _key(gamertag):
    return "".join((gamertag or "").lower().split())


def player_patterns(players):
    """[(xuid, compiled regex)] for [(xuid, gamertag)]: the gamertag with optional spaces between
    its characters, not glued to other letters or digits. Gamertags under 3 characters are
    skipped (too easy to match by accident); the same name twice is matched once."""
    out, seen = [], set()
    for xuid, gt in players:
        key = _key(gt)
        if len(key) < 3 or key in seen:
            continue
        seen.add(key)
        body = r"\s*".join(re.escape(c) for c in key)
        out.append((int(xuid), re.compile(r"(?<![a-z0-9])" + body + r"(?![a-z0-9])")))
    return out


def find_players(text, patterns):
    """Sorted xuids of the members named in `text`."""
    low = (text or "").lower()
    return sorted({x for x, p in patterns if p.search(low)})


# ==============================
# Sync (database)
# ==============================
def relink():
    """Recomputes night_date and the tagged players of every stored clip. Returns how many
    changed."""
    rows = db.clip_texts()
    if not rows:
        return 0
    patterns = player_patterns(db.player_names())
    wanted = {vid: night_candidate(title, desc, pub) for vid, title, desc, pub, _, _ in rows}
    game_nights = db.nights_on(sorted(set(wanted.values())))
    changes = {}
    for vid, title, desc, pub, night, xuids in rows:
        new_night = wanted[vid] if wanted[vid] in game_nights else None
        new_players = find_players(f"{title}\n{desc}", patterns)
        if new_night != night or new_players != xuids:
            changes[vid] = (new_night, new_players)
    db.save_clip_links(changes)
    return len(changes)


def sync(fetch=fetch_feed):
    """Reads the feed, stores it, hides what left it and relinks. Returns a summary dict."""
    cid = channel_id()
    if not cid:
        log("YOUTUBE_CHANNEL_ID is not set: no clips to sync.")
        return {"status": "off"}
    if not db.enabled():
        log("DATABASE_URL is not set: no clips to sync.")
        return {"status": "off"}
    entries = parse_feed(fetch(cid))
    new = db.save_clips(entries)
    hidden = 0
    if entries:      # an empty feed may be a YouTube hiccup: never hide everything because of it
        oldest = None if len(entries) < FEED_SIZE else min(e["published_at"] for e in entries)
        hidden = db.hide_clips_missing([e["video_id"] for e in entries], oldest)
    changed = relink()
    clear_cache()
    log(f"Clips: {len(entries)} in the feed, {len(new)} new, {hidden} hidden, "
        f"{changed} relinked")
    return {"status": "ok", "feed": len(entries), "new": new, "hidden": hidden,
            "relinked": changed}


def safe_sync(fetch=fetch_feed):
    """sync() that never raises (ingest / ggs keep going); alerts #bot-alerts on failure."""
    try:
        return sync(fetch)
    except Exception as e:
        log(f"Clips sync failed: {e!r}")
        try:
            import alerts
            alerts.send(f"Clips sync failed: {type(e).__name__}: {str(e)[:200]}", key="clips")
        except Exception:
            pass
        return {"status": "failed", "error": repr(e)}


# ==============================
# Page data
# ==============================
def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


def item(c):
    """JSON of one clip (db.clips() row)."""
    published = c["published_at"]
    return {
        "video_id": c["video_id"],
        "title": c["title"],
        "description": (c["description"] or "")[:400],
        "published": _iso(published),
        "day": published.astimezone(db.CDMX).date().isoformat() if published else None,
        "month": published.astimezone(db.CDMX).strftime("%Y-%m") if published else None,
        "night": _iso(c["night_date"]),
        "thumbnail_url": c["thumbnail_url"] or f"https://i.ytimg.com/vi/{c['video_id']}/hqdefault.jpg",
        "url": f"https://www.youtube.com/watch?v={c['video_id']}",
        "players": [{"gamertag": p["gamertag"], "gamerpic": p.get("gamerpic")}
                    for p in (c["players"] or [])],
    }


def build(rows, cid=None):
    """The /clips JSON from db.clips() rows."""
    items = [item(c) for c in rows]
    return {
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "coming_soon": not cid and not items,
        "channel": channel_url(cid),
        "count": len(items),
        "clips": items,
        "months": sorted({it["month"] for it in items if it["month"]}, reverse=True),
        "trees": sorted({p["gamertag"] for it in items for p in it["players"]}, key=str.lower),
    }


def page_data():
    """(json, status) for /clips and /api/clips; cached 5 minutes."""
    cid = channel_id()
    if not db.enabled():
        return (build([], None), 200) if not cid else (None, 503)
    with _lock:
        hit = _cache.get("page")
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1], 200
    try:
        data = build(db.clips(), cid)
    except Exception as e:           # before migration 012, or the query failed
        log(f"Clips page failed: {e!r}")
        return (build([], None), 200) if not cid else (None, 503)
    with _lock:
        _cache["page"] = (time.time(), data)
    return data, 200


def for_player(xuid, limit=PLAYER_CLIPS):
    """The player's latest clips (JSON), or [] (never raises)."""
    try:
        return [item(c) for c in db.clips(xuid=xuid, limit=limit)]
    except Exception as e:
        log(f"Player clips failed: {e!r}")
        return []


def for_night(night_date):
    """That night's clips (JSON), or [] (never raises)."""
    try:
        return [item(c) for c in db.clips(night_date=night_date)]
    except Exception as e:
        log(f"Night clips failed: {e!r}")
        return []


def days(first, last):
    """{iso date: clips} of the nights in [first, last] with clips, or {} (never raises)."""
    try:
        return {d.isoformat(): n for d, n in db.clip_days(first, last).items()}
    except Exception as e:
        log(f"Calendar clips failed: {e!r}")
        return {}


def count():
    """Visible clips for the home page card, or None."""
    data, status = page_data()
    return data["count"] if status == 200 and data and not data["coming_soon"] else None


# ==============================
# ggs / 6 am recap
# ==============================
def recap_lines(_night_date=None):
    """The clips line of the recap: the clips not announced yet ([] if none; never raises)."""
    try:
        pending = db.clips_pending() if db.enabled() else []
    except Exception as e:
        log(f"Clips recap line failed: {e!r}")
        return []
    if not pending:
        return []
    url = f"{nights.public_url()}/clips"
    if len(pending) == 1:
        return [f"🎬 New clip: {pending[0][1]} → {url}"]
    return [f"🎬 {len(pending)} new clips → {url}"]


def after_post(message, built_before):
    """Marks the pending clips as announced if the posted message carried the clips line."""
    if not message or f"{nights.public_url()}/clips" not in message or not db.enabled():
        return 0
    try:
        n = db.mark_clips_announced(built_before)
        log(f"Clips: {n} marked as announced")
        return n
    except Exception as e:
        log(f"Could not mark the clips as announced: {e!r}")
        return 0


# ==============================
# CLI
# ==============================
def show():
    for vid, title, _desc, pub, night, xuids in db.clip_texts():
        log(f"{pub:%Y-%m-%d %H:%M} {vid}  night={night}  players={xuids}  {title}")


def main(argv=None):
    p = argparse.ArgumentParser(description="Trees in Space clips (YouTube feed)")
    p.add_argument("command", choices=["sync", "show"])
    args = p.parse_args(argv)
    if args.command == "show":
        show()
        return 0
    result = safe_sync()
    return 0 if result["status"] in ("ok", "off", "failed") else 1   # never stop the workflow


if __name__ == "__main__":
    sys.exit(main())
