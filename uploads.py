"""upload! / subir!: the Trees add clips and captures to the gallery from the GroupMe chat.

    [video or photo] upload! Killtacular 🔥 @Hidan night monday game mcc #clutch
    [video o foto]   subir! Killtacular 🔥 @Hidan noche lunes juego halo 5 #fail
    (or as a reply to a photo/video already in the chat: the bot keeps those for 30 days,
     migration 017, because GroupMe's reply carries only the id of the message answered)

Everything after the command is optional: with nothing else the bot fills it in (who sent it,
the night from the message time, the Infinite match the sender was playing then and its Trees,
Halo Infinite as the game, a title like "Breaker · Capture the Flag · Mon Dec 1"). The command word
decides the language of every answer about that upload and how plain numbers in dates read
(upload! month/day, subir! day/month). Dates: see dates.py.

Nothing is published until its author (or a MEDIA_ADMINS admin) says confirm! / confirmar!
(cancel! / cancelar! drops it). The bot answers with a summary and a code ([K7]); replying to that
summary with night <date>, game <name>, title <text>, @mentions or #tags fixes it. A reply with
just confirm! / ok / sí confirms it. Unconfirmed uploads expire after UPLOAD_CONFIRM_HOURS (24)
and are never published.

On confirm!, photos are copied from GroupMe to Cloudflare R2 as WebP (r2.py, 1920 px + 480 px
thumbnail, no original kept); videos stay on GroupMe's servers until yt_upload.py (workflow "Upload to
YouTube", when YOUTUBE_AUTO_UPLOAD=1) copies them to the channel.

A video sent to the chat WITHOUT upload! (e.g. shared from the Xbox app on the phone) is
spotted too (CLIP_SPOTTING, OFF by default since Dec 2026; CLIP_SPOTTING=1 turns it on): if the sender is a Tree (iam!) whose autoclips! is not
off, the bot answers one short line with a code, filled in like an upload! with nothing else
("Halo clip? Ready to add it to TreesTV [K7]"). A reply "ok" (or confirm!) publishes it; ignored,
it expires like any upload and is never reminded in the recap (it may just be a meme). Photos
are never spotted.

Xbox twins: a Tree's video sent to GroupMe within XBOX_TWIN_HOURS (36) of one of their Xbox clips
that is offered / going up / on the channel is most likely the same clip (xbox_clips.py
imports MCC and Halo 5 clips by itself). When exactly one such clip exists: a spotted video is
left alone; upload! says the clip is already there, unless the Xbox clip was only offered (then
the GroupMe copy wins and the offer is withdrawn). The other way round, see
xbox_clips._shared_check.

The bot is stateless between messages: what is waiting lives in the media table
(status 'awaiting_confirm', migration 013).
"""

import datetime as dt
import os
import re
import secrets

import requests

import clips
import dates
import db
import i18n
import nights
import r2

COMMANDS = {"upload!": "en", "subir!": "es"}
CONFIRM_WORDS = {"confirm!": "en", "confirmar!": "es", "confirmo!": "es"}
CANCEL_WORDS = {"cancel!": "en", "cancelar!": "es"}
# Only in a reply to the bot's summary (a plain "ok" in the chat means nothing)
REPLY_YES = {"confirm", "confirmar", "confirmo", "ok", "okay", "yes", "si", "sip", "dale", "va",
             "listo", "👍", "✅"}
REPLY_NO = {"cancel", "cancelar", "no", "nope", "borra", "delete"}
NIGHT_WORDS = {"night", "noche"}
GAME_WORDS = {"game", "juego"}
TITLE_WORDS = {"title", "titulo"}
KEYWORDS = NIGHT_WORDS | GAME_WORDS | TITLE_WORDS
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_DIGITS = "23456789"
CODE_RE = re.compile(r"^\[?([A-HJ-NP-Z][2-9])\]?[.,!]?$", re.I)
PROMPT_RE = re.compile(r"(?:Ready to add|Listo para agregar)[^\[\n]*\[([A-HJ-NP-Z][2-9])\]")
DEFAULT_ADMINS = "Hidan MX,Man Of War,Vinndicationn,Hmmvvee98"
DEFAULT_GAME = "halo-infinite"
GAME_NAMES = {"halo-infinite": "Halo Infinite", "halo-mcc": "Halo MCC", "halo-5": "Halo 5"}
MAX_TITLE = 120
URL_RE = re.compile(r"^(?:https?://|www\.)\S+$", re.I)
MAX_IMAGE_BYTES = 25 * 1024 * 1024


