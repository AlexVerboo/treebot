"""yt_upload.py: confirmed GroupMe videos -> the Trees In Space channel (YouTube API faked)."""

import datetime as dt
import json

import pytest

import clips
import yt_upload
from test_clips import A, B, NIGHT, _store_night

ROW = {"id": 7, "source_url": "https://v.groupme.com/1/clip.mp4", "title": "Killtacular 🔥",
       "description": "", "notes": "", "notes_public": False, "night_date": NIGHT,
       "game": "halo-infinite", "yt_attempts": 0, "gamertags": ["Dark Samurai112", "Hidan MX"],
       "tags": ["clutch"]}
VIDEO = b"x" * 1000


class Resp:
    def __init__(self, status=200, payload=None, headers=None, body=b""):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}
        self.text = json.dumps(self._payload)
        self._body = body

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, size):
        for i in range(0, len(self._body), size):
            yield self._body[i:i + size]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeYouTube:
    """Token endpoint + GroupMe download + resumable upload. privacy: what YouTube answers."""

    def __init__(self, privacy=None, fail_puts=0, insert_status=200, reason="forbidden"):
        self.privacy = privacy
        self.reason = reason
        self.fail_puts = fail_puts
        self.insert_status = insert_status
        self.meta = []
        self.puts = []
        self.ids = 0

    def post(self, url, data=None, params=None, headers=None, timeout=None):
        if url == yt_upload.TOKEN_URL:
            assert data["grant_type"] == "refresh_token"
            return Resp(payload={"access_token": "tok"})
        assert params["uploadType"] == "resumable"
        assert headers["X-Upload-Content-Length"] == str(len(VIDEO))
        self.meta.append(json.loads(data))
        if self.insert_status != 200:
            return Resp(self.insert_status, {"error": {"errors": [{"reason": self.reason}]}})
        return Resp(headers={"Location": "https://upload.example/session"})

    def get(self, url, stream=False, timeout=None):
        assert stream
        return Resp(body=VIDEO)

    def put(self, url, headers=None, data=None, timeout=None):
        self.puts.append(headers["Content-Range"])
        if headers["Content-Range"].startswith("bytes */"):
            return Resp(308, headers={"Range": "bytes=0-499"})
        if self.fail_puts:
            self.fail_puts -= 1
            return Resp(503)
        wanted = self.meta[-1]["status"]["privacyStatus"]
        self.ids += 1
        vid = "NEWVID12345" if self.ids == 1 else f"NEWVID{self.ids:05d}"
        return Resp(200, {"id": vid, "status": {
            "privacyStatus": self.privacy or wanted, "uploadStatus": "uploaded"}})


@pytest.fixture
def yt_env(monkeypatch):
    for k, v in {"YOUTUBE_AUTO_UPLOAD": "1", "YT_CLIENT_ID": "id", "YT_CLIENT_SECRET": "s",
                 "YT_UPLOAD_REFRESH_TOKEN": "r"}.items():
        monkeypatch.setenv(k, v)


