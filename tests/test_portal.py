"""The gallery manager /manage (portal.py): login by GroupMe code, permissions, edits with
history and undo, bulk edits, tags, uploads of captures and YouTube links."""

import datetime as dt
import io

import pytest
from PIL import Image

import app as bot
import clips
import db
import portal
import r2
import sheets
import uploads
from test_clips import A, B, T, _store_night
from test_uploads import GAMES, ROWS

NOW = dt.datetime(2026, 12, 4, 23, 30, tzinfo=db.CDMX)
PLAYERS = [(int(A), "Hidan MX"), (int(B), "Dark Samurai112")]
H = {"X-Portal": "1"}


# ==============================
# Pure
# ==============================
def test_find_login():
    assert portal.find_login("login! 482913") == ("en", "482913")
    assert portal.find_login("ENTRAR! 482 913") == ("es", "482913")
    assert portal.find_login("login!") == ("en", None)
    assert portal.find_login("login! 12") == ("en", None)
    assert portal.find_login("let me login! 482913") == (None, None)


def test_youtube_id():
    vid = "dQw4w9WgXcQ"
    for url in (f"https://youtu.be/{vid}", f"https://www.youtube.com/watch?v={vid}&t=3",
                f"https://youtube.com/shorts/{vid}", f"https://m.youtube.com/watch?feature=x&v={vid}"):
        assert portal.youtube_id(url) == vid
    assert portal.youtube_id("https://example.com/watch?v=x") is None


def test_parse_changes():
    ch, err = portal.parse_changes(
        {"title": "  Big   play ", "game": "halo-5", "night": "12/01", "tags_add": ["#Clutch", "clutch", "fail"],
         "players_add": [A]}, GAMES, PLAYERS, "en", NOW)
    assert err is None and ch["title"] == "Big play" and ch["game"] == "halo-5"
    assert ch["night"] == dt.date(2026, 12, 1)
    assert ch["tags_add"] == [("clutch", "Clutch"), ("fail", "fail")] and ch["players_add"] == [int(A)]
    assert portal.parse_changes({"night": "01/12"}, GAMES, PLAYERS, "es", NOW)[0]["night"] == dt.date(2026, 12, 1)
    assert portal.parse_changes({"game": "fortnite"}, GAMES, PLAYERS)[1] == "bad_game"
    assert portal.parse_changes({"title": " "}, GAMES, PLAYERS)[1] == "empty_title"
    assert portal.parse_changes({"players_add": ["123"]}, GAMES, PLAYERS)[1] == "bad_player"
    assert portal.parse_changes({"night": "2026-12-31"}, GAMES, PLAYERS, "en", NOW)[1] == "future_date"
    assert portal.parse_changes({"night": ""}, GAMES, PLAYERS)[0] == {"night": None}


def test_permissions():
    me = {"xuid": int(B), "gamertag": "Dark Samurai112", "admin": False}
    admin = {"xuid": int(A), "gamertag": "Hidan MX", "admin": True}
    theirs = {"uploaded_by": int(A), "status": "approved"}
    mine = {"uploaded_by": int(B), "status": "expired"}
    assert portal.allowed({"tags_add": [("x", "x")], "players_add": [1]}, theirs, me) is None
    assert portal.allowed({"title": "x"}, theirs, me) == "not_yours"
    assert portal.allowed({"tags_remove": ["x"]}, theirs, me) == "not_yours"
    assert portal.allowed({"title": "x", "status": "approved"}, mine, me) is None
    assert portal.allowed({"status": "cancelled"}, mine, me) == "status"
    assert portal.allowed({"title": "x"}, theirs, admin) is None
    assert portal.allowed({"title": "x"}, theirs, None) == "login"