def log(msg):
    print(msg, flush=True)


def confirm_hours():
    try:
        return max(1, int(os.getenv("UPLOAD_CONFIRM_HOURS") or 24))
    except ValueError:
        return 24


def _key(gamertag):
    return "".join((gamertag or "").lower().split())


def admins():
    return {_key(g) for g in (os.getenv("MEDIA_ADMINS") or DEFAULT_ADMINS).split(",") if g.strip()}


def _now():
    return dt.datetime.now(dt.timezone.utc)


# ==============================
# Parsing (pure)
# ==============================
def strip_spans(text, loci):
    """(text without the @mention spans, [the removed span texts]). GroupMe's loci are
    [start, length] in UTF-16 code units (JavaScript string positions)."""
    raw = (text or "").encode("utf-16-le")
    cut, names = [], []
    for start, length in sorted((int(a), int(b)) for a, b in (loci or [])):
        cut.append((start * 2, (start + length) * 2))
    out, pos = b"", 0
    for a, b in cut:
        if a < pos:
            continue
        out += raw[pos:a] + b" \x00"
        names.append(raw[a:b].decode("utf-16-le", "replace").strip())
        pos = b
    out += raw[pos:]
    return out.decode("utf-16-le", "replace"), names


def _boundary(word):
    return word.startswith(("#", "@")) or dates.fold(word).rstrip(":") in KEYWORDS


def _span(words, limit=5):
    out = []
    for w in words[:limit]:
        if _boundary(w):
            break
        out.append(w)
    return out


def _game_of(phrase, games):
    f = dates.fold(phrase).strip(".,;:!?")
    for g in games:
        names = {dates.fold(a) for a in g.get("aliases", [])}
        names |= {dates.fold(g["slug"].replace("-", " ")), dates.fold(g["name"]),
                  dates.fold(g.get("short", "")), dates.fold(g.get("name_es", ""))}
        if f in names:
            return g["slug"]
    return None


def _is_tag(word):
    return bool(clips.HASHTAG.match(word)) and word.startswith("#")


def _is_url(word):
    """GroupMe puts the attachment's own link (v.groupme.com / i.groupme.com) in the text of a
    photo or video message; links are never part of a title."""
    return bool(URL_RE.match(word.strip("<>()[]")))


def parse_fields(text, now, lang, games):
    """What the text of an upload (or of a correction) says:
    {title_words, title, night, game, tags [(slug, name)], at [words after @], error (key, text)}."""
    order = "dmy" if lang == "es" else "mdy"
    words = (text or "").split()
    out = {"title_words": [], "title": None, "night": None, "game": None,
           "tags": clips.text_tags(text), "at": [], "error": None}
    i = 0
    while i < len(words):
        w = words[i]
        f = dates.fold(w).rstrip(":")
        rest = words[i + 1:]
        if f in NIGHT_WORDS and rest:
            span = _span(rest)
            hit = future = None
            for k in range(len(span), 0, -1):         # the longest date wins ("dec 1 2025")
                got, err = dates.parse_night(" ".join(span[:k]), now, order)
                if got:
                    hit = (got, k)
                    break
                if err == "future":
                    future = " ".join(span[:k])
                    break
            if hit:
                out["night"] = hit[0]
                i += 1 + hit[1]
                continue
            if future or (span and dates.looks_like_date(span[0])):
                out["error"] = ("future_date", future) if future else ("bad_date", " ".join(span))
                i += 1 + len(span)
                continue
        elif f in GAME_WORDS and rest:
            span = _span(rest)
            hit = next(((slug, k) for k in range(len(span), 0, -1)
                        if (slug := _game_of(" ".join(span[:k]), games))), None)
            if hit:
                out["game"] = hit[0]
                i += 1 + hit[1]
                continue
            if len(span) == 1 and (len(rest) == 1 or _boundary(rest[1])):
                out["error"] = ("bad_game", span[0])
                i += 2
                continue
        elif f in TITLE_WORDS and rest:
            span = []
            for x in rest:
                if dates.fold(x).rstrip(":") in KEYWORDS or _is_tag(x):
                    break
                if not _is_url(x):
                    span.append(x)
            if span:
                out["title"] = _clean_title(" ".join(span))
                i += 1 + len(span)
                continue
        if w.startswith("@") and len(w) > 1:
            out["at"].append(w[1:].strip(".,;:!?"))
            i += 1
            continue
        if _is_tag(w) or _is_url(w):
            i += 1
            continue
        out["title_words"].append(w)
        i += 1
    return out


