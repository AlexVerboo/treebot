"""The Trees' Halo clips straight from Xbox: nobody has to upload anything.

    python xbox_clips.py              # list, store, offer and copy to YouTube (workflow "Xbox clips")
    python xbox_clips.py --dry-run    # list and report only: writes nothing, uploads nothing
    python xbox_clips.py status       # modes and what is waiting

Every run logs in with the bot's Xbox account (halo_auth.login, the same token the Halo
workflows use) and lists each Tree's recent game clips (gameclipsmetadata.xboxlive.com). Only
Halo counts (Infinite, MCC, Halo 5): everything else is never stored or mentioned. A new clip
gets, with no typing at all:

  - its night, and for Infinite the group match it was recorded in (map, mode, score) and the
    Trees of that match (the recording window [start, start + length] must touch
    [match start - 1 min, match end + 3 min]: the Xbox button saves what already happened);
    MCC / Halo 5 have no stored match times: the night and that night's Trees (a night with no
    Infinite games: just the night, and the clip is offered, never auto-published);
  - a title ("Breaker · CTF · Nov 27"), or the name the Tree gave it on Xbox;
  - flags that keep it out of the chat and off the channel (only the manager shows it):
    short (< 6 s), outside (Infinite, not in a group game), dup (the same Tree clipped the same
    moment twice, or in a burst: the longest one stays; or the Tree already sent that clip to
    GroupMe / the portal, see uploads.py "Xbox twins").

What happens next is each Tree's own choice (autoclips! in GroupMe, players.autoclips):
  auto  their clips inside a group game go to the channel with no question;
  ask   (default) the morning post offers them with a code: confirm! K7 (all), confirm! K7 1,3
        (some), cancel! K7 (none). Not answered in XBOX_CONFIRM_HOURS (72) -> expired (the
        manager can still publish it);
  off   the bot never looks at their clips.

Approved clips wait as 'uploading' (not public) and are copied to the Trees In Space channel in
the same run that listed them, because Xbox's download link only lasts ~1 hour (and Xbox deletes
clips after 90 days). The copy uses yt_upload.py (same credentials, lock and quota: a few per
run, XBOX_MAX_UPLOADS, default 3). Once on YouTube the clip is public and the next recap
announces it. Clips of other Trees that overlap the same play in the same match become one
moment with several POVs (moments, media.moment_id).

Off unless XBOX_CLIPS=1 (repository variable). Plan: claude/treebot-galeria-cero-esfuerzo.md.
"""

import argparse
import asyncio
import datetime as dt
import os
import re
import sys
import tempfile
import time
import urllib.request

import requests

import dates
import db
import nights

CLIPS_URL = "https://gameclipsmetadata.xboxlive.com/users/xuid({xuid})/clips"
MAX_ITEMS = 100
MIN_SECONDS = 6          # shorter = probably pressed by accident
UNKNOWN_SECONDS = 30     # the activity history does not say how long a clip is
SAME_MOMENT_GAP_S = 15   # two clips of one Tree this close (or overlapping) = the same moment
BEFORE_S, AFTER_S = 60, 180
MIN_AGE = dt.timedelta(minutes=45)   # the night's matches may not be stored yet
RECHECK_DAYS = 4         # 'outside' Infinite clips stored this recently are matched again
CHUNK = 1 << 20

TEXTS = {
    "en": {
        "mode_auto": "✅ {gt}: your Halo clips from group games go to the gallery and the "
                     "channel on their own. autoclips! ask to go back.",
        "mode_ask": "👍 {gt}: the morning post will offer your new Halo clips (confirm! <code>). "
                    "autoclips! on = automatic · autoclips! off = never look.",
        "mode_off": "🙈 {gt}: the bot will not look at your Xbox clips. autoclips! ask to turn "
                    "it back on.",
        "mode_now": "🎮 {gt}, your Xbox clips: {mode}. autoclips! on | ask | off "
                    "(automatic / ask me / never).",
        "usage": "🎮 autoclips! on | ask | off — what the bot does with your Halo clips from "
                 "Xbox. / autoclips! sí | preguntar | no",
        "not_linked": "🤔 I don't know your gamertag yet: iam! <gamertag> first.",
        "off": "⚠️ The database is not available right now, try again later.",
        "on_way_one": "✅ [{code}] On its way to the channel; it shows up on {url} once it is on "
                      "YouTube (a few hours).",
        "on_way_many": "✅ [{code}] {n} clips on their way to the channel; they show up on {url} "
                       "once they are on YouTube (a few hours).",
        "skipped": "👍 [{code}] Skipped: those clips stay out of the gallery.",
        "bad_pick": "🤔 [{code}] has {n} clip(s): pick numbers from 1 to {n} (confirm! {code} 1,3).",
        "already": "👌 [{code}] was already decided.",
        "expired": "⌛ [{code}] expired; it can still be published from treesinspace.net/manage.",
        "not_yours": "🔒 [{code}] are {owner}'s clips: only they (or an admin) decide.",
    },
    "es": {
        "mode_auto": "✅ {gt}: tus clips de Halo de partidas del grupo se suben solos a la "
                     "galería y al canal. autoclips! preguntar para regresar.",
        "mode_ask": "👍 {gt}: el post de la mañana te ofrecerá tus clips nuevos de Halo "
                    "(confirmar! <código>). autoclips! sí = automático · autoclips! no = no mirar.",
        "mode_off": "🙈 {gt}: el bot no va a mirar tus clips de Xbox. autoclips! preguntar para "
                    "activarlo otra vez.",
        "mode_now": "🎮 {gt}, tus clips de Xbox: {mode}. autoclips! sí | preguntar | no "
                    "(automático / preguntarme / nunca).",
        "usage": "🎮 autoclips! sí | preguntar | no — qué hace el bot con tus clips de Halo de "
                 "Xbox. / autoclips! on | ask | off",
        "not_linked": "🤔 Aún no sé tu gamertag: primero iam! <gamertag>.",
        "off": "⚠️ La base de datos no está disponible ahorita, intenta más tarde.",
        "on_way_one": "✅ [{code}] Va en camino al canal; aparece en {url} cuando ya esté en "
                      "YouTube (unas horas).",
        "on_way_many": "✅ [{code}] {n} clips van en camino al canal; aparecen en {url} cuando "
                       "ya estén en YouTube (unas horas).",
        "skipped": "👍 [{code}] Descartados: esos clips no entran a la galería.",
        "bad_pick": "🤔 [{code}] tiene {n} clip(s): elige números del 1 al {n} "
                    "(confirmar! {code} 1,3).",
        "already": "👌 [{code}] ya estaba decidido.",
        "expired": "⌛ [{code}] venció; todavía se puede publicar desde treesinspace.net/manage.",
        "not_yours": "🔒 [{code}] son clips de {owner}: solo él (o un admin) decide.",
    },
}
MODE_NAMES = {"en": {"auto": "automatic", "ask": "ask me", "off": "never"},
              "es": {"auto": "automático", "ask": "preguntarme", "off": "nunca"}}