# ==============================
# Pure
# ==============================
def test_metadata_carries_trees_night_game_and_tags(yt_env):
    meta = yt_upload.metadata(ROW)
    s = meta["snippet"]
    assert s["title"] == "Killtacular 🔥" and s["categoryId"] == "20"
    assert "Trees: Dark Samurai112, Hidan MX" in s["description"]
    assert "#night 2026-11-27" in s["description"]
    assert "https://treesinspace.net/night/2026-11-27" in s["description"]
    assert "Halo Infinite" in s["description"] and "#clutch" in s["description"]
    assert {"Halo", "Hidan MX", "clutch"} <= set(s["tags"])
    assert meta["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                              "embeddable": True}


def test_title_is_cut_and_cleaned():
    row = dict(ROW, title="<b>" + "a" * 200)
    t = yt_upload.video_title(row)
    assert len(t) == 100 and "<" not in t and t.endswith("…")
    assert yt_upload.video_title(dict(ROW, title="  ")) == "Trees in Space clip"


def test_privacy_setting(monkeypatch):
    monkeypatch.setenv("YT_PRIVACY", "Unlisted")
    assert yt_upload.privacy() == "unlisted"
    monkeypatch.setenv("YT_PRIVACY", "nonsense")
    assert yt_upload.privacy() == "public"


def test_upload_resumes_after_server_error(yt_env):
    fake = FakeYouTube(fail_puts=1)
    vid = yt_upload.upload_one(ROW, "tok", "https://treesinspace.net", 10**6, http=fake,
                               sleep=lambda s: None)
    assert vid == "NEWVID12345"
    # first chunk -> 503 -> ask where it stopped (500) -> resend from there
    assert fake.puts == ["bytes 0-999/1000", "bytes */1000", "bytes 500-999/1000"]


def test_forced_private_is_detected(yt_env):
    with pytest.raises(yt_upload.LockedPrivate):
        yt_upload.upload_one(ROW, "tok", "u", 10**6, http=FakeYouTube(privacy="private"))


def test_asking_for_private_is_not_a_lock(yt_env, monkeypatch):
    monkeypatch.setenv("YT_PRIVACY", "private")
    assert yt_upload.upload_one(ROW, "tok", "u", 10**6,
                                http=FakeYouTube(privacy="private")) == "NEWVID12345"


def test_too_large_is_refused(yt_env):
    with pytest.raises(ValueError):
        yt_upload.upload_one(ROW, "tok", "u", 10, http=FakeYouTube())


def test_off_without_the_flag(monkeypatch):
    monkeypatch.delenv("YOUTUBE_AUTO_UPLOAD", raising=False)
    assert yt_upload.run(http=FakeYouTube()) == {"skipped": "disabled"}


# ==============================
# With the database
# ==============================
def _confirmed_video(db, title="Killtacular", players=(A, B)):
    with db.connection() as conn, conn.transaction():
        mid = conn.execute(
            "INSERT INTO media (kind, source, source_url, title, game, night_date, status, "
            "groupme_message_id, groupme_attachment) VALUES ('video', 'groupme', %s, %s, "
            "'halo-infinite', %s, 'approved', %s, 0) RETURNING id",
            ("https://v.groupme.com/1/clip.mp4", title, NIGHT, f"msg-{title}")).fetchone()[0]
        for x in players:
            conn.execute("INSERT INTO media_players (media_id, xuid, origin) "
                         "VALUES (%s, %s, 'mention')", (mid, int(x)))
    return mid


def _row(db, mid):
    with db.connection() as conn:
        cur = conn.execute("SELECT kind, video_id, yt_attempts, yt_error, night_locked, "
                           "source_url FROM media WHERE id = %s", (mid,))
        return dict(zip([c.name for c in cur.description], cur.fetchone()))


def test_run_uploads_and_the_feed_does_not_duplicate(database, yt_env, monkeypatch):
    _store_night()
    mid = _confirmed_video(database)
    fake = FakeYouTube()
    assert yt_upload.run(http=fake) == {"waiting": 1, "uploaded": 1, "failed": 0}
    row = _row(database, mid)
    assert row["kind"] == "youtube" and row["video_id"] == "NEWVID12345"
    assert row["night_locked"] and row["source_url"].startswith("https://v.groupme.com")
    assert "Trees: Dark Samurai112, Hidan MX" in fake.meta[0]["snippet"]["description"]
    # nothing left
    assert yt_upload.run(http=FakeYouTube()) == {"waiting": 0, "uploaded": 0}
    # the channel feed later lists the same video: stored once, not "new"
    assert database.save_clips([{"video_id": "NEWVID12345", "title": "Killtacular",
                                 "description": "", "thumbnail_url": None,
                                 "published_at": dt.datetime.now(dt.timezone.utc)}]) == []


def test_forced_private_locks_and_alerts(database, yt_env, sent_alerts):
    first = _confirmed_video(database, "one", players=())
    second = _confirmed_video(database, "two", players=())
    result = yt_upload.run(http=FakeYouTube(privacy="private"))
    assert result["uploaded"] == 0
    assert _row(database, first)["yt_error"] == "private:NEWVID12345"
    assert _row(database, second)["yt_attempts"] == 0        # stopped before it
    assert yt_upload.locked()["video_id"] == "NEWVID12345"
    assert "private" in sent_alerts[0][0]
    assert yt_upload.run(http=FakeYouTube()) == {"skipped": "locked"}
    yt_upload.unlock()
    assert not yt_upload.locked()
    # "one" is tried again (its copy on the channel is private) and "two" goes up
    fake = FakeYouTube()
    assert yt_upload.run(http=fake)["uploaded"] == 2
    assert _row(database, first)["video_id"] == "NEWVID12345"


def test_failures_count_and_give_up(database, yt_env, monkeypatch, sent_alerts):
    monkeypatch.setenv("YT_MAX_ATTEMPTS", "2")
    mid = _confirmed_video(database, players=())
    for _ in range(2):
        yt_upload.run(http=FakeYouTube(insert_status=403))
    row = _row(database, mid)
    assert row["yt_attempts"] == 2 and "forbidden" in row["yt_error"]
    assert sent_alerts and "gave up" in sent_alerts[-1][0]
    assert yt_upload.run(http=FakeYouTube())["waiting"] == 0


def test_quota_used_up_stops_without_spending_attempts(database, yt_env, monkeypatch):
    monkeypatch.setenv("YT_MAX_ATTEMPTS", "2")
    mid = _confirmed_video(database, players=())
    for _ in range(3):
        assert yt_upload.run(http=FakeYouTube(insert_status=403, reason="quotaExceeded"))["failed"] == 0
    assert _row(database, mid)["yt_attempts"] == 0
    assert yt_upload.run(http=FakeYouTube())["uploaded"] == 1


def test_unconfirmed_and_images_are_never_uploaded(database, yt_env):
    with database.connection() as conn, conn.transaction():
        conn.execute("INSERT INTO media (kind, source, source_url, status, groupme_message_id, "
                     "groupme_attachment) VALUES ('video', 'groupme', 'https://v.groupme.com/x', "
                     "'awaiting_confirm', 'm1', 0), ('image', 'groupme', "
                     "'https://i.groupme.com/x', 'approved', 'm2', 0)")
    assert yt_upload.run(http=FakeYouTube())["waiting"] == 0


def test_links_never_become_the_title():
    url = "https://m.groupme.com/uploads/8ace6032873a4af0beaf20ff9255a2b1/1920x1080.original.mp4"
    assert yt_upload.video_title({"title": url}) == "Trees in Space clip"
    assert yt_upload.video_title({"title": f"Killtacular {url}"}) == "Killtacular"
