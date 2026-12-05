"""The gallery manager at /manage: login by GroupMe code, edit everything in the gallery, upload
captures and YouTube links with a tagging assistant. Plan: claude/treebot-plan-galeria.md
(PR B2, sections 3, 5 and 5b) in the "Trees in space" project.

Login (no passwords, no accounts):
    1. /manage asks for a code: the server stores a 6-digit code (5 minutes) and puts a random
       secret for that browser in its signed session cookie (only its hash is stored).
    2. The member writes `login! 482913` (or `entrar! 482913`) in the GroupMe chat. The bot knows
       their GroupMe ID -> gamertag (Members sheet, iam!) and approves the code for them.
    3. The page, polling every 2 s, collects the code with its secret and gets a signed session
       for 30 days. A code works once and only in the browser that asked for it.

Permissions:
    - every Tree: edit everything of what they uploaded; add Trees and #tags to anything
      (that is how the YouTube channel's videos get tagged); upload captures and YouTube links.
    - admins (MEDIA_ADMINS, same list as upload!): edit, hide, publish and delete anything,
      rename and merge tags.
Every change goes to media_log (before/after) and can be undone from the history.

Images uploaded here: the browser reads the date (EXIF, the Xbox file name or the file date),
shrinks the picture to 2560 px (which also drops EXIF/GPS) and sends it to the server, which makes
the same WebP 1920 px + 480 px thumbnail as upload! (r2.compress) and stores it in R2. Nothing goes
straight from the browser to R2, so the bucket needs no CORS rules.

Videos uploaded here go from the phone straight to R2 (tmp-video/, presigned PUT: they never
pass through Render, which has little memory and a 60 s limit), so the bucket needs a CORS rule
for treesinspace.net (docs/r2-cors.md). The row keeps a 7-day signed download link as its
source_url, which is what the "Upload to YouTube" job (yt_upload.py) downloads, exactly like a
GroupMe video; the site starts that job right away (GH_DISPATCH_TOKEN) and, once the video is on
YouTube, deletes the temporary copy (housekeeping()).

Settings (Render): SESSION_SECRET (required: without it the manager is off), MEDIA_ADMINS,
PORTAL_DAILY_LIMIT (50 uploads per member per day), PORTAL_VIDEO_MAX_MB (1024), the R2_* of r2.py
for images and videos, GH_DISPATCH_TOKEN (optional: start the YouTube job at once).
"""

import datetime as dt
import hashlib
import os
import re
import secrets
import time

import threading

import requests
from flask import Blueprint, jsonify, render_template, request, session

import clips
import dates
import db
import i18n
import nights
import r2

bp = Blueprint("portal", __name__)

LOGIN_WORDS = {"login!": "en", "entrar!": "es"}
CODE_MINUTES = 5
SESSION_DAYS = 30
DEFAULT_DAILY_LIMIT = 50
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
DEFAULT_VIDEO_MB = 1024
VIDEO_TYPES = {"mp4": "video/mp4", "mov": "video/quicktime", "m4v": "video/x-m4v",
               "webm": "video/webm", "mkv": "video/x-matroska"}
PUT_SECONDS = 3 * 3600             # time to send the file from the phone
LINK_SECONDS = 7 * 24 * 3600       # the signed download link the YouTube job uses
RELINK_AFTER = dt.timedelta(days=5)
EDIT_FIELDS = {"title", "description", "notes", "notes_public", "game", "night", "status",
               "players_set", "tags_set"}
ANYONE_FIELDS = {"players_add", "tags_add"}
STATUSES_SET = {"approved", "hidden"}
YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)"
                   r"([A-Za-z0-9_-]{11})")
OEMBED = "https://www.youtube.com/oembed"


def log(msg):
    print(msg, flush=True)


def configured():
    return bool((os.getenv("SESSION_SECRET") or "").strip())


def setup(app):
    """Registers the manager on the Flask app (signed cookie session for 30 days)."""
    secret = (os.getenv("SESSION_SECRET") or "").strip()
    if secret:
        app.secret_key = secret
    app.config.update(
        PERMANENT_SESSION_LIFETIME=dt.timedelta(days=SESSION_DAYS),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=bool(os.getenv("RENDER")),
        MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES + 1024 * 1024,
    )
    app.register_blueprint(bp)


