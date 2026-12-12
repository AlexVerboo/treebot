"""Gallery (/media, was /clips): the group's videos and, later, screenshots.

Today every item comes from the Trees in Space YouTube channel; since migration 013 they live
in the `media` table (with game, tags and the upload / Xbox fields used by the next PRs).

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
FEED_WAITS = (5, 20)             # seconds between the feed retries (3 attempts in all)
# A passing YouTube hiccup (5xx, 404, timeout) only alerts after this many runs in a row
ALERT_AFTER = int(os.getenv("CLIPS_ALERT_AFTER") or 3)
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
NIGHT_TAG = re.compile(r"(?:#\s*night\b\s*[:=]?|\bnight\s*[:=])\s*(\d{4}-\d{2}-\d{2})", re.I)
_CHANNEL_ID = re.compile(r"UC[0-9A-Za-z_-]{22}")

_cache = {}
_lock = threading.Lock()


def log(msg):
    print(msg, flush=True)


def clear_cache():
    """Also forgets the cached night pages, so a new clip shows on its night right away."""
    with _lock:
        _cache.clear()
    try:
        import calendar_page
        calendar_page.clear_cache()
    except Exception:
        pass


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


def fetch_feed(cid, waits=FEED_WAITS, sleep=time.sleep):
    """The feed's XML. YouTube's feed sometimes answers 404/5xx for a moment: retries after
    each wait in `waits` (a 4xx other than 404/429 is not retried)."""
    import requests
    last = None
    for i in range(len(waits) + 1):
        try:
            r = requests.get(FEED_URL.format(cid), timeout=15,
                             headers={"User-Agent": "treebot (+https://treesinspace.net)"})
            r.raise_for_status()
            return r.content
        except Exception as e:
            last = e
            if not transient(e) or i == len(waits):
                break
            log(f"Clips feed failed ({e!r}), retrying in {waits[i]} s")
            sleep(waits[i])
    raise last


def transient(e):
    """True for the errors that usually fix themselves: YouTube's 5xx / 404 / 429, timeouts and
    connection errors."""
    import requests
    if isinstance(e, requests.exceptions.HTTPError) and e.response is not None:
        code = e.response.status_code
        return code >= 500 or code in (404, 429)
    return isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))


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
HASHTAG = re.compile(r"(?<![\w#&])#([^\W\d_][\w-]{1,29})", re.UNICODE)
NOT_TAGS = {"night"}


def _fold(text):
    """Lower case without accents (for game aliases)."""
    import unicodedata
    norm = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in norm if not unicodedata.combining(c))


def text_tags(*texts):
    """[(slug, name)] of the #hashtags in the texts, in order, without repeats or #night."""
    out, seen = [], set()
    for t in texts:
        for m in HASHTAG.finditer(t or ""):
            name = m.group(1).rstrip("-")
            slug = name.lower()
            if slug in NOT_TAGS or slug in seen:
                continue
            seen.add(slug)
            out.append((slug, name))
    return out


def game_from_text(text, games):
    """The game slug named in the text ("Halo 5", "MCC", "colección Jefe Maestro"...), or None.
    Aliases under 3 letters and the bare word "infinite" are ignored (too easy to hit by chance);
    the longest alias wins."""
    low = _fold(text)
    best = None
    for g in games:
        for alias in g["aliases"]:
            a = _fold(alias)
            if len(a.replace(" ", "")) < 3 or a == "infinite":
                continue
            if re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", low):
                if best is None or len(a) > best[0]:
                    best = (len(a), g["slug"])
    return best[1] if best else None