def _clean_title(text):
    text = " ".join((text or "").split()).strip(" -–—·:|,;")
    return text[:MAX_TITLE]


def find_command(text):
    """(language, text without the command word) when upload!/subir! is the first or last word."""
    words = (text or "").split()
    if not words:
        return None, None
    for idx in (0, len(words) - 1):
        lang = COMMANDS.get(dates.fold(words[idx]))
        if lang:
            return lang, " ".join(words[:idx] + words[idx + 1:])
    return None, None


def media_items(attachments):
    """[{kind, source_url, preview_url, attachment}] for the photos and videos of a message."""
    out = []
    for i, a in enumerate(attachments or []):
        kind = a.get("type")
        url = (a.get("url") or "").strip()
        if kind == "image" and url.startswith("https://"):
            out.append({"kind": "image", "source_url": url, "preview_url": None, "attachment": i})
        elif kind == "video" and url.startswith("https://"):
            out.append({"kind": "video", "source_url": url,
                        "preview_url": a.get("preview_url"), "attachment": i})
    return out


def _attachment(attachments, kind):
    return next((a for a in attachments or [] if a.get("type") == kind), None)


def resolve_people(mention_ids, at_words, groupme_map, players):
    """([xuid] of the people named, [names it could not link]). mention_ids are GroupMe user ids
    (real @mentions); at_words are typed '@names' (gamertag or a unique start of one)."""
    keys = {}
    for xuid, gt in players:
        keys.setdefault(_key(gt), int(xuid))
    found, unknown = [], []
    for uid, label in mention_ids:
        gt = groupme_map.get(str(uid))
        x = keys.get(_key(gt)) if gt else None
        if x is None:
            unknown.append(label or "?")
        elif x not in found:
            found.append(x)
    for w in at_words:
        k = _key(w)
        x = keys.get(k)
        if x is None and len(k) >= 3:
            starts = {v for kk, v in keys.items() if kk.startswith(k)}
            x = starts.pop() if len(starts) == 1 else None
        if x is None:
            unknown.append("@" + w)
        elif x not in found:
            found.append(x)
    return found, unknown


def new_code(in_use):
    for _ in range(50):
        code = secrets.choice(CODE_LETTERS) + secrets.choice(CODE_DIGITS)
        if code not in in_use:
            return code
    free = [a + d for a in CODE_LETTERS for d in CODE_DIGITS if a + d not in in_use]
    if not free:
        raise RuntimeError("no free upload codes")
    return secrets.choice(free)


def record_text(night_row, lang):
    w, l, t = (night_row.get(k) or 0 for k in ("wins", "losses", "ties"))
    letters = ("G", "P", "E") if lang == "es" else ("W", "L", "T")
    out = f"{w}{letters[0]}-{l}{letters[1]}"
    return out + (f"-{t}{letters[2]}" if t else "")


def default_title(kinds, match, night, lang):
    day = dates.label(night, lang)
    if match and match.get("map"):
        return " · ".join(x for x in (match["map"], match.get("mode"), day) if x)
    what = i18n.t(lang, "capture" if all(k == "image" for k in kinds) else "clip")
    return f"{what} · {day}"