def daily_limit():
    try:
        return max(1, int(os.getenv("PORTAL_DAILY_LIMIT") or DEFAULT_DAILY_LIMIT))
    except ValueError:
        return DEFAULT_DAILY_LIMIT


def video_max_bytes():
    try:
        mb = int(os.getenv("PORTAL_VIDEO_MAX_MB") or DEFAULT_VIDEO_MB)
    except ValueError:
        mb = DEFAULT_VIDEO_MB
    return max(1, mb) * 1024 * 1024


def _hash(nonce):
    return hashlib.sha256(nonce.encode()).hexdigest()


def _now():
    return dt.datetime.now(dt.timezone.utc)


# ==============================
# Who is logged in
# ==============================
def _key(gamertag):
    return "".join((gamertag or "").lower().split())


def is_admin(gamertag):
    import uploads
    return _key(gamertag) in uploads.admins()


def current_user():
    """{xuid, gamertag, admin} of the session, or None."""
    if not configured() or not db.enabled():
        return None
    xuid = session.get("xuid")
    if not xuid:
        return None
    try:
        gt = db.player_gamertag(int(xuid))
    except Exception as e:
        log(f"portal: user lookup failed: {e!r}")
        return None
    if not gt:
        return None
    return {"xuid": int(xuid), "gamertag": gt, "admin": is_admin(gt)}


def can_edit(item, user):
    """Full edit: the uploader or an admin."""
    return bool(user) and (user["admin"] or (item.get("uploaded_by") is not None
                                             and int(item["uploaded_by"]) == user["xuid"]))


def allowed(changes, item, user):
    """None if the user may make these changes to this item, else why not."""
    if not user:
        return "login"
    keys = set(changes)
    if not keys <= EDIT_FIELDS | ANYONE_FIELDS | {"players_remove", "tags_remove"}:
        return "field"
    if keys - ANYONE_FIELDS and not can_edit(item, user):
        return "not_yours"
    status = changes.get("status")
    if status is not None and status not in STATUSES_SET:
        return "status"
    if status == "approved" and item.get("status") not in ("approved", "hidden") \
            and not can_edit(item, user):
        return "not_yours"
    return None


# ==============================
# Login in the chat: login! 482913 / entrar! 482913
# ==============================
def find_login(text):
    """(lang, code) when the message is login!/entrar! <6 digits>, (lang, None) for the word
    alone, (None, None) otherwise."""
    words = (text or "").split()
    if not words:
        return None, None
    lang = LOGIN_WORDS.get(dates.fold(words[0]))
    if not lang:
        return None, None
    code = next((re.sub(r"\D", "", w) for w in words[1:] if re.fullmatch(r"\d{3}\s?\d{3}|\d{6}",
                                                                          w.strip(".,!"))), None)
    if code is None and len(words) >= 3 and re.fullmatch(r"\d{3}", words[1]) \
            and re.fullmatch(r"\d{3}", words[2]):
        code = words[1] + words[2]
    return lang, code


def handle_login(data, send):
    """True if the message was a login! / entrar! (the bot does nothing else with it)."""
    lang, code = find_login(data.get("text"))
    if not lang:
        return False
    if not configured() or not db.enabled():
        send(i18n.t(lang, "login_off"))
        return True
    if not code:
        send(i18n.t(lang, "login_usage", url=f"{nights.public_url()}/manage"))
        return True
    import uploads
    xuid, gt = uploads._sender(data.get("sender_id"))
    if xuid is None:
        send(i18n.t(lang, "not_linked"))
        return True
    try:
        status = db.approve_login(code, xuid)
    except Exception as e:
        log(f"portal: login approval failed: {e!r}")
        send(i18n.t(lang, "login_off"))
        return True
    send(i18n.t(lang, {"ok": "login_ok", "expired": "login_expired"}.get(status, "login_unknown"),
                gamertag=gt))
    return True


# ==============================
# Item JSON for the manager
# ==============================
def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