# ==============================
# With the database, through the site and the chat
# ==============================
def _png(color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (3000, 1500), color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def site(database, monkeypatch, sent_alerts):
    _store_night()
    posted, stored, deleted = [], {}, []

    def fake_post(url, json=None, timeout=None, **kw):
        posted.append(json)

        class R:
            status_code = 202

            def raise_for_status(self):
                pass
        return R()

    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setattr(bot.app, "secret_key", "test-secret")
    monkeypatch.setattr(bot.requests, "post", fake_post)
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(bot._executor, "submit", lambda fn, *a: fn(*a))
    monkeypatch.setattr(bot._side_executor, "submit", lambda fn, *a: None)
    monkeypatch.setattr(bot, "WEBHOOK_TOKEN", "")
    monkeypatch.setattr(sheets, "_values", lambda name, use_cache=True, raw=False: ROWS)
    for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.setenv(k, "x")
    monkeypatch.delenv("R2_PUBLIC_BASE", raising=False)
    monkeypatch.setattr(r2, "put", lambda key, data, content_type="image/webp": stored.update({key: data}))
    monkeypatch.setattr(r2, "delete", lambda key: deleted.append(key) or True)
    clips.clear_cache()

    def client(sender="111"):
        """A logged-in browser: asks for a code, the member says login! in the chat, polls."""
        c = bot.app.test_client()
        code = c.post("/manage/login/start", headers=H).get_json()["code"]
        assert c.post("/manage/login/poll", headers=H).get_json()["status"] == "waiting"
        bot.handle_message({"id": "x", "text": f"login! {code}", "name": "n", "sender_id": sender,
                            "sender_type": "user", "attachments": []})
        assert posted[-1]["text"].startswith("🔓")
        got = c.post("/manage/login/poll", headers=H).get_json()
        assert got["status"] == "ok"
        return c
    client.posted, client.stored, client.deleted = posted, stored, deleted
    return client


def _feed_item():
    db.save_clips([{"video_id": "abcdefghijk", "title": "Hidan MX clutch", "description": "",
                    "published_at": T, "thumbnail_url": None}])
    clips.relink()
    return db.media_id_for_video("abcdefghijk")


def test_login_flow_and_wrong_browser(site):
    anon = bot.app.test_client()
    assert anon.get("/api/manage").status_code == 401
    assert anon.get("/manage").status_code == 200
    c = site("222")
    me = c.get("/api/manage").get_json()["user"]
    assert me["gamertag"] == "Dark Samurai112" and me["admin"] is False
    # a code works once, and only for the browser that asked for it
    other = bot.app.test_client()
    code = other.post("/manage/login/start", headers=H).get_json()["code"]
    third = bot.app.test_client()
    with third.session_transaction() as s:
        s["login"] = {"code": code, "nonce": "guess"}
    bot.handle_message({"id": "y", "text": f"entrar! {code}", "name": "n", "sender_id": "111",
                        "sender_type": "user", "attachments": []})
    assert "Ya entraste, Hidan MX" in site.posted[-1]["text"]
    assert third.post("/manage/login/poll", headers=H).get_json()["status"] == "unknown"
    assert other.post("/manage/login/poll", headers=H).get_json()["status"] == "ok"
    assert other.post("/manage/login/poll", headers=H).get_json()["status"] == "unknown"
    bot.handle_message({"id": "z", "text": "login! 000000", "name": "n", "sender_id": "111",
                        "sender_type": "user", "attachments": []})
    assert site.posted[-1]["text"].startswith("🤷")
    # writes need the X-Portal header
    assert c.post("/manage/logout").status_code == 200
    assert c.get("/api/manage").status_code == 401


def test_writes_need_the_header(site):
    c = site()
    mid = _feed_item()
    assert c.post(f"/api/manage/media/{mid}", json={"title": "x"}).status_code == 403


def test_tagging_a_channel_video_survives_the_relink(site, monkeypatch):
    c = site("222")                       # not an admin, not the uploader
    mid = _feed_item()
    r = c.post(f"/api/manage/media/{mid}", headers=H,
               json={"players_add": [B], "tags_add": ["#Clutch"]})
    item = r.get_json()["item"]
    assert r.status_code == 200 and {p["gamertag"] for p in item["players"]} == {"Hidan MX", "Dark Samurai112"}
    assert item["tags"] == [{"slug": "clutch", "name": "Clutch"}]
    assert c.post(f"/api/manage/media/{mid}", headers=H, json={"title": "mine now"}).status_code == 403
    clips.relink()
    snap = db.media_snapshot(mid)
    assert [int(B), "portal"] in snap["players"] and snap["tags"] == [["clutch", "Clutch"]]
    # an admin can edit everything; the night they pick is locked against the relink
    a = site("111")
    r = a.post(f"/api/manage/media/{mid}", headers=H,
               json={"title": "Big clutch", "game": "halo-5", "night": "2026-11-26",
                     "notes": "the one with the hammer", "notes_public": True})
    item = r.get_json()["item"]
    assert item["title"] == "Big clutch" and item["game"] == "halo-5" and item["night"] == "2026-11-26"
    clips.relink()
    assert db.media_snapshot(mid)["night_date"] == "2026-11-26"
    clips.clear_cache()
    public = clips.page_data()[0]["clips"][0]
    assert public["notes"] == "the one with the hammer" and public["game"] == "halo-5"


def test_history_and_undo(site):
    a = site("111")
    mid = _feed_item()
    a.post(f"/api/manage/media/{mid}", headers=H, json={"title": "First", "tags_set": ["aa", "bb"]})
    a.post(f"/api/manage/media/{mid}", headers=H, json={"title": "Second", "status": "hidden"})
    log = a.get(f"/api/manage/log?media={mid}").get_json()["log"]
    assert [e["action"] for e in log] == ["edit", "edit"] and all(e["can_undo"] for e in log)
    r = a.post(f"/api/manage/undo/{log[0]['id']}", headers=H)
    item = r.get_json()["item"]
    assert item["title"] == "First" and item["status"] == "approved"
    assert {t["slug"] for t in item["tags"]} == {"aa", "bb"}
    assert a.post(f"/api/manage/undo/{log[0]['id']}", headers=H).status_code == 400
    other = site("222")
    log = other.get("/api/manage/log").get_json()["log"]
    assert not any(e["can_undo"] for e in log)
    assert other.post(f"/api/manage/undo/{log[0]['id']}", headers=H).status_code == 403


def test_bulk_skips_what_is_not_yours(site):
    c = site("222")
    feed = _feed_item()
    r = c.post("/api/manage/upload", headers=H, data={
        "file": (io.BytesIO(_png()), "Halo Infinite-2026_11_27-21_40_00.png"),
        "captured_at": "2026-11-28T03:40:00Z", "tags": "fail"},
        content_type="multipart/form-data")
    mine = r.get_json()["item"]["id"]
    r = c.post("/api/manage/bulk", headers=H, json={"ids": [feed, mine], "changes": {"game": "halo-mcc"}})
    assert r.get_json() == {"done": [mine], "skipped": [feed]}
    r = c.post("/api/manage/bulk", headers=H, json={"ids": [feed, mine], "changes": {"tags_add": ["lol"]}})
    assert sorted(r.get_json()["done"]) == sorted([feed, mine])
    assert c.post("/api/manage/bulk", headers=H,
                  json={"ids": [mine], "changes": {"title": "x"}}).status_code == 400


def test_upload_capture_with_the_assistant(site):
    c = site("222")
    s = c.get("/api/manage/suggest?at=2026-11-28T03:40:00Z").get_json()
    assert s["night"] == "2026-11-27" and s["game"] == "halo-infinite"
    assert set(s["players"]) == {A, B} and s["match"]["match_id"]
    r = c.post("/api/manage/upload", headers=H, data={
        "file": (io.BytesIO(_png()), "shot.png"), "captured_at": "2026-11-28T03:40:00Z",
        "players": A, "tags": "Clutch,#fail", "game": "halo-infinite"},
        content_type="multipart/form-data")
    item = r.get_json()["item"]
    assert r.status_code == 200 and item["status"] == "approved" and item["source"] == "portal"
    assert item["night"] == "2026-11-27" and item["kind"] == "image" and item["match_id"]
    assert {p["gamertag"] for p in item["players"]} == {"Hidan MX", "Dark Samurai112"}
    assert {t["slug"] for t in item["tags"]} == {"clutch", "fail"}
    assert len(site.stored) == 2 and all(k.endswith(".webp") for k in site.stored)
    assert item["width"] == 1920 and item["title"].startswith("Capture")
    clips.clear_cache()
    assert clips.page_data()[0]["count"] == 1
    bad = c.post("/api/manage/upload", headers=H, data={"file": (io.BytesIO(b"nope"), "x.png")},
                 content_type="multipart/form-data")
    assert bad.status_code == 400 and bad.get_json()["error"] == "not_image"


def test_daily_limit(site, monkeypatch):
    monkeypatch.setenv("PORTAL_DAILY_LIMIT", "1")
    c = site("222")
    send = lambda: c.post("/api/manage/upload", headers=H, data={"file": (io.BytesIO(_png()), "a.png")},
                          content_type="multipart/form-data")
    assert send().status_code == 200
    assert send().status_code == 429


def test_youtube_link_and_dedupe(site, monkeypatch):
    monkeypatch.setattr(portal, "oembed", lambda vid: {"title": "Nice one", "thumbnail_url": "t.jpg",
                                                       "author": "someone"})
    c = site("222")
    r = c.post("/api/manage/link", headers=H, json={"url": "https://youtu.be/zzzzzzzzzzz"})
    assert r.get_json()["error"] == "need_night"
    r = c.post("/api/manage/link", headers=H, json={"url": "https://youtu.be/zzzzzzzzzzz",
                                                    "night": "2026-11-27", "tags": ["lol"]})
    item = r.get_json()["item"]
    assert item["title"] == "Nice one" and item["source"] == "link" and item["night"] == "2026-11-27"
    again = c.post("/api/manage/link", headers=H, json={"url": "https://www.youtube.com/watch?v=zzzzzzzzzzz",
                                                        "night": "2026-11-27"}).get_json()
    assert again["existing"] and again["item"]["id"] == item["id"]
    feed = _feed_item()
    got = c.post("/api/manage/link", headers=H, json={"url": "https://youtu.be/abcdefghijk",
                                                      "night": "2026-11-27"}).get_json()
    assert got["existing"] and got["item"]["id"] == feed


def test_delete_and_tags_are_for_admins(site):
    c = site("222")
    r = c.post("/api/manage/upload", headers=H, data={"file": (io.BytesIO(_png()), "a.png"),
                                                      "tags": "clutch,cluth"},
               content_type="multipart/form-data")
    mid = r.get_json()["item"]["id"]
    assert c.post(f"/api/manage/media/{mid}/delete", headers=H).status_code == 403
    assert c.post("/api/manage/tags", headers=H, json={"op": "merge", "slug": "cluth",
                                                       "into": "clutch"}).status_code == 403
    a = site("111")
    tags = a.post("/api/manage/tags", headers=H, json={"op": "merge", "slug": "cluth", "into": "clutch"}).get_json()["tags"]
    assert [t["slug"] for t in tags] == ["clutch"]
    tags = a.post("/api/manage/tags", headers=H, json={"op": "rename", "slug": "clutch", "name": "CLUTCH"}).get_json()["tags"]
    assert tags[0]["name"] == "CLUTCH"
    assert a.post("/api/manage/tags", headers=H, json={"op": "rename", "slug": "clutch",
                                                       "name": "other"}).status_code == 400
    feed = _feed_item()
    assert a.post(f"/api/manage/media/{feed}/delete", headers=H).status_code == 400
    assert a.post(f"/api/manage/media/{mid}/delete", headers=H).status_code == 200
    assert len(site.deleted) == 2 and db.media_row(mid) is None
    assert a.get("/api/manage/log").get_json()["log"][0]["action"] in ("delete",)


def test_publishing_an_expired_groupme_capture(site, monkeypatch):
    class Got:
        status_code = 200
        content = _png()

        def raise_for_status(self):
            pass
    monkeypatch.setattr(uploads.requests, "get", lambda url, timeout=None: Got())
    c = site("222")
    when = T + dt.timedelta(minutes=35)
    db.create_upload([{"kind": "image", "source_url": "https://i.groupme.com/1.png", "preview_url": None,
                       "attachment": 0}],
                     {"title": "Old one", "game": "halo-infinite", "night_date": dt.date(2026, 11, 27),
                      "captured_at": when, "published_at": when, "uploaded_by": int(B), "lang": "es",
                      "confirm_code": "K7", "confirm_expires_at": when, "groupme_message_id": "g1"})
    db.expire_uploads()
    mid = db.upload_group(code="K7")[0]["id"]
    item = c.post(f"/api/manage/media/{mid}", headers=H, json={"status": "approved"}).get_json()["item"]
    assert item["status"] == "approved" and item["image_url"].startswith("/m/img/")
    assert len(site.stored) == 2


def test_login_needs_identity_and_settings(site, monkeypatch):
    site.posted.clear()
    bot.handle_message({"id": "q", "text": "login! 123456", "name": "n", "sender_id": "999",
                        "sender_type": "user", "attachments": []})
    assert "iam!" in site.posted[-1]["text"]
    bot.handle_message({"id": "r", "text": "login!", "name": "n", "sender_id": "111",
                        "sender_type": "user", "attachments": []})
    assert "/manage" in site.posted[-1]["text"]
    monkeypatch.delenv("SESSION_SECRET")
    bot.handle_message({"id": "s", "text": "entrar! 123456", "name": "n", "sender_id": "111",
                        "sender_type": "user", "attachments": []})
    assert site.posted[-1]["text"].startswith("🔒")
    assert bot.app.test_client().post("/manage/login/start", headers=H).status_code == 503


def test_night_without_group_games_shows_its_media(site):
    import calendar_page
    c = site("222")
    anon = bot.app.test_client()
    assert anon.get("/api/night/2026-11-20").status_code == 404          # nothing that night
    # a cached night page is forgotten as soon as a capture is added to it
    r = c.post("/api/manage/upload", headers=H, data={"file": (io.BytesIO(_png()), "a.png"),
                                                      "night": "2026-11-20", "game": "halo-5"},
               content_type="multipart/form-data")
    assert r.status_code == 200
    data = anon.get("/api/night/2026-11-20").get_json()
    assert data["media_only"] and data["games"] == 0 and len(data["clips"]) == 1
    assert data["next"] == "2026-11-27"
    page = anon.get("/night/2026-11-20")
    assert page.status_code == 200 and b"media_only" in page.data
    calendar_page.clear_cache()
    full = anon.get("/api/night/2026-11-27").get_json()
    assert full["games"] == 2 and not full.get("media_only")


# ==============================
# Videos: phone -> R2 (presigned) -> YouTube job -> R2 copy deleted
# ==============================
def test_presign_matches_aws_example():
    url = r2.presign("GET", "examplebucket.s3.amazonaws.com", "/test.txt", "AKIAIOSFODNN7EXAMPLE",
                     "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                     dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc), 86400, region="us-east-1")
    assert url.startswith("https://examplebucket.s3.amazonaws.com/test.txt?X-Amz-Algorithm=AWS4-HMAC-SHA256")
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_video_key():
    now = dt.datetime(2026, 12, 4, 23, 0, tzinfo=dt.timezone.utc)
    assert portal.video_key(int(A), "Halo Infinite clip.MP4", now).startswith("tmp-video/2026/12/p")
    assert portal.video_key(int(A), "Halo Infinite clip.MP4", now).endswith(".mp4")
    assert portal.video_key(int(A), "notes.txt", now) is None


def test_video_from_the_portal_to_youtube(site, monkeypatch):
    import yt_upload
    sizes, dispatched = {}, []
    monkeypatch.setattr(r2, "head", lambda key: sizes.get(key))
    monkeypatch.setattr(r2, "signed_url", lambda key, method="GET", expires=3600, now=None:
                        f"https://r2.example/{key}?{method}")
    import scheduler
    monkeypatch.setattr(scheduler, "dispatch", lambda token, workflow=None, **kw: dispatched.append(workflow))
    monkeypatch.setenv("GH_DISPATCH_TOKEN", "t")
    c = site("222")
    # too big, or not a video
    assert c.post("/api/manage/video/start", headers=H,
                  json={"size": 2 * 1024 ** 3, "name": "a.mp4"}).get_json()["error"] == "video_too_big"
    assert c.post("/api/manage/video/start", headers=H,
                  json={"size": 10, "name": "a.txt"}).get_json()["error"] == "not_video"
    s = c.post("/api/manage/video/start", headers=H, json={"size": 5_000_000, "name": "Splatter.mp4"}).get_json()
    assert s["url"] == f"https://r2.example/{s['key']}?PUT" and s["key"].startswith("tmp-video/")
    # finishing before the file arrived, or a key this browser did not get
    assert c.post("/api/manage/video/finish", headers=H, data={"key": s["key"]},
                  content_type="multipart/form-data").get_json()["error"] == "video_missing"
    assert c.post("/api/manage/video/finish", headers=H, data={"key": "tmp-video/other.mp4"},
                  content_type="multipart/form-data").status_code == 403
    sizes[s["key"]] = 5_000_000
    r = c.post("/api/manage/video/finish", headers=H, data={
        "key": s["key"], "captured_at": "2026-11-28T03:40:00Z", "tags": "funny",
        "poster": (io.BytesIO(_png()), "poster.jpg")}, content_type="multipart/form-data")
    j = r.get_json()
    item = j["item"]
    assert r.status_code == 200 and j["youtube_started"] and dispatched == ["youtube.yml"]
    assert item["kind"] == "video" and item["source"] == "portal" and item["night"] == "2026-11-27"
    assert item["video_url"] == f"https://r2.example/{s['key']}?GET" and item["match_id"]
    assert item["thumbnail_url"].endswith("-poster.webp") and item["title"].startswith("Clip ·")
    # the YouTube job sees it like a GroupMe video and downloads the signed link
    rows = db.yt_pending(3, 10)
    assert [r["id"] for r in rows] == [item["id"]] and rows[0]["source_url"].endswith("?GET")
    db.yt_done(item["id"], "ytportal001", "https://i.ytimg.com/vi/ytportal001/hqdefault.jpg")
    # the next housekeeping deletes the temporary copy and the poster
    portal.housekeeping(force=True)
    assert set(site.deleted) == {s["key"], s["key"].rsplit(".", 1)[0] + "-poster.webp"}
    row = db.media_row(item["id"])
    assert row["r2_key"] is None and row["source_url"] is None and row["video_id"] == "ytportal001"
    assert yt_upload.video_title(rows[0])


def test_waiting_video_link_is_renewed(site, monkeypatch):
    monkeypatch.setattr(r2, "signed_url", lambda key, method="GET", expires=3600, now=None:
                        f"https://r2.example/{key}?new")
    mid = db.create_portal_media({"kind": "video", "source": "portal", "r2_key": "tmp-video/x.mp4",
                                  "source_url": "https://r2.example/old", "title": "x", "description": "",
                                  "night_date": dt.date(2026, 11, 27)}, by=int(A))
    with db.connection() as conn:
        conn.execute("UPDATE media SET updated_at = now() - interval '6 days', "
                     "added_at = now() - interval '6 days' WHERE id = %s", (mid,))
    portal.housekeeping(force=True)
    assert db.media_row(mid)["source_url"] == "https://r2.example/tmp-video/x.mp4?new"