MODE_WORDS = {"on": ("auto", "en"), "auto": ("auto", "en"), "yes": ("auto", "en"),
              "si": ("auto", "es"), "automatico": ("auto", "es"),
              "ask": ("ask", "en"), "preguntar": ("ask", "es"), "pregunta": ("ask", "es"),
              "off": ("off", "en"), "no": ("off", "es"), "nunca": ("off", "es"),
              "never": ("off", "en")}
COMMAND = "autoclips!"
CODE_IN_LINE = re.compile(r"\[([A-HJ-NP-Z][2-9])\]")


def log(msg):
    print(f"[{dt.datetime.now(dt.timezone.utc):%H:%M:%S}] {msg}", flush=True)


def tr(lang, key, **kw):
    return TEXTS.get(lang, TEXTS["en"])[key].format(**kw)


def enabled():
    return (os.getenv("XBOX_CLIPS") or "").strip() == "1"


def _int(name, default):
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def _now():
    return dt.datetime.now(dt.timezone.utc)


# ==============================
# Pure helpers (tested without Xbox)
# ==============================
def parse_when(value):
    """'2026-12-01T03:12:45.1234567Z' (or without fraction / with offset) -> aware datetime."""
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    if "." in text:  # Xbox sends up to 7 decimals; fromisoformat takes 6
        head, _, rest = text.partition(".")
        digits = "".join(ch for ch in rest if ch.isdigit())
        text = f"{head}.{digits[:6].ljust(6, '0')}{rest[len(digits):]}"
    try:
        when = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def game_of(title_name):
    """Xbox title name (any language) -> games.slug, or None if it is not one of our Halos."""
    t = dates.fold(title_name or "")
    if "halo" not in t or "wars" in t:
        return None
    if "infinite" in t:
        return "halo-infinite"
    if "master chief" in t or "jefe maestro" in t or "mcc" in t:
        return "halo-mcc"
    if "halo 5" in t or "guardians" in t:
        return "halo-5"
    return None


def download_uri(raw):
    """(uri, expiration) of the clip's mp4, or (None, None). uriType can be a name or a number
    (2 = download); streaming manifests are skipped."""
    uris = [u for u in raw.get("gameClipUris") or [] if isinstance(u, dict) and u.get("uri")]
    for u in uris:
        if str(u.get("uriType")) in ("2", "Download") or ".mp4" in str(u["uri"]).lower():
            return u["uri"], u.get("expiration")
    for u in uris:
        if "manifest" not in str(u["uri"]).lower():
            return u["uri"], u.get("expiration")
    return None, None


def thumbnail(raw):
    thumbs = [t for t in raw.get("thumbnails") or [] if isinstance(t, dict) and t.get("uri")]
    big = [t for t in thumbs if "large" in str(t.get("thumbnailType", "")).lower()
           or str(t.get("thumbnailType")) == "2"]
    return (big or thumbs or [{}])[0].get("uri")


def clip_from(raw):
    """One clip of the listing -> {id, start, end, seconds, game, title_name, title_id, caption,
    uri, thumb, state}. game is None for anything that is not our Halo."""
    start = parse_when(raw.get("dateRecorded"))
    known = raw.get("durationInSeconds") not in (None, "")
    try:
        seconds = float(raw.get("durationInSeconds")) if known else UNKNOWN_SECONDS
    except (TypeError, ValueError):
        seconds, known = UNKNOWN_SECONDS, False
    uri, _exp = download_uri(raw)
    name = raw.get("titleName") or ""
    return {
        "id": raw.get("gameClipId"), "start": start, "seconds": seconds,
        "end": start + dt.timedelta(seconds=seconds) if start else None,
        "game": game_of(name), "title_name": name, "title_id": str(raw.get("titleId") or "") or None,
        "caption": (raw.get("userCaption") or raw.get("clipName") or "").strip(),
        "uri": uri, "thumb": thumbnail(raw), "state": raw.get("state"),
        "seconds_known": known, "source": raw.get("source") or "clips",
    }