def manage_item(r, user=None):
    """JSON of one db.media_manage_items() row (with what the viewer may do)."""
    base = clips.item({**r, "notes": r.get("notes"),
                       "players": [{"gamertag": p["gamertag"]} for p in r["players"]],
                       "uploaded_by": r.get("uploader")})
    base.update({
        "status": r["status"], "source": r["source"], "notes": r.get("notes") or "",
        "notes_public": bool(r.get("notes_public")), "night_locked": bool(r.get("night_locked")),
        "match_id": str(r["match_id"]) if r.get("match_id") else None,
        "players": [{"xuid": p["xuid"], "gamertag": p["gamertag"], "origin": p["origin"]}
                    for p in r["players"]],
        "uploader": r.get("uploader"),
        "uploader_xuid": str(r["uploaded_by"]) if r.get("uploaded_by") else None,
        "added": _iso(r.get("added_at")), "updated": _iso(r.get("updated_at")),
        "code": r.get("confirm_code") if r["status"] == "awaiting_confirm" else None,
        "yt_error": r.get("yt_error"),
    })
    if user:
        mine = r.get("uploaded_by") is not None and int(r["uploaded_by"]) == user["xuid"]
        base["mine"] = mine
        base["can_edit"] = user["admin"] or mine
        base["can_delete"] = user["admin"] and r["source"] != "feed"
    return base


def manage_data(user):
    rows = db.media_manage_items()
    games = db.games()
    return {
        "user": user,
        "items": [manage_item(r, user) for r in rows],
        "games": [{"slug": g["slug"], "name": g["name"], "name_es": g["name_es"],
                   "short": g["short"]} for g in games],
        "tags": db.tags_with_counts(),
        "players": [{"xuid": str(x), "gamertag": gt} for x, gt in db.active_players()],
        "nights": [{"date": d.isoformat(), "games": g, "record": f"{w}-{l}" + (f"-{t}" if t else "")}
                   for d, g, w, l, t in db.played_nights()],
        "r2": r2.configured(),
        "daily_limit": daily_limit(),
        "video_max_mb": video_max_bytes() // (1024 * 1024),
    }


# ==============================
# Parsing what the page sends
# ==============================
def _tag_pairs(values):
    """['#Clutch', 'fail'] -> [('clutch', 'Clutch'), ('fail', 'fail')] (same rule as #tags)."""
    out = []
    for v in values or []:
        got = clips.text_tags("#" + str(v).strip().lstrip("#"))
        for pair in got:
            if pair[0] not in {s for s, _ in out}:
                out.append(pair)
    return out


def parse_changes(body, games, players, lang="en", now=None):
    """(changes for db.media_edit, error) from the JSON the page sends."""
    ch = {}
    slugs = {g["slug"] for g in games}
    known = {int(x) for x, _ in players}
    for k in ("title", "description", "notes"):
        if k in body:
            v = " ".join(str(body[k] or "").split()) if k == "title" else str(body[k] or "").strip()
            limit = {"title": 120, "description": 2000, "notes": 2000}[k]
            if k == "title" and not v:
                return None, "empty_title"
            ch[k] = v[:limit]
    if "notes_public" in body:
        ch["notes_public"] = bool(body["notes_public"])
    if "game" in body:
        g = body["game"] or None
        if g is not None and g not in slugs:
            return None, "bad_game"
        ch["game"] = g
    if "night" in body:
        raw = (body["night"] or "").strip()
        if not raw:
            ch["night"] = None
        else:
            got, err = dates.parse_night(raw, now or _now(), "dmy" if lang == "es" else "mdy")
            if not got:
                return None, "future_date" if err == "future" else "bad_date"
            ch["night"] = got
    if "status" in body:
        ch["status"] = body["status"]
    for k in ("players_set", "players_add", "players_remove"):
        if k in body:
            try:
                xs = [int(x) for x in body[k] or []]
            except (TypeError, ValueError):
                return None, "bad_player"
            if any(x not in known for x in xs) and k != "players_remove":
                return None, "bad_player"
            ch[k] = list(dict.fromkeys(xs))
    for k in ("tags_set", "tags_add"):
        if k in body:
            ch[k] = _tag_pairs(body[k])
    if "tags_remove" in body:
        ch["tags_remove"] = [str(s).lower().lstrip("#") for s in body["tags_remove"] or []]
    return ch, None


def youtube_id(url):
    m = YT_ID.search(url or "")
    return m.group(1) if m else None