def prompt_text(code, lang, kinds, title, game, night, night_row, match, names, tags, hours):
    """The bot's summary that asks for confirm! (PROMPT_RE finds its code)."""
    icon = "📸" if all(k == "image" for k in kinds) else ("🎬" if all(k != "image" for k in kinds)
                                                         else "🎬📸")
    files = f"{i18n.t(lang, 'files', n=len(kinds))} " if len(kinds) > 1 else ""
    head = f"{icon} {i18n.t(lang, 'ready')} {files}[{code}]: “{title}”"
    games = (night_row or {}).get("games") or 0
    if games == 1:
        summary = i18n.t(lang, "night_one_game", record=record_text(night_row, lang))
    elif games:
        summary = i18n.t(lang, "night_games", n=games, record=record_text(night_row, lang))
    else:
        summary = i18n.t(lang, "night_no_games")
    parts = [GAME_NAMES.get(game, game or "?"),
             f"{i18n.t(lang, 'night', day=dates.label(night, lang))} ({summary})"]
    if match and match.get("map"):
        parts.append(" ".join(x for x in (match["map"], match.get("mode"), match.get("score")) if x))
    if names:
        parts.append(i18n.t(lang, "with", names=", ".join(names)))
    if tags:
        parts.append(" ".join(f"#{s}" for s in tags))
    return f"{head}\n{' · '.join(parts)}\n{i18n.t(lang, 'howto', hours=hours)}"


# ==============================
# Talking to GroupMe and the database
# ==============================
def _sender(sender_id):
    """(xuid, gamertag) of the GroupMe user, or (None, None) if they never said iam!."""
    import sheets
    gt = sheets.groupme_gamertags().get(str(sender_id))
    if not gt:
        return None, None
    for xuid, name in db.player_names():
        if _key(name) == _key(gt):
            return int(xuid), name
    return None, gt


def _names(xuids):
    by = {int(x): gt for x, gt in db.player_names()}
    return sorted((by.get(int(x), str(x)) for x in xuids), key=str.lower)


def _match_for(group):
    first = group[0]
    when = first.get("published_at")
    if not when or first["night_date"] != nights.night_of(when) or not first.get("uploaded_by"):
        return None
    try:
        return db.upload_match(when, first["uploaded_by"])
    except Exception as e:
        log(f"upload: match lookup failed: {e!r}")
        return None


def group_prompt(group):
    """The summary of one upload as stored."""
    first = group[0]
    lang = first["lang"] or "en"
    try:
        night_row = db.get_night(first["night_date"])
    except Exception:
        night_row = None
    xuids = [x for x, _ in first["players"]]
    return prompt_text(first["confirm_code"], lang, [g["kind"] for g in group], first["title"],
                       first["game"], first["night_date"], night_row, _match_for(group),
                       _names(xuids), first["tags"], confirm_hours())


def remember_prompt(text, message_id):
    """Called with the bot's own messages: stores the id of an upload summary."""
    m = PROMPT_RE.search(text or "")
    if not m or not message_id or not db.enabled():
        return False
    try:
        return db.set_upload_prompt(m.group(1), message_id) > 0
    except Exception as e:
        log(f"upload: could not remember the prompt id: {e!r}")
        return False


def _when(data):
    try:
        return dt.datetime.fromtimestamp(int(data["created_at"]), dt.timezone.utc)
    except (KeyError, TypeError, ValueError):
        return _now()


def remember_media(data):
    """Keeps every chat message with a photo or video (30 days), so upload! sent later as a
    reply to it can find the files (GroupMe's reply only carries the id). Never raises."""
    if not media_items(data.get("attachments")) or not data.get("id") or not db.enabled():
        return False
    try:
        db.remember_groupme_media(data["id"], data.get("sender_id") or "", data.get("name") or "",
                                  _when(data), data.get("text") or "", data.get("attachments") or [])
        return True
    except Exception as e:
        log(f"upload: could not remember a chat photo/video: {e!r}")
        return False


def _replied_media(atts):
    """The stored message a reply points to, if it had photos or videos: (message, items)."""
    reply = _attachment(atts, "reply")
    if not reply or not reply.get("reply_id") or not db.enabled():
        return None, []
    try:
        msg = db.groupme_media(reply["reply_id"])
    except Exception as e:
        log(f"upload: replied message lookup failed: {e!r}")
        return None, []
    if not msg:
        return None, []
    return msg, media_items(msg["attachments"])


