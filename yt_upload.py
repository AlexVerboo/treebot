"""Uploads the confirmed GroupMe videos of the gallery to the Trees In Space YouTube channel.

    python yt_upload.py            # upload what is waiting (workflow "Upload to YouTube")
    python yt_upload.py --dry-run  # list what would go up, uploads nothing
    python yt_upload.py status     # lock, quota settings and what is waiting
    python yt_upload.py unlock     # clear the "forced private" lock after the audit

A video sent with upload! / subir! and confirmed (uploads.py) stays on GroupMe's servers and is
shown on the site with <video>. This job copies it to the channel with videos.insert (resumable
upload, scope youtube.upload only) and the row becomes a YouTube video (kind 'youtube',
video_id), so the gallery plays it from YouTube and the channel feed (clips.py) finds it already
stored: no duplicate and no second announcement.

Off unless YOUTUBE_AUTO_UPLOAD=1 (repository variable). Credentials, GitHub secrets:
YT_CLIENT_ID, YT_CLIENT_SECRET, YT_UPLOAD_REFRESH_TOKEN (get_youtube_token.py, run once).
Optional: YT_PRIVACY (public | unlisted | private; default public), YT_MAX_PER_RUN (default 3),
YT_MAX_ATTEMPTS (3), YT_MAX_MB (2048).

Quota: every videos.insert costs 1600 units of the 10,000 a day a project gets, so at most 6
uploads a day; the job does a few per run and leaves the rest for the next one.

Audit guard: a project YouTube has not audited gets every API upload locked as private. If a
video comes back private when we asked for public/unlisted, the job stores the lock
(site_snapshots 'youtube_lock'), alerts #bot-alerts and uploads nothing more until
`python yt_upload.py unlock` (the Database workflow task "youtube-unlock").
Guide for the audit form: docs/youtube-audit.md.
"""

import argparse
import json
import os
import re
import sys
import tempfile
import time

import requests

import db

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
GAMING_CATEGORY = "20"
LOCK_KEY = "youtube_lock"
PRIVACIES = ("public", "unlisted", "private")
GAME_NAMES = {"halo-infinite": "Halo Infinite", "halo-mcc": "Halo: The Master Chief Collection",
              "halo-5": "Halo 5: Guardians"}
MAX_TITLE = 100          # YouTube's limit
MAX_DESCRIPTION = 4900   # 5000 bytes, with room
CHUNK = 8 * 1024 * 1024  # 8 MB (a multiple of 256 KB, as YouTube asks)
RETRY_STATUS = {500, 502, 503, 504}


class LockedPrivate(Exception):
    """YouTube made the video private on its own: the API project is not audited yet."""


def log(msg):
    print(msg, flush=True)


def _int(name, default):
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def enabled():
    return (os.getenv("YOUTUBE_AUTO_UPLOAD") or "").strip() == "1"


def credentials():
    return tuple((os.getenv(k) or "").strip()
                 for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_UPLOAD_REFRESH_TOKEN"))


def configured():
    return all(credentials())


def privacy():
    p = (os.getenv("YT_PRIVACY") or "public").strip().lower()
    return p if p in PRIVACIES else "public"


def _alert(text):
    try:
        import alerts
        alerts.send(text, key="youtube-upload")
    except Exception:
        pass


# ==============================
# What goes up
# ==============================
def video_title(row):
    raw = (row.get("title") or "").replace("<", "").replace(">", "")  # YouTube refuses them
    raw = " ".join(w for w in raw.split() if not re.match(r"(?i)^(?:https?://|www\.)", w))
    title = raw or "Trees in Space clip"
    if len(title) > MAX_TITLE:
        title = title[:MAX_TITLE - 1].rstrip() + "…"
    return title


def video_description(row, public_url="https://treesinspace.net"):
    lines = []
    if row.get("description"):
        lines.append(row["description"].strip())
    if row.get("notes") and row.get("notes_public"):
        lines.append(row["notes"].strip())
    if row.get("gamertags"):
        lines.append("Trees: " + ", ".join(row["gamertags"]))
    game = GAME_NAMES.get(row.get("game") or "")
    if game:
        lines.append(game)
    night = row.get("night_date")
    if night:
        lines.append(f"#night {night:%Y-%m-%d}")
        lines.append(f"{public_url.rstrip('/')}/night/{night:%Y-%m-%d}")
    tags = [t for t in row.get("tags") or [] if t]
    if tags:
        lines.append(" ".join(f"#{t}" for t in tags))
    lines.append("Trees in Space · Halo")
    text = "\n\n".join(lines).replace("<", "").replace(">", "")
    return text[:MAX_DESCRIPTION]


def video_tags(row):
    tags = ["Halo", "Trees in Space"]
    game = GAME_NAMES.get(row.get("game") or "")
    if game:
        tags.append(game)
    tags += row.get("gamertags") or []
    tags += row.get("tags") or []
    out, size = [], 0
    for t in tags:   # 500 characters in total
        t = t.replace("<", "").replace(">", "").strip()
        if t and t not in out and size + len(t) + 2 <= 450:
            out.append(t)
            size += len(t) + 2
    return out


def metadata(row, public_url="https://treesinspace.net"):
    return {
        "snippet": {"title": video_title(row), "description": video_description(row, public_url),
                    "tags": video_tags(row), "categoryId": GAMING_CATEGORY},
        "status": {"privacyStatus": privacy(), "selfDeclaredMadeForKids": False,
                   "embeddable": True},
    }


# ==============================
# YouTube
# ==============================
def access_token(http=requests):
    client_id, client_secret, refresh = credentials()
    r = http.post(TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret,
                                   "refresh_token": refresh, "grant_type": "refresh_token"},
                  timeout=30)
    if r.status_code >= 400:
        # invalid_grant = the refresh token expired (7 days while the app is in "Testing")
        # or was revoked: run get_youtube_token.py again and update the secret.
        raise RuntimeError(f"token refresh failed: HTTP {r.status_code} {r.text[:200]}")
    return r.json()["access_token"]