def oembed(video_id):
    """{title, thumbnail_url, author} of a public or unlisted, embeddable video, or None."""
    try:
        r = requests.get(OEMBED, params={"url": f"https://www.youtube.com/watch?v={video_id}",
                                         "format": "json"}, timeout=10)
    except requests.RequestException as e:
        log(f"portal: oEmbed failed: {e!r}")
        return None
    if r.status_code != 200:
        return None
    try:
        j = r.json()
    except ValueError:
        return None
    return {"title": j.get("title") or "", "thumbnail_url": j.get("thumbnail_url"),
            "author": j.get("author_name") or ""}


def suggest(user, at=None, night=None, lang="en"):
    """What the assistant proposes for a capture taken at `at` (or for a night): the night, the
    Infinite match the member was playing then (its Trees and score) and who played that night."""
    out = {"night": None, "match": None, "players": [], "game": None, "night_info": None}
    when = None
    if at:
        try:
            when = dt.datetime.fromisoformat(str(at).replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=db.CDMX)
        except ValueError:
            when = None
    day = None
    if night:
        day, _ = dates.parse_night(str(night), _now(), "dmy" if lang == "es" else "mdy")
    if day is None and when is not None:
        day = nights.night_of(when)
    if day is None:
        return out
    out["night"] = day.isoformat()
    if when is not None and nights.night_of(when) == day:
        try:
            m = db.upload_match(when, user["xuid"])
        except Exception as e:
            log(f"portal: match lookup failed: {e!r}")
            m = None
        if m:
            out["match"] = {k: m.get(k) for k in ("match_id", "map", "mode", "score")}
            out["players"] = [str(x) for x in m["xuids"]]
            out["game"] = "halo-infinite"
    try:
        row = db.get_night(day)
    except Exception:
        row = None
    if row and (row.get("games") or 0):
        out["night_info"] = {"games": row["games"], "wins": row.get("wins") or 0,
                             "losses": row.get("losses") or 0}
        out["game"] = out["game"] or "halo-infinite"
        if not out["players"]:
            out["players"] = [str(x) for x in db.night_players(day)]
    return out


# ==============================
# Routes
# ==============================
def _lang():
    return "es" if (request.args.get("lang") or request.headers.get("X-Lang") or "") == "es" else "en"


def _err(key, status=400, **kw):
    return jsonify({"error": key, "message": i18n.t(_lang(), "p_" + key, **kw)}), status


def _guard(write=True):
    """(user, None) or (None, error response). Writes need the X-Portal header (a cross-site form
    cannot send it), so a forged form cannot change anything."""
    if not configured() or not db.enabled():
        return None, _err("off", 503)
    if write and request.headers.get("X-Portal") != "1":
        return None, _err("forbidden", 403)
    user = current_user()
    if not user:
        return None, _err("login", 401)
    return user, None


@bp.route("/manage", methods=["GET"])
def manage_view():
    return render_template("manage.html", portal_on=configured() and db.enabled())


@bp.route("/manage/login/start", methods=["POST"])
def login_start():
    if not configured() or not db.enabled():
        return _err("off", 503)
    if request.headers.get("X-Portal") != "1":
        return _err("forbidden", 403)
    nonce = secrets.token_urlsafe(24)
    for _ in range(10):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if db.create_login(code, _hash(nonce), _now() + dt.timedelta(minutes=CODE_MINUTES)):
            break
    else:
        return _err("off", 503)
    session["login"] = {"code": code, "nonce": nonce}
    return jsonify({"code": code, "expires_in": CODE_MINUTES * 60})


@bp.route("/manage/login/poll", methods=["POST"])
def login_poll():
    if not configured() or not db.enabled():
        return _err("off", 503)
    if request.headers.get("X-Portal") != "1":
        return _err("forbidden", 403)
    pending = session.get("login") or {}
    if not pending.get("code"):
        return jsonify({"status": "unknown"})
    status, xuid = db.claim_login(pending["code"], _hash(pending["nonce"]))
    if status == "ok":
        session.pop("login", None)
        session.permanent = True
        session["xuid"] = str(xuid)
        return jsonify({"status": "ok", "user": current_user()})
    if status in ("expired", "unknown"):
        session.pop("login", None)
    return jsonify({"status": status})