def spotting_enabled():
    return (os.getenv("CLIP_SPOTTING") or "0").strip().lower() in ("1", "on", "true", "yes")


def twin_hours():
    try:
        return float(os.getenv("XBOX_TWIN_HOURS") or 36)
    except ValueError:
        return 36.0


def _xbox_twin(xuid, when):
    """The Xbox clip this video is probably a copy of (db.xbox_shared_twin), never raises."""
    try:
        return db.xbox_shared_twin(xuid, when, before_h=twin_hours())
    except Exception as e:
        log(f"upload: Xbox twin lookup failed: {e!r}")
        return None


def _other_command(text):
    """True when the message carries some other bot command (word ending in '!')."""
    return any(len(w) > 1 and w.endswith("!") for w in (text or "").split())


def _plain_title(text):
    words = [w for w in (text or "").split() if not _is_url(w)]
    return _clean_title(" ".join(words))


def _spotted_game(text, games):
    """A game named in the text of a spotted video (\"mcc\", \"halo 5\"...), or None."""
    words = (text or "").split()
    for size in (4, 3, 2, 1):
        for i in range(len(words) - size + 1):
            g = _game_of(" ".join(words[i:i + size]), games)
            if g:
                return g
    return None


def _spot(data, send):
    """A video sent with no command: offer it (see the module docstring). True if offered."""
    if not spotting_enabled() or _other_command(data.get("text")):
        return False
    items = [i for i in media_items(data.get("attachments")) if i["kind"] == "video"]
    if not items or not db.enabled():
        return False
    try:
        db.expire_uploads()
        xuid, _gt = _sender(data.get("sender_id"))
        if xuid is None or (db.get_autoclips(xuid) or "ask") == "off":
            return False
        when = _when(data)
        if _xbox_twin(xuid, when):
            log(f"upload: spotted video from {xuid} is an Xbox clip already handled")
            return False
        night = nights.night_of(when)
        match = db.upload_match(when, xuid)
        players = [(x, "night") for x in match["xuids"]] if match else []
        if xuid not in {int(x) for x, _ in players}:
            players.append((xuid, "mention"))
        text = data.get("text") or ""
        game = _spotted_game(text, db.games()) or DEFAULT_GAME
        if game != DEFAULT_GAME:          # stored match times are Halo Infinite only
            match, players = None, [(xuid, "mention")]
        title = _plain_title(text) or default_title([i["kind"] for i in items], match, night, "en")
        code = new_code(db.upload_codes_in_use())
        common = {
            "title": title, "game": game, "night_date": night,
            "match_id": match["match_id"] if match else None,
            "captured_at": when, "published_at": when, "uploaded_by": xuid, "lang": "en",
            "confirm_code": code, "confirm_expires_at": _now() + dt.timedelta(hours=confirm_hours()),
            "groupme_message_id": data.get("id") or f"{data.get('sender_id')}-{int(when.timestamp())}",
        }
        if not db.create_upload(items, common, players, []):
            return False          # GroupMe retried the callback: already offered
        db.mark_uploads_reminded([code])     # never in the recap's ⏳ line: it may be a meme
    except Exception as e:
        log(f"upload: spotting a video failed: {e!r}")
        return False
    send(i18n.t("en", "spotted", code=code, title=title, hours=confirm_hours()))
    return True


def handle(data, send):
    """Handles upload!/subir!, confirm!/cancel! and replies to the bot's summaries.
    True if the message was about an upload (the bot then does nothing else with it)."""
    text = data.get("text") or ""
    atts = data.get("attachments") or []
    remember_media(data)
    lang, _ = find_command(text)
    words = text.split()
    first = dates.fold(words[0]) if words else ""
    if lang:
        _upload(data, lang, send)
        return True
    if first in CONFIRM_WORDS or first in CANCEL_WORDS:
        _decide(data, first in CONFIRM_WORDS, CONFIRM_WORDS.get(first) or CANCEL_WORDS[first],
                words[1:], send)
        return True
    reply = _attachment(atts, "reply")
    if reply and reply.get("reply_id") and db.enabled():
        try:
            group = db.upload_group(message_id=reply["reply_id"])
        except Exception as e:
            log(f"upload: reply lookup failed: {e!r}")
            return False
        if group:
            return _reply(data, group, send)
    return _spot(data, send)