def same_moment(a_start, a_end, b_start, b_end, gap_s=SAME_MOMENT_GAP_S):
    """Two recordings of one Tree that overlap, or one right after the other (a burst:
    at most gap_s apart)."""
    inter = (min(a_end, b_end) - max(a_start, b_start)).total_seconds()
    return inter >= -gap_s


def published(state):
    """Xbox sends the clip state as a name or as a number: 'Published' is 6 (contract 1 sends
    the number). Missing state counts as published."""
    return state is None or str(state) in ("Published", "6")


def status_for(mode, flag):
    if flag:
        return "xbox_new"
    return "uploading" if mode == "auto" else "awaiting_confirm"


def default_title(game, match, night):
    import uploads
    if game != "halo-infinite" and not match:
        day = dates.label(night, "en")
        return f"{uploads.GAME_NAMES.get(game, 'Halo')} · {day}"
    return uploads.default_title(["video"], match, night, "en")


def picks_from(args, n):
    """'1,3' / '1 3' / '2-4' after the code -> sorted 0-based indexes; [] = all; None = bad."""
    out = set()
    for part in " ".join(args).replace(",", " ").split():
        if "-" in part:
            a, _, b = part.partition("-")
            if not (a.isdigit() and b.isdigit()):
                return None
            out.update(range(int(a), int(b) + 1))
        elif part.isdigit():
            out.add(int(part))
        else:
            return None
    if any(i < 1 or i > n for i in out):
        return None
    return sorted(i - 1 for i in out)


# ==============================
# Xbox
# ==============================
ACTIVITY_URL = "https://avty.xboxlive.com/users/xuid({xuid})/activity/History"
ACTIVITY_PAGES = 4
ACTIVITY_DAYS = 90       # Xbox deletes clips after 90 days: nothing older matters


def from_activity(item):
    """A GameDVR item of the activity history -> the shape of a gameclipsmetadata clip, so
    clip_from() reads both. The history has no length: durationInSeconds stays None."""
    act = item.get("activity") or {}
    download = item.get("downloadUri")
    thumbs = []
    for loc in item.get("gameMediaContentLocators") or []:
        kind = str(loc.get("LocatorType") or "")
        if kind == "Download" and loc.get("Uri"):
            download = loc["Uri"]
        elif kind.startswith("Thumbnail") and loc.get("Uri"):
            thumbs.append({"thumbnailType": kind.replace("Thumbnail_", ""), "uri": loc["Uri"]})
    if not thumbs and item.get("clipThumbnail"):
        thumbs.append({"thumbnailType": "Large", "uri": item["clipThumbnail"]})
    seconds = item.get("durationInSeconds") or act.get("durationInSeconds") or item.get("duration")
    return {
        "gameClipId": item.get("clipId") or act.get("clipId"),
        "titleName": item.get("contentTitle") or "", "titleId": item.get("titleId") or act.get("titleId"),
        "dateRecorded": item.get("dateRecorded") or act.get("dateRecorded") or item.get("date"),
        "durationInSeconds": seconds,
        "userCaption": item.get("clipCaption") or act.get("clipCaption") or act.get("ugcCaption") or "",
        "clipName": item.get("clipName") or act.get("clipName") or "",
        "state": None,
        "gameClipUris": [{"uriType": 2, "uri": download}] if download else [],
        "thumbnails": thumbs, "source": "activity",
    }


ACTIVITY_RETRIES = 4
ACTIVITY_PAUSE_S = 2.5


def _retry_after(r, attempt):
    try:
        return min(60.0, max(1.0, float((getattr(r, "headers", None) or {}).get("Retry-After"))))
    except (TypeError, ValueError):
        return min(60.0, 10.0 * (attempt + 1))


def list_activity_clips(auth, xuid, http=requests, now=None, sleep=time.sleep):
    """The owner's clips from the activity history (where Xbox keeps the clips of recent games
    that gameclipsmetadata / mediahub no longer return). [] on any error (never None: the
    classic listing decides whether the Tree could be read)."""
    since = (now or _now()) - dt.timedelta(days=ACTIVITY_DAYS)
    out, token = [], None
    for _ in range(ACTIVITY_PAGES):
        params = {"numItems": 50, "contentTypes": "Game", "activityTypes": "GameDVR",
                  "excludeTypes": "Screenshot"}
        if token:
            params["contToken"] = token
        try:
            for attempt in range(ACTIVITY_RETRIES + 1):
                r = http.get(ACTIVITY_URL.format(xuid=xuid), params=params, timeout=30,
                             headers={"Authorization": auth, "x-xbl-contract-version": "2",
                                      "Accept": "application/json", "Accept-Language": "en-US"})
                if r.status_code != 429 or attempt == ACTIVITY_RETRIES:
                    break
                wait = _retry_after(r, attempt)
                log(f"  {xuid}: activity history busy (429), waiting {wait:.0f} s")
                sleep(wait)
            data = r.json() if r.status_code == 200 else None
        except (requests.exceptions.RequestException, ValueError) as e:
            log(f"  {xuid}: activity history failed: {e!r}")
            break
        if not data:
            log(f"  {xuid}: activity history answered HTTP {r.status_code}")
            break
        items = [from_activity(i) for i in data.get("activityItems") or []
                 if str(i.get("activityItemType") or (i.get("activity") or {}).get("activityItemType"))
                 == "GameDVR"]
        out += [i for i in items if i["gameClipId"]]
        dates = [parse_when(i["dateRecorded"]) for i in items]
        token = data.get("contToken")
        if not token or not items or any(d and d < since for d in dates):
            break
    return out