@bp.route("/manage/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


@bp.route("/api/manage", methods=["GET"])
def api_manage():
    user, bad = _guard(write=False)
    if bad:
        return bad
    _housekeeping_later()
    try:
        return jsonify(manage_data(user))
    except Exception as e:
        log(f"portal: manager data failed: {e!r}")
        return _err("off", 503)


def _item_json(mid, user):
    row = next((r for r in db.media_manage_items() if r["id"] == mid), None)
    return manage_item(row, user) if row else None


def _xbox_publish(changes, row):
    """An Xbox clip is public only once it is on YouTube: 'publish' queues the copy (the
    workflow "Xbox clips" makes it while Xbox still has the clip)."""
    if changes.get("status") == "approved" and row.get("source") == "xbox" \
            and not row.get("video_id"):
        return dict(changes, status="uploading")
    return changes


def _publish_needs(item_row):
    """An upload! image that was never confirmed has no copy in R2 yet: make it before publishing."""
    if item_row["kind"] == "image" and not item_row.get("r2_key") and item_row.get("source_url") \
            and r2.configured():
        import uploads
        uploads.store_image(item_row)


@bp.route("/api/manage/media/<int:mid>", methods=["POST"])
def edit_item(mid):
    user, bad = _guard()
    if bad:
        return bad
    row = db.media_row(mid)
    if not row:
        return _err("missing", 404)
    body = request.get_json(silent=True) or {}
    changes, error = parse_changes(body, db.games(), db.active_players(), _lang())
    if error:
        return _err(error)
    why = allowed(changes, row, user)
    if why:
        return _err(why, 403)
    if not changes:
        return jsonify({"item": _item_json(mid, user)})
    changes = _xbox_publish(changes, row)
    if changes.get("status") == "approved" and row["status"] != "approved":
        try:
            _publish_needs(row)
        except Exception as e:
            log(f"portal: image copy failed for {mid}: {e!r}")
            return _err("image_failed", 502)
    db.media_edit([mid], changes, user["xuid"])
    clips.clear_cache()
    return jsonify({"item": _item_json(mid, user)})


@bp.route("/api/manage/bulk", methods=["POST"])
def bulk_edit():
    user, bad = _guard()
    if bad:
        return bad
    body = request.get_json(silent=True) or {}
    try:
        ids = [int(x) for x in body.get("ids") or []][:500]
    except (TypeError, ValueError):
        return _err("bad_request")
    changes, error = parse_changes(body.get("changes") or {}, db.games(), db.active_players(),
                                   _lang())
    if error:
        return _err(error)
    if not ids or not changes:
        return _err("bad_request")
    if set(changes) & {"title", "description", "players_set", "tags_set"}:
        return _err("field")
    done, skipped = [], []
    for mid in ids:
        row = db.media_row(mid)
        if not row or allowed(changes, row, user):
            skipped.append(mid)
            continue
        if changes.get("status") == "approved" and row["status"] != "approved":
            try:
                _publish_needs(row)
            except Exception as e:
                log(f"portal: image copy failed for {mid}: {e!r}")
                skipped.append(mid)
                continue
        done.append(mid)
    if done:
        # Xbox clips not on YouTube yet are queued for the copy instead (see _xbox_publish)
        queued = [m for m in done if _xbox_publish(changes, db.media_row(m) or {}) != changes]
        rest = [m for m in done if m not in queued]
        if queued:
            db.media_edit(queued, _xbox_publish(changes, db.media_row(queued[0])), user["xuid"],
                          action="bulk")
        if rest:
            db.media_edit(rest, changes, user["xuid"], action="bulk")
        clips.clear_cache()
    return jsonify({"done": done, "skipped": skipped})


@bp.route("/api/manage/media/<int:mid>/delete", methods=["POST"])
def delete_item(mid):
    user, bad = _guard()
    if bad:
        return bad
    if not user["admin"]:
        return _err("admins_only", 403)
    row = db.media_row(mid)
    if not row:
        return _err("missing", 404)
    if row["source"] == "feed":
        return _err("feed_delete", 400)
    gone = db.media_delete(mid, user["xuid"])
    for key in (gone or {}).get("r2_key"), (gone or {}).get("thumb_key"):
        if key:
            try:
                r2.delete(key)
            except Exception as e:
                log(f"portal: could not delete {key} from R2: {e!r}")
    clips.clear_cache()
    return jsonify({"deleted": mid})


@bp.route("/api/manage/log", methods=["GET"])
def history():
    user, bad = _guard(write=False)
    if bad:
        return bad
    mid = request.args.get("media", type=int)
    rows = db.media_log_entries(media_id=mid, limit=200 if mid is None else 50)
    return jsonify({"log": [{
        "id": r["id"], "media_id": r["media_id"], "gamertag": r["gamertag"], "action": r["action"],
        "before": r["before"], "after": r["after"], "at": _iso(r["at"]),
        "undone": r["undone_at"] is not None, "title": r["title"],
        "can_undo": (r["undone_at"] is None and r["action"] in ("edit", "bulk", "undo")
                     and r["title"] is not None
                     and (user["admin"] or (r["xuid"] is not None and int(r["xuid"]) == user["xuid"]))),
    } for r in rows]})


@bp.route("/api/manage/undo/<int:log_id>", methods=["POST"])
def undo(log_id):
    user, bad = _guard()
    if bad:
        return bad
    entry = db.media_log_entry(log_id)
    if not entry:
        return _err("missing", 404)
    if not user["admin"] and (entry["xuid"] is None or int(entry["xuid"]) != user["xuid"]):
        return _err("not_yours", 403)
    after = db.media_undo(log_id, user["xuid"])
    if after is None:
        return _err("cant_undo")
    clips.clear_cache()
    return jsonify({"item": _item_json(entry["media_id"], user)})


@bp.route("/api/manage/tags", methods=["POST"])
def tags_admin():
    user, bad = _guard()
    if bad:
        return bad
    if not user["admin"]:
        return _err("admins_only", 403)
    body = request.get_json(silent=True) or {}
    op, slug = body.get("op"), str(body.get("slug") or "").lower().lstrip("#")
    if op == "rename":
        pairs = _tag_pairs([body.get("name")])
        if not pairs or pairs[0][0] != slug:
            return _err("rename_same")
        ok = db.tag_rename(slug, pairs[0][1], user["xuid"])
    elif op == "merge":
        into = str(body.get("into") or "").lower().lstrip("#")
        ok = db.tag_merge(slug, into, user["xuid"]) is not None
    else:
        return _err("bad_request")
    if not ok:
        return _err("missing", 404)
    clips.clear_cache()
    return jsonify({"tags": db.tags_with_counts()})


@bp.route("/api/manage/suggest", methods=["GET"])
def api_suggest():
    user, bad = _guard(write=False)
    if bad:
        return bad
    return jsonify(suggest(user, request.args.get("at"), request.args.get("night"), _lang()))


def _new_fields(form, user, lang):
    """(fields, players, tags, error) for a new item from the upload form."""
    games, players = db.games(), db.active_players()
    body = {"title": form.get("title") or "", "description": form.get("description") or "",
            "game": form.get("game") or None, "night": form.get("night") or "",
            "players_add": [x for x in (form.get("players") or "").split(",") if x],
            "tags_add": [x for x in (form.get("tags") or "").split(",") if x]}
    if not body["title"].strip():
        body.pop("title")
    changes, error = parse_changes(body, games, players, lang)
    if error:
        return None, None, None, error
    captured = None
    if form.get("captured_at"):
        try:
            captured = dt.datetime.fromisoformat(form["captured_at"].replace("Z", "+00:00"))
            if captured.tzinfo is None:
                captured = captured.replace(tzinfo=db.CDMX)
            if captured > _now() + dt.timedelta(hours=1):
                captured = None
        except ValueError:
            captured = None
    night = changes.get("night") or (nights.night_of(captured) if captured else None)
    match = None
    if captured and night == nights.night_of(captured):
        try:
            match = db.upload_match(captured, user["xuid"])
        except Exception:
            match = None
    fields = {"title": changes.get("title"), "description": changes.get("description", ""),
              "game": changes.get("game"), "night_date": night,
              "match_id": match["match_id"] if match else None, "captured_at": captured}
    people = list(changes.get("players_add", []))
    if user["xuid"] not in people:
        people.append(user["xuid"])
    return fields, people, changes.get("tags_add", []), None


def _under_limit(user):
    since = _now() - dt.timedelta(days=1)
    return db.portal_uploads_today(user["xuid"], since) < daily_limit()


@bp.route("/api/manage/upload", methods=["POST"])
def upload_image():
    user, bad = _guard()
    if bad:
        return bad
    if not r2.configured():
        return _err("no_r2", 503)
    if not _under_limit(user):
        return _err("limit", 429, n=daily_limit())
    f = request.files.get("file")
    if not f:
        return _err("bad_request")
    data = f.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return _err("too_big")
    lang = _lang()
    fields, people, tags, error = _new_fields(request.form, user, lang)
    if error:
        return _err(error)
    try:
        out = r2.compress(data)
    except Exception as e:
        log(f"portal: not an image: {e!r}")
        return _err("not_image")
    if fields["captured_at"] is None and out.get("taken_at"):
        fields["captured_at"] = out["taken_at"]
        if fields["night_date"] is None:
            fields["night_date"] = nights.night_of(out["taken_at"])
    if fields["night_date"] is None:
        fields["night_date"] = nights.night_of(_now())
    when = fields["captured_at"] or _now()
    base = f"img/{when:%Y/%m}/p{user['xuid'] % 100000}-{int(time.time())}-{secrets.token_hex(4)}"
    try:
        r2.put(f"{base}.webp", out["main"])
        r2.put(f"{base}-t.webp", out["thumb"])
    except Exception as e:
        log(f"portal: R2 upload failed: {e!r}")
        return _err("image_failed", 502)
    if not fields["title"]:
        fields["title"] = f"{i18n.t(lang, 'capture')} · {dates.label(fields['night_date'], lang)}"
    fields.update({"kind": "image", "source": "portal", "r2_key": f"{base}.webp",
                   "thumb_key": f"{base}-t.webp", "width": out["width"], "height": out["height"],
                   "published_at": _now()})
    mid = db.create_portal_media(fields, people, tags, by=user["xuid"])
    clips.clear_cache()
    return jsonify({"item": _item_json(mid, user)})


@bp.route("/api/manage/link", methods=["POST"])
def add_link():
    user, bad = _guard()
    if bad:
        return bad
    form = request.get_json(silent=True) or {}
    vid = youtube_id(form.get("url"))
    if not vid:
        return _err("bad_link")
    existing = db.media_id_for_video(vid)
    if existing:
        return jsonify({"existing": True, "item": _item_json(existing, user)})
    if not _under_limit(user):
        return _err("limit", 429, n=daily_limit())
    info = oembed(vid)
    if info is None:
        return _err("video_private")
    lang = _lang()
    form = {k: (",".join(v) if isinstance(v, list) else v) for k, v in form.items()}
    if not (form.get("title") or "").strip():
        form["title"] = info["title"] or vid
    fields, people, tags, error = _new_fields(form, user, lang)
    if error:
        return _err(error)
    if fields["night_date"] is None:
        return _err("need_night")
    fields.update({"kind": "youtube", "source": "link", "video_id": vid,
                   "thumbnail_url": info["thumbnail_url"], "published_at": _now()})
    mid = db.create_portal_media(fields, people, tags, by=user["xuid"])
    if mid is None:
        return jsonify({"existing": True, "item": _item_json(db.media_id_for_video(vid), user)})
    clips.clear_cache()
    return jsonify({"item": _item_json(mid, user)})


# ==============================
# Videos: phone -> R2 (presigned PUT) -> YouTube (yt_upload.py)
# ==============================
def video_key(xuid, name, now=None):
    """tmp-video/<yyyy/mm>/p<xuid>-<time>-<random>.<ext>, or None for a file that is not a video."""
    ext = (name or "").rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    if ext not in VIDEO_TYPES:
        return None
    now = now or _now()
    return f"tmp-video/{now:%Y/%m}/p{int(xuid) % 100000}-{int(now.timestamp())}-" \
           f"{secrets.token_hex(4)}.{ext}"


def start_youtube_job():
    """Starts the "Upload to YouTube" workflow now instead of waiting for its schedule."""
    token = (os.getenv("GH_DISPATCH_TOKEN") or "").strip()
    if not token:
        return False
    try:
        import scheduler
        scheduler.dispatch(token, workflow="youtube.yml")
        return True
    except Exception as e:
        log(f"portal: could not start Upload to YouTube: {e!r}")
        return False


_house = {"at": 0.0}
_house_lock = threading.Lock()


def housekeeping(force=False):
    """Deletes the R2 copy of portal videos already on YouTube and renews the signed link of
    those still waiting. At most every 10 minutes. Never raises."""
    if not r2.configured() or not db.enabled():
        return
    with _house_lock:
        if not force and time.time() - _house["at"] < 600:
            return
        _house["at"] = time.time()
    try:
        for mid, key, thumb in db.portal_video_cleanup():
            for k in (key, thumb):
                if k:
                    r2.delete(k)
            db.portal_video_forget(mid)
            log(f"portal: video #{mid} is on YouTube, its R2 copy was deleted")
        for mid, key in db.portal_videos_waiting(_now() - RELINK_AFTER):
            db.portal_video_relink(mid, r2.signed_url(key, "GET", LINK_SECONDS))
    except Exception as e:
        log(f"portal: housekeeping failed: {e!r}")


def _housekeeping_later():
    threading.Thread(target=housekeeping, daemon=True).start()


@bp.route("/api/manage/video/start", methods=["POST"])
def video_start():
    """The phone asks where to send a video: a presigned PUT URL to R2 (3 hours)."""
    user, bad = _guard()
    if bad:
        return bad
    if not r2.configured():
        return _err("no_r2", 503)
    if not _under_limit(user):
        return _err("limit", 429, n=daily_limit())
    body = request.get_json(silent=True) or {}
    try:
        size = int(body.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0:
        return _err("bad_request")
    if size > video_max_bytes():
        return _err("video_too_big", mb=video_max_bytes() // (1024 * 1024))
    key = video_key(user["xuid"], body.get("name"))
    if not key:
        return _err("not_video")
    keys = [k for k in session.get("videos") or [] if isinstance(k, str)][-4:] + [key]
    session["videos"] = keys
    _housekeeping_later()
    return jsonify({"key": key, "url": r2.signed_url(key, "PUT", PUT_SECONDS)})


@bp.route("/api/manage/video/finish", methods=["POST"])
def video_finish():
    """The video is in R2: create the gallery item (with the assistant's night, game, Trees and
    tags, and the poster frame the phone made) and start the YouTube job."""
    user, bad = _guard()
    if bad:
        return bad
    key = request.form.get("key") or ""
    if key not in (session.get("videos") or []):
        return _err("forbidden", 403)
    try:
        size = r2.head(key)
    except Exception as e:
        log(f"portal: R2 HEAD failed: {e!r}")
        return _err("image_failed", 502)
    if not size:
        return _err("video_missing")
    if size > video_max_bytes():
        r2.delete(key)
        return _err("video_too_big", mb=video_max_bytes() // (1024 * 1024))
    lang = _lang()
    fields, people, tags, error = _new_fields(request.form, user, lang)
    if error:
        return _err(error)
    if fields["night_date"] is None:
        fields["night_date"] = nights.night_of(fields["captured_at"] or _now())
    thumb = None
    poster = request.files.get("poster")
    if poster:
        try:
            out = r2.compress(poster.read(MAX_UPLOAD_BYTES))
            thumb = key.rsplit(".", 1)[0] + "-poster.webp"
            r2.put(thumb, out["main"])
            fields.update({"width": out["width"], "height": out["height"]})
        except Exception as e:
            log(f"portal: poster skipped: {e!r}")
            thumb = None
    if not fields["title"]:
        fields["title"] = f"{i18n.t(lang, 'clip')} · {dates.label(fields['night_date'], lang)}"
    fields.update({"kind": "video", "source": "portal", "r2_key": key, "thumb_key": thumb,
                   "source_url": r2.signed_url(key, "GET", LINK_SECONDS),
                   "preview_url": r2.url_for(thumb) if thumb else None,
                   "published_at": _now()})
    mid = db.create_portal_media(fields, people, tags, by=user["xuid"])
    session["videos"] = [k for k in session.get("videos") or [] if k != key]
    clips.clear_cache()
    started = start_youtube_job()
    return jsonify({"item": _item_json(mid, user), "youtube_started": started})