def _guard_db(lang, send):
    if not db.enabled():
        send(i18n.t(lang, "off"))
        return False
    try:
        db.expire_uploads()
    except Exception as e:
        log(f"upload: database unavailable: {e!r}")
        send(i18n.t(lang, "off"))
        return False
    return True


def _upload(data, lang, send):
    if not _guard_db(lang, send):
        return
    atts = data.get("attachments") or []
    items = media_items(atts)
    original = None
    if not items:
        # upload! as a reply to an earlier photo/video: the files of the message it answers
        original, items = _replied_media(atts)
        if not items:
            send(i18n.t(lang, "need_media" if _attachment(atts, "reply") else "usage"))
            return
    xuid, _gt = _sender(data.get("sender_id"))
    if xuid is None:
        send(i18n.t(lang, "not_linked"))
        return
    # the clip happened when it was sent to the chat, not when somebody said upload!
    when = original["created_at"] if original else _when(data)
    author = None
    if original and str(original["sender_id"]) != str(data.get("sender_id")):
        author, _ = _sender(original["sender_id"])
    owner = author or xuid
    twin = _xbox_twin(owner, when) if any(i["kind"] == "video" for i in items) else None
    if twin and twin["status"] in ("uploading", "approved"):
        url = nights.night_url(twin["night_date"]) if twin["night_date"] else \
            f"{nights.public_url()}/media"
        send(i18n.t(lang, "xbox_has_it", url=url,
                    state=i18n.t(lang, "xbox_state_" + twin["status"])))
        return
    if twin:          # only offered from Xbox: this copy wins, the offer is withdrawn
        try:
            db.xbox_update(twin["id"], status="xbox_new", xbox_flag="dup")
        except Exception as e:
            log(f"upload: could not withdraw the Xbox offer: {e!r}")
    mentions = _attachment(atts, "mentions") or {}
    body, labels = strip_spans(data.get("text") or "", mentions.get("loci"))
    _, body = find_command(body)
    fields = parse_fields(body, when, lang, db.games())
    if fields["error"]:
        key, bad = fields["error"]
        send(i18n.t(lang, key, text=bad))
        return
    import sheets
    ids = list(zip(mentions.get("user_ids") or [], labels + [None] * len(mentions.get("user_ids") or [])))
    found, unknown = resolve_people(ids, fields["at"], sheets.groupme_gamertags(), db.player_names())
    night = fields["night"] or nights.night_of(when)
    match = db.upload_match(when, author or xuid) if night == nights.night_of(when) else None
    if found:
        players = [(x, "mention") for x in found]
    elif match:
        players = [(x, "night") for x in match["xuids"]]
    else:
        players = []
    for who in (author, xuid):
        if who is not None and who not in {x for x, _ in players}:
            players.append((who, "mention"))
    title = fields["title"] or _clean_title(" ".join(fields["title_words"])) or \
        default_title([i["kind"] for i in items], match, night, lang)
    if original:
        # upload! as a reply to a video still waiting (e.g. spotted): this upload! replaces it
        db.drop_pending_upload(original["message_id"])
    code = new_code(db.upload_codes_in_use())
    common = {
        "title": title, "game": fields["game"] or DEFAULT_GAME, "night_date": night,
        "match_id": match["match_id"] if match else None, "captured_at": when, "published_at": when,
        "uploaded_by": xuid, "lang": lang, "confirm_code": code,
        "confirm_expires_at": _now() + dt.timedelta(hours=confirm_hours()),
        "groupme_message_id": (original["message_id"] if original else None) or data.get("id")
        or f"{data.get('sender_id')}-{int(when.timestamp())}",
    }
    if not db.create_upload(items, common, players, fields["tags"]):
        if original:     # that photo/video was already uploaded (or spotted): say where it stands
            group = db.upload_group(message_id=original["message_id"])
            if group and group[0]["status"] == "awaiting_confirm":
                send(group_prompt(group))
            elif group:
                url = nights.night_url(group[0]["night_date"]) if group[0]["night_date"] else \
                    f"{nights.public_url()}/media"
                send(i18n.t(group[0]["lang"] or lang, "already", code=group[0]["confirm_code"], url=url))
        return       # the same message again (GroupMe retried the callback)
    group = db.upload_group(code=code)
    msg = group_prompt(group)
    if unknown:
        msg += "\n" + i18n.t(lang, "unknown_people", names=", ".join(unknown))
    send(msg)