def list_clips(auth, xuid, http=requests):
    """The owner's recent clips (raw dicts) from gameclipsmetadata plus the activity history
    (same clip once), or None if Xbox would not say (privacy, error)."""
    classic = _list_classic(auth, xuid, http)
    if classic is None:
        return None
    seen = {c.get("gameClipId") for c in classic}
    return classic + [c for c in list_activity_clips(auth, xuid, http)
                      if c["gameClipId"] not in seen]


def _list_classic(auth, xuid, http=requests):
    try:
        r = http.get(CLIPS_URL.format(xuid=xuid), params={"maxItems": MAX_ITEMS}, timeout=30,
                     headers={"Authorization": auth, "x-xbl-contract-version": "1",
                              "Accept": "application/json", "Accept-Language": "en-US"})
    except requests.exceptions.RequestException as e:
        log(f"  {xuid}: listing failed: {e!r}")
        return None
    if r.status_code != 200:
        log(f"  {xuid}: listing answered HTTP {r.status_code}")
        return None
    try:
        return (r.json() or {}).get("gameClips") or []
    except ValueError:
        return None


async def _login():
    from aiohttp import ClientSession
    from spnkr import AzureApp
    import halo_auth
    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        return player.xbl_authorization_header_value, player.gamertag


def login():
    """Xbox Live authorization header of the bot's account."""
    auth, gamertag = asyncio.run(_login())
    log(f"Xbox session as {gamertag}")
    return auth