def relink():
    """Recomputes, for every feed video, the night, the players and tags named in the text and the
    game (named in the text, else Halo Infinite when it is linked to a night of group games —
    the only game whose matches are stored). Locked nights/games and what people set are never
    touched. Returns how many videos changed."""
    rows = db.clip_texts()
    if not rows:
        return 0
    patterns = player_patterns(db.player_names())
    try:
        games = db.games()
    except Exception:
        games = []
    wanted = {r[0]: night_candidate(r[1], r[2], r[3]) for r in rows}
    game_nights = db.nights_on(sorted(set(wanted.values())))
    changes = {}
    for vid, title, desc, pub, night, xuids, night_locked, game, game_locked, tags in rows:
        new_night = night if night_locked else (wanted[vid] if wanted[vid] in game_nights else None)
        new_players = find_players(f"{title}\n{desc}", patterns)
        new_tags = text_tags(title, desc)
        ch = {}
        if new_night != night or new_players != xuids:
            ch.update(night=new_night, players=new_players)
        if sorted(t[0] for t in new_tags) != sorted(tags):
            ch["tags"] = new_tags
        if games and not game_locked:
            new_game = game_from_text(f"{title}\n{desc}", games) or (
                "halo-infinite" if new_night is not None else None)
            if new_game != game:
                ch["game"] = new_game
        if ch:
            ch.setdefault("night", new_night)
            ch.setdefault("players", new_players)
            changes[vid] = ch
    db.save_media_links(changes)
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
    try:
        expired = db.expire_uploads()
        if expired:
            log(f"Uploads: {expired} file(s) expired without confirm!")
    except Exception as e:
        log(f"Could not expire the uploads: {e!r}")
    clear_cache()
    log(f"Clips: {len(entries)} in the feed, {len(new)} new, {hidden} hidden, "
        f"{changed} relinked")
    return {"status": "ok", "feed": len(entries), "new": new, "hidden": hidden,
            "relinked": changed}


def safe_sync(fetch=fetch_feed):
    """sync() that never raises (ingest / ggs keep going). Alerts #bot-alerts right away on a
    real error, but on a passing YouTube hiccup only once it fails ALERT_AFTER runs in a row
    (the next good run picks up whatever was missed: the feed always has the latest 15)."""
    try:
        result = sync(fetch)
    except Exception as e:
        log(f"Clips sync failed: {e!r}")
        fails = None
        try:
            fails = db.job_failed("clips", repr(e))
        except Exception as db_error:
            log(f"Could not count the clips failure: {db_error!r}")
        hiccup = transient(e)
        if not hiccup or fails is None or fails >= ALERT_AFTER:
            try:
                import alerts
                times = f" ({fails} runs in a row)" if hiccup and fails else ""
                alerts.send(f"Clips sync failed{times}: {type(e).__name__}: {str(e)[:200]}",
                            key="clips")
            except Exception:
                pass
        else:
            log(f"Passing YouTube hiccup ({fails} in a row): no alert until {ALERT_AFTER}.")
        return {"status": "failed", "error": repr(e)}
    if result.get("status") == "ok":
        try:
            db.job_ok("clips")
        except Exception as e:
            log(f"Could not reset the clips failures: {e!r}")
    return result


# ==============================
# Page data
# ==============================
def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


def media_url(key):
    """Where an object of the R2 bucket is shown: R2_PUBLIC_BASE/<key>, else the site's /m/<key>."""
    import r2
    return r2.url_for(key)