def _decide(data, confirm, word_lang, args, send):
    if not _guard_db(word_lang, send):
        return
    xuid, gt = _sender(data.get("sender_id"))
    code = next((CODE_RE.match(a).group(1).upper() for a in args if CODE_RE.match(a)), None)
    reply = _attachment(data.get("attachments"), "reply")
    picks = [a for a in args if not CODE_RE.match(a)]
    if code:
        group = db.upload_group(code=code)
        xbox = None if group and group[0]["status"] == "awaiting_confirm" else db.xbox_batch(code)
        if xbox and (xbox[0]["status"] == "awaiting_confirm" or not group):
            import xbox_clips
            xbox_clips.decide(xbox, confirm, xuid, gt, picks, word_lang, send)
            return
        if not group:
            send(i18n.t(word_lang, "unknown_code", code=code))
            return
    elif reply and reply.get("reply_id") and db.upload_group(message_id=reply["reply_id"]):
        group = db.upload_group(message_id=reply["reply_id"])
    else:
        codes = db.pending_upload_codes(xuid) if xuid is not None else []
        if not codes:
            send(i18n.t(word_lang, "nothing" if xuid is not None else "not_linked"))
            return
        if len(codes) > 1:
            send(i18n.t(word_lang, "which", codes=", ".join(codes)))
            return
        group = db.upload_group(code=codes[0])
        if not group:   # the only thing waiting is a batch of Xbox clips
            import xbox_clips
            xbox_clips.decide(db.xbox_batch(codes[0]), confirm, xuid, gt, picks, word_lang, send)
            return
    _apply(group, confirm, xuid, gt, send)


def _can_edit(group, xuid, gt):
    return (xuid is not None and xuid == group[0]["uploaded_by"]) or (gt and _key(gt) in admins())


def _apply(group, confirm, xuid, gt, send):
    first = group[0]
    lang, code = first["lang"] or "en", first["confirm_code"]
    statuses = {g["status"] for g in group}
    url = nights.night_url(first["night_date"]) if first["night_date"] else f"{nights.public_url()}/media"
    if "awaiting_confirm" not in statuses:
        if "approved" in statuses:
            send(i18n.t(lang, "already", code=code, url=url))
        elif "cancelled" in statuses:
            send(i18n.t(lang, "cancelled", code=code))
        else:
            send(i18n.t(lang, "expired", code=code))
        return
    if not _can_edit(group, xuid, gt):
        send(i18n.t(lang, "not_yours", code=code, owner=_names([first["uploaded_by"]])[0]))
        return
    if not confirm:
        db.finish_upload(first["groupme_message_id"], "cancelled", by=xuid)
        send(i18n.t(lang, "cancelled", code=code))
        return
    for item in group:
        if item["kind"] == "image" and not item.get("r2_key") and r2.configured():
            try:
                store_image(item)
            except Exception as e:
                log(f"upload {code}: image copy failed: {e!r}")
                _alert(f"upload [{code}]: could not copy the picture to R2: "
                       f"{type(e).__name__}: {str(e)[:200]}")
                send(i18n.t(lang, "image_failed", code=code))
                return
    db.finish_upload(first["groupme_message_id"], "approved", by=xuid)
    clips.clear_cache()
    day = dates.label(first["night_date"], lang)
    if len(group) > 1:
        send(i18n.t(lang, "confirmed_many", n=len(group), day=day, url=url))
    else:
        send(i18n.t(lang, "confirmed", day=day, url=url))