def fetch(uri, max_bytes, opener=urllib.request.urlopen):
    """Xbox mp4 -> temporary file. The URL is used exactly as given (re-encoding its signature
    gives 403). Returns (path, size)."""
    fd, path = tempfile.mkstemp(suffix=".mp4")
    size = 0
    try:
        with os.fdopen(fd, "wb") as f, opener(urllib.request.Request(uri), timeout=120) as r:
            while True:
                chunk = r.read(CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError(f"clip larger than {max_bytes // (1024 * 1024)} MB")
                f.write(chunk)
    except Exception:
        os.remove(path)
        raise
    if not size:
        os.remove(path)
        raise ValueError("empty clip")
    return path, size


# ==============================
# Storing a Tree's clips
# ==============================
def _where(clip, xuid):
    """(night, match, players, flag) for a Halo clip of this Tree."""
    night = nights.night_of(clip["start"])
    if clip["game"] == "halo-infinite":
        # [start, end] touches [match start - 1 min, match end + 3 min]
        match = db.upload_match(clip["end"], xuid, before_s=BEFORE_S,
                                after_s=AFTER_S + int(clip["seconds"]))
        if match:
            return night, match, [(x, "night") for x in match["xuids"] if int(x) != xuid], None
        return night, None, [], "outside"
    # MCC / Halo 5: no stored match times. Group nights only count Infinite games, so a night of
    # only MCC has none: the clip keeps its night with no other Trees tagged, and is offered
    # (never auto-published, see store_clip) instead of being flagged 'outside'.
    row = db.get_night(night) or {}
    if not row.get("games"):
        return night, None, [], None
    return night, None, [(x, "night") for x in db.night_players(night) if int(x) != xuid], None


def _status(mode, flag, clip, players):
    """status_for, except that an MCC / Halo 5 clip from a night with no group games is only
    offered, even in auto mode: nothing says it was played with the group."""
    status = status_for(mode, flag)
    if status == "uploading" and clip["game"] != "halo-infinite" and not players:
        status = "awaiting_confirm"
    return status


def _dup_check(xuid, clip):
    """'dup' if this Tree already has the same moment at least as long (or already going up);
    otherwise demotes the shorter ones still waiting. Returns the flag for the new clip."""
    flag = None
    for other in db.xbox_near(xuid, clip["start"], clip["end"]):
        o_start = other["captured_at"]
        o_end = o_start + dt.timedelta(seconds=float(other["duration_s"] or 0))
        if not same_moment(clip["start"], clip["end"], o_start, o_end):
            continue
        longer = float(other["duration_s"] or 0) >= clip["seconds"]
        if longer or other["status"] in ("uploading", "approved"):
            flag = "dup"
        elif other["status"] in ("xbox_new", "awaiting_confirm"):
            db.xbox_update(other["id"], status="xbox_new", xbox_flag="dup")
    return flag


def _shared_check(xuid, clip):
    """'dup' if this Tree already sent this clip through GroupMe or the portal (one video of
    theirs, waiting / going up / published, sent within XBOX_TWIN_HOURS after the clip was
    recorded): the copy they sent stays, this one is kept only in the manager. Never raises."""
    try:
        import uploads
        twin = db.shared_twin_of_clip(xuid, clip["start"], after_h=uploads.twin_hours())
    except Exception as e:
        log(f"  (shared twin lookup failed: {e!r})")
        return None
    if twin:
        log(f"  clip {clip['id']} was already sent by its Tree ({twin['source']} #{twin['id']})")
        return "dup"
    return None


def _code_for(xuid, night):
    import uploads
    return db.xbox_open_code(xuid, night) or uploads.new_code(db.upload_codes_in_use())


def confirm_hours():
    return _int("XBOX_CONFIRM_HOURS", 72)


def store_clip(xuid, mode, clip, now=None):
    """Saves one new Halo clip. Returns (media id, status) or (None, None) if already stored."""
    now = now or _now()
    night, match, players, flag = _where(clip, xuid)
    if not flag and clip.get("seconds_known", True) and clip["seconds"] < MIN_SECONDS:
        flag = "short"
    flag = flag or _dup_check(xuid, clip) or _shared_check(xuid, clip)
    status = _status(mode, flag, clip, players)
    row = {
        "xbox_clip_id": clip["id"], "xbox_title_id": clip["title_id"], "status": status,
        "xbox_flag": flag, "xbox_seen_at": now, "duration_s": round(clip["seconds"], 2),
        "title": clip["caption"] or default_title(clip["game"], match, night),
        "thumbnail_url": clip["thumb"], "game": clip["game"], "game_locked": True,
        "captured_at": clip["start"], "published_at": clip["start"], "night_date": night,
        "night_locked": status == "uploading", "match_id": match["match_id"] if match else None,
        "pov_xuid": xuid, "uploaded_by": xuid, "lang": "en",
    }
    if status == "awaiting_confirm":
        row["confirm_code"] = _code_for(xuid, night)
        row["confirm_expires_at"] = now + dt.timedelta(hours=confirm_hours())
    mid = db.create_xbox_clip(row, [(xuid, "mention")] + players)
    if mid and match:
        db.xbox_link_moment(mid)
    return mid, status


def recheck_outside(xuid, mode, now=None):
    """Infinite clips flagged 'outside' while the night's matches were not stored yet: if a group
    match now covers them, they are offered / published like any other. MCC / Halo 5 clips
    flagged 'outside' by the old rule (no Infinite games that night) are offered now, whatever
    their age. Returns how many."""
    now = now or _now()
    fixed = 0
    for r in db.xbox_owner_rows(xuid, ["xbox_new"]):
        if r["xbox_flag"] == "outside" and r["game"] in ("halo-mcc", "halo-5") and r["captured_at"]:
            clip = {"start": r["captured_at"], "seconds": float(r["duration_s"] or 0), "game": r["game"]}
            night, _, players, _ = _where(clip, xuid)
            flag = "short" if clip["seconds"] < MIN_SECONDS else None
            status = _status(mode, flag, clip, players)
            cols = {"night_date": night, "xbox_flag": flag, "status": status}
            if status == "awaiting_confirm":
                cols["confirm_code"] = _code_for(xuid, night)
                cols["confirm_expires_at"] = now + dt.timedelta(hours=confirm_hours())
            db.xbox_update(r["id"], players=players, **cols)
            fixed += 1
            continue
        if r["xbox_flag"] != "outside" or r["game"] != "halo-infinite" or not r["captured_at"] \
                or now - r["added_at"] > dt.timedelta(days=RECHECK_DAYS):
            continue
        clip = {"start": r["captured_at"], "seconds": float(r["duration_s"] or 0), "game": r["game"]}
        clip["end"] = clip["start"] + dt.timedelta(seconds=clip["seconds"])
        night, match, players, flag = _where(clip, xuid)
        if flag:
            continue
        flag = "short" if clip["seconds"] < MIN_SECONDS else None
        status = status_for(mode, flag)
        cols = {"night_date": night, "match_id": match["match_id"], "xbox_flag": flag,
                "status": status,
                "title": default_title(r["game"], match, night)}
        if status == "awaiting_confirm":
            cols["confirm_code"] = _code_for(xuid, night)
            cols["confirm_expires_at"] = now + dt.timedelta(hours=confirm_hours())
        db.xbox_update(r["id"], players=players, **cols)
        db.xbox_link_moment(r["id"])
        fixed += 1
    return fixed


def process_owner(xuid, mode, raw_clips, now=None, dry_run=False):
    """One Tree's listing -> stored rows. Returns (summary, {clip id: download uri})."""
    now = now or _now()
    clips = [clip_from(c) for c in raw_clips or []]
    halo = [c for c in clips if c["game"] and c["id"] and c["start"] and published(c["state"])]
    uris = {c["id"]: c["uri"] for c in halo if c["uri"]}
    summary = {"clips": len(clips), "halo": len(halo), "new": 0, "auto": 0, "offered": 0,
               "flagged": 0, "rechecked": 0}
    known = db.xbox_known([c["id"] for c in halo]) if halo else {}
    if dry_run:
        summary["new"] = sum(1 for c in halo if c["id"] not in known)
        return summary, uris
    db.xbox_touch(list(known), now)
    if mode != "off":
        for c in sorted(halo, key=lambda c: c["start"]):
            if c["id"] in known or now - c["end"] < MIN_AGE:
                continue
            mid, status = store_clip(xuid, mode, c, now)
            if not mid:
                continue
            summary["new"] += 1
            key = {"uploading": "auto", "awaiting_confirm": "offered"}.get(status, "flagged")
            summary[key] += 1
        summary["rechecked"] = recheck_outside(xuid, mode, now)
    return summary, uris


def describe(name, raw_clips, now, recent_hours=48):
    """One line for the dry run: what Xbox listed for a Tree, so a missing clip can be explained
    (other game, not uploaded to the cloud yet, state, age)."""
    from collections import Counter
    clips = [clip_from(c) for c in raw_clips or []]
    if not clips:
        return f"{name}: no clips listed"
    newest = max((c["start"] for c in clips if c["start"]), default=None)
    titles = Counter(c["title_name"] or "?" for c in clips).most_common(6)
    states = Counter(str(c["state"]) for c in clips)
    sources = Counter(c["source"] for c in clips)
    recent = [c for c in clips if c["start"] and now - c["start"] <= dt.timedelta(hours=recent_hours)]
    line = (f"{name}: {len(clips)} clips · newest {newest:%Y-%m-%d %H:%M} UTC · "
            f"{', '.join(f'{t} ({n})' for t, n in titles)} · states {dict(states)} · "
            f"from {dict(sources)}")
    if recent:
        line += " · last 48 h: " + "; ".join(
            f"{c['title_name']} {c['start']:%m-%d %H:%M} {c['seconds']:.0f}s "
            f"{'HALO' if c['game'] else 'other'}/{c['state']}" for c in recent[:8])
    return line


MEDIAHUB = "https://mediahub.xboxlive.com/gameclips/search"


def probe_own(auth, http=requests):
    """Dry run only: asks every Xbox capture service for the bot account's OWN clips (its owner
    sees all of them, private or not), to find where recent clips live when the usual listing
    stops early. Lines like 'me/clips c1: 200 · 4 clips · newest …'. Never raises."""
    def head(contract):
        return {"Authorization": auth, "x-xbl-contract-version": str(contract),
                "Accept": "application/json", "Accept-Language": "en-US"}

    def sums(items):
        when = [parse_when(i.get("dateRecorded") or i.get("uploadDate")) for i in items]
        when = [w for w in when if w]
        newest = f"{max(when):%Y-%m-%d %H:%M} UTC" if when else "—"
        titles = sorted({i.get("titleName") or "?" for i in items})[:6]
        return f"{len(items)} clips · newest {newest} · {', '.join(titles)}"

    out = []
    xuid = None
    try:
        r = http.get("https://profile.xboxlive.com/users/me/profile/settings",
                     params={"settings": "Gamertag"}, headers=head(2), timeout=30)
        xuid = ((r.json() or {}).get("profileUsers") or [{}])[0].get("id") if r.status_code == 200 else None
        out.append(f"own account: profile HTTP {r.status_code}, xuid {xuid}")
    except Exception as e:  # noqa: BLE001
        out.append(f"own account: profile failed {type(e).__name__}")
    calls = [("me/clips c1", "GET", "https://gameclipsmetadata.xboxlive.com/users/me/clips", 1, None),
             ("me/clips c2", "GET", "https://gameclipsmetadata.xboxlive.com/users/me/clips", 2, None),
             ("me/clips c3", "GET", "https://gameclipsmetadata.xboxlive.com/users/me/clips", 3, None)]
    if xuid:
        calls += [("xuid/clips c2", "GET", CLIPS_URL.format(xuid=xuid), 2, None),
                  ("mediahub c3", "POST", MEDIAHUB, 3,
                   {"max": 100, "skip": 0, "query": f"OwnerXuid eq {xuid}"}),
                  ("mediahub c3 by date", "POST", MEDIAHUB, 3,
                   {"max": 100, "skip": 0, "query": f"OwnerXuid eq {xuid}",
                    "orderby": "DateRecorded desc"})]
    for name, method, url, contract, body in calls:
        try:
            if method == "GET":
                r = http.get(url, params={"maxItems": MAX_ITEMS}, headers=head(contract), timeout=30)
            else:
                r = http.post(url, json=body, headers=head(contract), timeout=30)
            data = r.json() if r.status_code == 200 else {}
            items = []
            for key in ("gameClips", "values", "results"):
                if isinstance((data or {}).get(key), list):
                    items = data[key]
                    break
            out.append(f"{name}: HTTP {r.status_code} · {sums(items)}")
        except Exception as e:  # noqa: BLE001
            out.append(f"{name}: failed {type(e).__name__}: {str(e)[:80]}")
    if xuid:
        out += probe_by_title(xuid, head, sums, http)
    for line in out:
        log(line)
    return out


def probe_by_title(xuid, head, sums, http=requests):
    """Dry run only: our Halos from the account's title history (real titleId and SCID), and
    their clips asked per game three ways (title, SCID, mediahub filtered by title)."""
    out = []
    try:
        r = http.get(f"https://titlehub.xboxlive.com/users/xuid({xuid})/titles/titlehistory/"
                     "decoration/scid,detail", params={"maxItems": 200}, headers=head(2), timeout=30)
        titles = (r.json() or {}).get("titles") or [] if r.status_code == 200 else []
        out.append(f"titlehub: HTTP {r.status_code} · {len(titles)} titles")
    except Exception as e:  # noqa: BLE001
        return out + [f"titlehub failed {type(e).__name__}"]
    halos = [t for t in titles if game_of(t.get("name"))]
    for t in halos:
        tid, scid, name = t.get("titleId"), t.get("serviceConfigId"), t.get("name")
        out.append(f"  {name}: titleId {tid} · scid {scid} · last played "
                   f"{(t.get('titleHistory') or {}).get('lastTimePlayed')}")
        calls = [("title", "GET", f"https://gameclipsmetadata.xboxlive.com/users/xuid({xuid})/titles/{tid}/clips", 1, None),
                 ("title c3", "GET", f"https://gameclipsmetadata.xboxlive.com/users/xuid({xuid})/titles/{tid}/clips", 3, None),
                 ("mediahub title", "POST", MEDIAHUB, 3,
                  {"max": 100, "skip": 0, "query": f"OwnerXuid eq {xuid} and TitleId eq {tid}"})]
        if scid:
            calls.append(("scid", "GET", f"https://gameclipsmetadata.xboxlive.com/users/xuid({xuid})/scids/{scid}/clips", 1, None))
        for label, method, url, contract, body in calls:
            try:
                if method == "GET":
                    r = http.get(url, params={"maxItems": MAX_ITEMS}, headers=head(contract), timeout=30)
                else:
                    r = http.post(url, json=body, headers=head(contract), timeout=30)
                data = r.json() if r.status_code == 200 else {}
                items = next((data[k] for k in ("gameClips", "values", "results")
                              if isinstance((data or {}).get(k), list)), [])
                extra = "" if r.status_code == 200 else f" · {str(getattr(r, 'text', ''))[:120]}"
                out.append(f"    {label}: HTTP {r.status_code} · {sums(items)}{extra}")
            except Exception as e:  # noqa: BLE001
                out.append(f"    {label}: failed {type(e).__name__}: {str(e)[:80]}")
    return out


def _summary(text):
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


# ==============================
# The copy to YouTube
# ==============================
def upload_ready(uris, listed_owners, http=requests, opener=urllib.request.urlopen,
                 sleep=time.sleep):
    """Copies the approved Xbox clips whose fresh link this run got. Returns a summary."""
    import yt_upload
    out = {"uploaded": 0, "failed": 0, "gone": 0, "waiting": 0}
    if not (yt_upload.enabled() and yt_upload.configured()):
        log("YouTube upload is off or not configured: approved clips keep waiting.")
        return dict(out, skipped="youtube off")
    if yt_upload.locked():
        log("YouTube upload is locked (forced private): approved clips keep waiting.")
        return dict(out, skipped="locked")
    max_attempts = _int("YT_MAX_ATTEMPTS", 3)
    rows = db.xbox_to_upload(max_attempts, 200)
    out["waiting"] = len(rows)
    todo = []
    for r in rows:
        if r["xbox_clip_id"] in uris:
            todo.append(r)
        elif r["pov_xuid"] in listed_owners:   # listed fine and the clip is not there any more
            db.xbox_give_up(r["id"], "gone from Xbox before the copy")
            out["gone"] += 1
            _alert(f"Xbox clip #{r['id']} of {r['owner']} disappeared from Xbox before it "
                   "reached YouTube.")
    todo = todo[:_int("XBOX_MAX_UPLOADS", 3)]
    if not todo:
        return out
    public_url = (os.getenv("PUBLIC_URL") or "https://treesinspace.net").strip()
    max_bytes = _int("YT_MAX_MB", 2048) * 1024 * 1024
    token = yt_upload.access_token(http)
    for r in todo:
        row = dict(r, description=r["description"] or f"Recorded on Xbox by {r['owner']}.")
        try:
            path, size = fetch(uris[r["xbox_clip_id"]], max_bytes, opener)
            try:
                vid = yt_upload.upload_path(row, token, public_url, path, size, http, sleep)
            finally:
                os.remove(path)
        except yt_upload.LockedPrivate as e:
            db.yt_failed(r["id"], f"private:{e}")
            yt_upload.lock(str(e), r["id"])
            log(f"#{r['id']}: YouTube made {e} private. Stopping.")
            break
        except Exception as e:
            if yt_upload.quota_error(e):
                log(f"#{r['id']}: stopping, {e!r}")
                break
            out["failed"] += 1
            db.yt_failed(r["id"], f"{type(e).__name__}: {e}")
            log(f"#{r['id']}: failed: {e!r}")
            if r["yt_attempts"] + 1 >= max_attempts:
                db.xbox_give_up(r["id"], f"{type(e).__name__}: {e}")
                _alert(f"Xbox clip #{r['id']} of {r['owner']} could not reach YouTube after "
                       f"{max_attempts} tries: {type(e).__name__}: {str(e)[:200]}")
            continue
        db.xbox_uploaded(r["id"], vid, f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg")
        out["uploaded"] += 1
        log(f"#{r['id']}: {r['owner']}'s clip uploaded as https://youtu.be/{vid}")
    if out["uploaded"]:
        try:
            import clips
            clips.clear_cache()
        except Exception:
            pass
    return out


def _alert(text):
    try:
        import alerts
        alerts.send(text, key="xbox-clips")
    except Exception:
        pass


def run(dry_run=False, auth=None, http=requests, opener=urllib.request.urlopen, now=None):
    """One full pass. auth = Xbox Live header (logs in when None)."""
    if not (enabled() or dry_run):
        log("XBOX_CLIPS is not 1: nothing to do.")
        return {"skipped": "disabled"}
    now = now or _now()
    modes = db.autoclips_modes()
    owners = {x for x, m in modes.items() if m != "off"} | db.xbox_uploading_owners()
    names = {int(x): g for x, g in db.player_names()}
    auth = auth or login()
    total = {"trees": 0, "listed": 0, "halo": 0, "new": 0, "auto": 0, "offered": 0,
             "flagged": 0, "rechecked": 0}
    uris, listed, report = {}, set(), []
    for xuid in sorted(owners):
        raw = list_clips(auth, xuid, http)
        total["trees"] += 1
        if raw is None:
            continue
        if len(raw) < MAX_ITEMS:   # the whole list: a clip missing from it is really gone
            listed.add(xuid)
        total["listed"] += 1
        summary, got = process_owner(xuid, modes.get(xuid, "ask"), raw, now, dry_run)
        uris.update(got)
        for k in ("halo", "new", "auto", "offered", "flagged", "rechecked"):
            total[k] += summary[k]
        if summary["halo"]:
            log(f"{names.get(xuid, xuid)}: {summary}")
        if dry_run:
            report.append(describe(names.get(xuid, str(xuid)), raw, now))
            log(report[-1])
        time.sleep(ACTIVITY_PAUSE_S)   # the activity history allows few calls per minute
    log(f"Listing done: {total}")
    if dry_run and os.getenv("XBOX_PROBE_OWN") != "0":
        report += probe_own(auth, http)
    if dry_run:
        _summary("## What Xbox shows for each Tree (dry run)\n\n" + "\n".join(f"- {r}" for r in report))
        return total
    total["youtube"] = upload_ready(uris, listed, http=http, opener=opener)
    return total


# ==============================
# GroupMe: autoclips! and confirm!/cancel! <code> for Xbox clips
# ==============================
def handle(data, send):
    """autoclips! [on|ask|off]. True if the message was this command."""
    words = (data.get("text") or "").split()
    if not words or dates.fold(words[0]) != COMMAND:
        return False
    arg = dates.fold(" ".join(words[1:])).strip(".!?¡¿ ")
    mode, lang = MODE_WORDS.get(arg, (None, "en"))
    if arg and not mode:
        send(tr("en", "usage"))
        return True
    if not db.enabled():
        send(tr(lang, "off"))
        return True
    import uploads
    xuid, gt = uploads._sender(data.get("sender_id"))
    if xuid is None:
        send(tr(lang, "not_linked"))
        return True
    if not mode:
        current = db.get_autoclips(xuid) or "ask"
        send(tr("en", "mode_now", gt=gt, mode=MODE_NAMES["en"][current]) + "\n"
             + tr("es", "mode_now", gt=gt, mode=MODE_NAMES["es"][current]))
        return True
    db.set_autoclips(xuid, mode)
    send(tr(lang, f"mode_{mode}", gt=gt))
    return True


def decide(rows, confirm, xuid, gt, args, lang, send):
    """confirm!/cancel! <code> [numbers] for a batch of offered Xbox clips."""
    import uploads
    code = rows[0]["confirm_code"]
    waiting = [r for r in rows if r["status"] == "awaiting_confirm"]
    if not waiting:
        send(tr(lang, "expired" if rows[0]["status"] == "expired" else "already", code=code))
        return
    owner = waiting[0]["pov_xuid"]
    if not ((xuid is not None and int(xuid) == int(owner)) or (gt and uploads._key(gt) in uploads.admins())):
        send(tr(lang, "not_yours", code=code, owner=uploads._names([owner])[0]))
        return
    if not confirm:
        db.xbox_decide([r["id"] for r in waiting], "cancelled", by=xuid)
        send(tr(lang, "skipped", code=code))
        return
    picks = picks_from(args, len(waiting))
    if picks is None:
        send(tr(lang, "bad_pick", code=code, n=len(waiting)))
        return
    chosen = [waiting[i] for i in picks] if picks else waiting
    rest = [r for r in waiting if r not in chosen]
    db.xbox_decide([r["id"] for r in chosen], "uploading", by=xuid)
    if rest:
        db.xbox_decide([r["id"] for r in rest], "cancelled", by=xuid)
    night = chosen[0]["night_date"]
    url = nights.night_url(night) if night else f"{nights.public_url()}/media"
    if len(chosen) == 1:
        send(tr(lang, "on_way_one", code=code, url=url))
    else:
        send(tr(lang, "on_way_many", code=code, n=len(chosen), url=url))


# ==============================
# Morning post / ggs: the clips offered to their owners (one line, once)
# ==============================
OFFER_MARK = "Halo clips from Xbox"


def recap_line():
    """'🎮 Halo clips from Xbox: Sinova ×2 [K7] · Dark Samurai112 [M2] → confirm! <code> …'
    or None (never raises)."""
    if not db.enabled():
        return None
    try:
        rows = db.xbox_to_offer()
    except Exception as e:
        log(f"Xbox clips recap line failed: {e!r}")
        return None
    if not rows:
        return None
    parts = [f"{gt}{f' ×{n}' if n > 1 else ''} [{code}]" for code, gt, n in rows]
    example = rows[0][0]
    return (f"🎮 {OFFER_MARK}: {' · '.join(parts)} → confirm! <code> to add them "
            f"(confirm! {example} 1,2 = some · cancel! {example} = none)")


def after_recap(message):
    """Marks the offered clips as mentioned once the recap carrying the 🎮 line was posted."""
    if not message or OFFER_MARK not in message or not db.enabled():
        return 0
    line = next((ln for ln in message.splitlines() if OFFER_MARK in ln), "")
    codes = CODE_IN_LINE.findall(line.split("→")[0])
    try:
        return db.xbox_mark_offered(codes)
    except Exception as e:
        log(f"Could not mark the Xbox clips as offered: {e!r}")
        return 0


# ==============================
# CLI
# ==============================
def status():
    modes = db.autoclips_modes()
    names = {int(x): g for x, g in db.player_names()}
    print(f"Enabled (XBOX_CLIPS=1): {enabled()}")
    for mode in ("auto", "ask", "off"):
        who = sorted((names.get(x, str(x)) for x, m in modes.items() if m == mode), key=str.lower)
        print(f"  {mode}: {len(who)} {', '.join(who) if mode != 'ask' else ''}".rstrip())
    for r in db.xbox_to_upload(_int("YT_MAX_ATTEMPTS", 3), 50):
        print(f"  waiting for YouTube #{r['id']} {r['owner']} {r['title']!r} night {r['night_date']}")
    for code, gt, n in db.xbox_to_offer():
        print(f"  to offer [{code}] {gt} ×{n}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("command", nargs="?", default="run", choices=["run", "status"])
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if not db.enabled():
        print("DATABASE_URL is not set.")
        return 1
    if args.command == "status":
        status()
        return 0
    result = run(dry_run=args.dry_run)
    log(f"Done: {result}")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"# Xbox clips\n\n```\n{result}\n```\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