def item(c):
    """JSON of one gallery item (db.media_items() row)."""
    when = c.get("captured_at") or c.get("published_at")
    kind = c.get("kind") or "youtube"
    vid = c.get("video_id")
    out = {
        "id": c.get("id"),
        "kind": kind,
        "video_id": vid,
        "title": c["title"],
        "description": (c["description"] or "")[:400],
        "published": _iso(c.get("published_at")),
        "captured": _iso(c.get("captured_at")),
        "day": when.astimezone(db.CDMX).date().isoformat() if when else None,
        "month": when.astimezone(db.CDMX).strftime("%Y-%m") if when else None,
        "night": _iso(c["night_date"]),
        "game": c.get("game"),
        "tags": [{"slug": t["slug"], "name": t["name"]} for t in (c.get("tags") or [])],
        "notes": c.get("notes") or "",
        "moment": c.get("moment_id"),
        "players": [{"gamertag": p["gamertag"], "gamerpic": p.get("gamerpic")}
                    for p in (c.get("players") or [])],
        "uploaded_by": c.get("uploaded_by"),
    }
    if kind == "youtube":
        out["thumbnail_url"] = c.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        out["url"] = f"https://www.youtube.com/watch?v={vid}"
    elif kind == "image":
        out["image_url"] = media_url(c.get("r2_key")) or c.get("source_url")
        out["thumbnail_url"] = media_url(c.get("thumb_key")) or out["image_url"]
        out["url"] = out["image_url"]
        out["width"], out["height"] = c.get("width"), c.get("height")
    else:  # video hosted elsewhere (GroupMe) until it is copied to YouTube
        out["video_url"] = c.get("source_url")
        out["thumbnail_url"] = c.get("preview_url") or c.get("thumbnail_url")
        out["url"] = c.get("source_url")
    return out


def build(rows, cid=None, games=None):
    """The /media JSON from db.media_items() rows."""
    items = [item(c) for c in rows]
    games = games or []
    used = {it["game"] for it in items if it["game"]}
    tags = {}
    for it in items:
        for t in it["tags"]:
            tags.setdefault(t["slug"], [t["name"], 0])[1] += 1
    return {
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "coming_soon": not cid and not items,
        "channel": channel_url(cid),
        "count": len(items),
        "counts": {k: sum(1 for it in items if it["kind"] == k) for k in ("youtube", "video", "image")},
        "clips": items,
        "months": sorted({it["month"] for it in items if it["month"]}, reverse=True),
        "trees": sorted({p["gamertag"] for it in items for p in it["players"]}, key=str.lower),
        "games": [{"slug": g["slug"], "name": g["name"], "short": g["short"]}
                  for g in games if g["slug"] in used],
        "tags": [{"slug": s_, "name": n, "count": c}
                 for s_, (n, c) in sorted(tags.items(), key=lambda kv: (-kv[1][1], kv[0]))],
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
        data = build(db.media_items(), cid, db.games())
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
    """The gallery line of the recap: the items not announced yet ([] if none; never raises)."""
    import uploads
    import xbox_clips
    tail = [line for line in (uploads.recap_line(), xbox_clips.recap_line()) if line]
    try:
        pending = db.clips_pending() if db.enabled() else []
    except Exception as e:
        log(f"Clips recap line failed: {e!r}")
        return tail
    if not pending:
        return tail
    url = f"{nights.public_url()}/media"
    shots = sum(1 for p in pending if len(p) > 2 and p[2] == "image")
    vids = len(pending) - shots
    if len(pending) == 1:
        what = "capture" if shots else "clip"
        return [f"{'📸' if shots else '🎬'} New {what}: {pending[0][1]} → {url}"] + tail
    parts = []
    if vids:
        parts.append(f"🎬 {vids} new clip{'s' if vids != 1 else ''}")
    if shots:
        parts.append(f"📸 {shots} new capture{'s' if shots != 1 else ''}")
    return [f"{' · '.join(parts)} → {url}"] + tail


def after_post(message, built_before):
    """Marks the pending clips as announced if the posted message carried the clips line (and the
    uploads waiting for confirm! as reminded if it carried the ⏳ line)."""
    import uploads
    import xbox_clips
    uploads.after_recap(message)
    xbox_clips.after_recap(message)
    if not message or f"{nights.public_url()}/media" not in message or not db.enabled():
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
    for vid, title, _desc, pub, night, xuids, _nl, game, _gl, tags in db.clip_texts():
        log(f"{pub:%Y-%m-%d %H:%M} {vid}  night={night}  game={game}  players={xuids}  "
            f"tags={tags}  {title}")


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