def store_image(item):
    """GroupMe picture -> WebP + thumbnail in R2 (r2.compress); saves the keys in the row."""
    r = requests.get(item["source_url"], timeout=30)
    r.raise_for_status()
    if len(r.content) > MAX_IMAGE_BYTES:
        raise ValueError("picture too large")
    out = r2.compress(r.content)
    when = item.get("published_at") or _now()
    base = f"img/{when:%Y/%m}/{item['id']}-{secrets.token_hex(4)}"
    r2.put(f"{base}.webp", out["main"])
    r2.put(f"{base}-t.webp", out["thumb"])
    db.save_upload_image(item["id"], f"{base}.webp", f"{base}-t.webp", out["width"], out["height"])


def _alert(text):
    try:
        import alerts
        alerts.send(text, key="uploads")
    except Exception:
        pass


def _reply(data, group, send):
    """A reply to the bot's summary (or to the original message): yes/no or corrections.
    Returns False when the reply says nothing the bot understands (it is just chat)."""
    first = group[0]
    lang = first["lang"] or "en"
    atts = data.get("attachments") or []
    mentions = _attachment(atts, "mentions") or {}
    body, labels = strip_spans(data.get("text") or "", mentions.get("loci"))
    words = body.split()
    head = dates.fold(words[0]).strip(".,;:!?") if words else ""
    xuid, gt = _sender(data.get("sender_id"))
    if not _can_edit(group, xuid, gt):
        return False      # someone else chatting about the clip: not a command
    if head in REPLY_YES or head in REPLY_NO:
        _apply(group, head in REPLY_YES, xuid, gt, send)
        return True
    if first["status"] != "awaiting_confirm":
        return False
    fields = parse_fields(body, _when(data), lang, db.games())
    ids = list(zip(mentions.get("user_ids") or [], labels + [None] * len(mentions.get("user_ids") or [])))
    wants_people = bool(ids or fields["at"])
    if not (fields["error"] or fields["night"] or fields["game"] or fields["title"]
            or fields["tags"] or wants_people):
        return False
    if fields["error"]:
        key, bad = fields["error"]
        send(i18n.t(lang, key, text=bad))
        return True
    import sheets
    unknown = []
    players = None
    if wants_people:
        found, unknown = resolve_people(ids, fields["at"], sheets.groupme_gamertags(),
                                        db.player_names())
        owner = first["uploaded_by"]
        players = [(x, "mention") for x in found]
        if owner not in found:
            players.append((owner, "mention"))
    match_id = False
    if fields["night"]:
        when = first.get("published_at")
        m = (db.upload_match(when, first["uploaded_by"])
             if when and fields["night"] == nights.night_of(when) else None)
        match_id = m["match_id"] if m else None
    db.update_upload(first["groupme_message_id"], title=fields["title"], game=fields["game"],
                     night=fields["night"], match_id=match_id, players=players,
                     tags=fields["tags"], by=xuid)
    msg = group_prompt(db.upload_group(message_id=first["groupme_message_id"]))
    if unknown:
        msg += "\n" + i18n.t(lang, "unknown_people", names=", ".join(unknown))
    send(msg)
    return True


# ==============================
# Recap line (ggs / 6 am): uploads still waiting, mentioned once
# ==============================
def recap_line():
    """'⏳ 2 uploads waiting for confirm! (K7, M2)' or None (never raises)."""
    if not db.enabled():
        return None
    try:
        codes = db.uploads_to_remind()
    except Exception as e:
        log(f"upload reminder failed: {e!r}")
        return None
    if not codes:
        return None
    n = len(codes)
    return f"⏳ {n} upload{'s' if n != 1 else ''} waiting for confirm! ({', '.join(codes)})"


def after_recap(message):
    """Marks the reminded uploads once the recap with the ⏳ line was posted."""
    if not message or "waiting for confirm!" not in message or not db.enabled():
        return 0
    m = re.search(r"waiting for confirm! \(([^)]*)\)", message)
    codes = [c.strip() for c in m.group(1).split(",")] if m else []
    try:
        return db.mark_uploads_reminded(codes)
    except Exception as e:
        log(f"Could not mark the uploads as reminded: {e!r}")
        return 0