def download(url, max_bytes, http=requests):
    """GroupMe video -> temporary file (streamed). Returns (path, size)."""
    fd, path = tempfile.mkstemp(suffix=".mp4")
    size = 0
    try:
        with os.fdopen(fd, "wb") as f, http.get(url, stream=True, timeout=60) as r:
            r.raise_for_status()
            for chunk in r.iter_content(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError(f"video larger than {max_bytes // (1024 * 1024)} MB")
                f.write(chunk)
    except Exception:
        os.remove(path)
        raise
    if not size:
        os.remove(path)
        raise ValueError("empty video")
    return path, size


def start_session(token, meta, size, http=requests):
    r = http.post(UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
                  headers={"Authorization": f"Bearer {token}",
                           "Content-Type": "application/json; charset=UTF-8",
                           "X-Upload-Content-Length": str(size),
                           "X-Upload-Content-Type": "video/mp4"},
                  data=json.dumps(meta), timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"videos.insert refused: HTTP {r.status_code} {r.text[:300]}")
    return r.headers["Location"]


def _uploaded_until(token, session, size, http):
    r = http.put(session, headers={"Authorization": f"Bearer {token}",
                                   "Content-Range": f"bytes */{size}"}, timeout=60)
    if r.status_code in (200, 201):
        return size, r
    rng = r.headers.get("Range")   # "bytes=0-1234"
    return (int(rng.split("-")[1]) + 1 if rng else 0), None


def send_file(token, session, path, size, http=requests, sleep=time.sleep, tries=5):
    """Sends the file in chunks, resuming after a 5xx / network error. Returns the video resource."""
    offset, failures = 0, 0
    with open(path, "rb") as f:
        while True:
            f.seek(offset)
            data = f.read(CHUNK)
            end = offset + len(data) - 1
            try:
                r = http.put(session, headers={"Authorization": f"Bearer {token}",
                                               "Content-Length": str(len(data)),
                                               "Content-Range": f"bytes {offset}-{end}/{size}"},
                             data=data, timeout=300)
            except requests.exceptions.RequestException as e:
                r, err = None, repr(e)
            else:
                err = f"HTTP {r.status_code}"
            if r is not None and r.status_code in (200, 201):
                return r.json()
            if r is not None and r.status_code == 308:
                rng = r.headers.get("Range")
                offset = int(rng.split("-")[1]) + 1 if rng else 0
                failures = 0
                continue
            if r is not None and r.status_code not in RETRY_STATUS:
                raise RuntimeError(f"upload refused: {err} {r.text[:300]}")
            failures += 1
            if failures > tries:
                raise RuntimeError(f"upload failed after {tries} retries: {err}")
            sleep(min(60, 2 ** failures))
            offset, done = _uploaded_until(token, session, size, http)
            if done is not None:
                return done.json()


def check_result(video, wanted):
    """Raises LockedPrivate if YouTube made the video private when we asked for more."""
    status = video.get("status") or {}
    got = status.get("privacyStatus")
    if status.get("uploadStatus") == "rejected":
        raise RuntimeError(f"YouTube rejected the video: {status.get('rejectionReason')}")
    if wanted != "private" and got == "private":
        raise LockedPrivate(video.get("id") or "?")


def upload_path(row, token, public_url, path, size, http=requests, sleep=time.sleep):
    """Sends a video file already on disk with the row's title/description/tags. Returns the
    YouTube id (raises LockedPrivate if YouTube forced it private). The caller deletes the file."""
    meta = metadata(row, public_url)
    session = start_session(token, meta, size, http)
    video = send_file(token, session, path, size, http, sleep)
    check_result(video, meta["status"]["privacyStatus"])
    return video["id"]


def upload_one(row, token, public_url, max_bytes, http=requests, sleep=time.sleep):
    path, size = download(row["source_url"], max_bytes, http)
    try:
        return upload_path(row, token, public_url, path, size, http, sleep)
    finally:
        os.remove(path)


def quota_error(error):
    """The day's quota is used up (or the token died): not the video's fault, stop the run."""
    text = str(error)
    return "quotaExceeded" in text or "uploadLimitExceeded" in text or \
        "token refresh failed" in text


def lock(video_id, media_id):
    """Stores the 'forced private' lock and alerts once."""
    db.save_snapshot(LOCK_KEY, {"video_id": video_id, "media_id": media_id,
                                "at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())})
    _alert(f"YouTube upload stopped: video {video_id} (gallery #{media_id}) was forced to "
           "**private**, the API project is not audited yet. Nothing more goes up until "
           "the Database workflow task `youtube-unlock`.")


# ==============================
# Job
# ==============================
def locked():
    return db.get_snapshot(LOCK_KEY)


def run(dry_run=False, http=requests, sleep=time.sleep):
    """Uploads up to YT_MAX_PER_RUN videos. Returns a summary dict."""
    if not enabled():
        log("YOUTUBE_AUTO_UPLOAD is not 1: nothing to do.")
        return {"skipped": "disabled"}
    if not configured():
        log("YT_CLIENT_ID / YT_CLIENT_SECRET / YT_UPLOAD_REFRESH_TOKEN missing: nothing to do.")
        return {"skipped": "not configured"}
    lock = locked()
    if lock:
        log(f"Locked since {lock.get('at')}: YouTube forced video {lock.get('video_id')} to private "
            "(project not audited). Run `python yt_upload.py unlock` once the audit is approved.")
        return {"skipped": "locked"}
    max_attempts = _int("YT_MAX_ATTEMPTS", 3)
    rows = db.yt_pending(max_attempts, _int("YT_MAX_PER_RUN", 3))
    log(f"{len(rows)} video(s) waiting (privacy: {privacy()}).")
    if dry_run or not rows:
        for r in rows:
            log(f"  #{r['id']} {video_title(r)!r} night {r['night_date']} "
                f"try {r['yt_attempts'] + 1}/{max_attempts}")
        return {"waiting": len(rows), "uploaded": 0}
    public_url = (os.getenv("PUBLIC_URL") or "https://treesinspace.net").strip()
    max_bytes = _int("YT_MAX_MB", 2048) * 1024 * 1024
    token = access_token(http)
    uploaded, failed = 0, 0
    for r in rows:
        try:
            vid = upload_one(r, token, public_url, max_bytes, http, sleep)
        except LockedPrivate as e:
            vid = str(e)
            db.yt_failed(r["id"], f"private:{vid}")
            db.save_snapshot(LOCK_KEY, {"video_id": vid, "media_id": r["id"],
                                        "at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())})
            log(f"#{r['id']}: YouTube made {vid} private (API project not audited). Stopping.")
            _alert(f"YouTube upload stopped: video {vid} (gallery #{r['id']}) was forced to "
                   "**private**, the API project is not audited yet. The clip stays on the site "
                   "from GroupMe. After the audit: Database workflow, task `youtube-unlock`.")
            break
        except Exception as e:
            if quota_error(e):   # not this video's fault: it keeps its attempts
                log(f"#{r['id']}: stopping, {e!r}")
                break
            failed += 1
            db.yt_failed(r["id"], f"{type(e).__name__}: {e}")
            log(f"#{r['id']}: failed: {e!r}")
            if r["yt_attempts"] + 1 >= max_attempts:
                _alert(f"YouTube upload gave up on gallery #{r['id']} after {max_attempts} tries: "
                       f"{type(e).__name__}: {str(e)[:200]}")
            continue
        db.yt_done(r["id"], vid, f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg")
        uploaded += 1
        log(f"#{r['id']}: uploaded as https://youtu.be/{vid}")
    if uploaded:
        try:
            import clips
            clips.clear_cache()
        except Exception:
            pass
    return {"waiting": len(rows), "uploaded": uploaded, "failed": failed}


def status():
    lock = locked()
    print(f"Enabled (YOUTUBE_AUTO_UPLOAD=1): {enabled()}")
    print(f"Credentials present: {configured()}")
    if configured():
        try:
            access_token()
            print("Refresh token: OK (Google gave an access token)")
        except Exception as e:
            print(f"Refresh token: FAILED ({e}) → run get_youtube_token.py and update the secret")
    print(f"Privacy: {privacy()} · per run: {_int('YT_MAX_PER_RUN', 3)} · "
          f"attempts: {_int('YT_MAX_ATTEMPTS', 3)}")
    print(f"Lock: {json.dumps(lock) if lock else 'none'}")
    for r in db.yt_pending(_int("YT_MAX_ATTEMPTS", 3), 50):
        print(f"  waiting #{r['id']} {video_title(r)!r} night {r['night_date']} "
              f"tries {r['yt_attempts']}")


def unlock():
    if not locked():
        print("No lock.")
        return
    db.save_snapshot(LOCK_KEY, {})  # an empty lock is no lock
    print("Lock cleared: the next run uploads again.")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("command", nargs="?", default="run", choices=["run", "status", "unlock"])
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if not db.enabled():
        print("DATABASE_URL is not set.")
        return 1
    if args.command == "status":
        status()
    elif args.command == "unlock":
        unlock()
    else:
        result = run(dry_run=args.dry_run)
        log(f"Done: {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
