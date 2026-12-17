"""xbox_clips.py: the Trees' Halo clips straight from Xbox (Xbox and YouTube faked)."""

import datetime as dt
import io

import pytest

import clips
import db
import portal
import xbox_clips
import yt_upload
from test_clips import A, B, T
from test_uploads import chat  # noqa: F401 (fixture)
from test_yt_upload import VIDEO, FakeYouTube

HALO = "Halo Infinite"


def raw(cid, start, seconds=30, title=HALO, caption="", uri_type=2):
    return {"gameClipId": cid, "titleName": title, "titleId": 2043073184,
            "dateRecorded": start.strftime("%Y-%m-%dT%H:%M:%S.1234567Z"),
            "durationInSeconds": seconds, "state": 6, "userCaption": caption,
            "gameClipUris": [{"uriType": "SmoothStreaming", "uri": f"https://x/{cid}/manifest"},
                             {"uriType": uri_type, "uri": f"https://dl.xbox/{cid}.MP4?sv=a%2Bb",
                              "expiration": "2026-12-05T00:00:00Z"}],
            "thumbnails": [{"thumbnailType": "Small", "uri": "https://t/s.png"},
                           {"thumbnailType": "Large", "uri": f"https://t/{cid}.png"}]}


# ==============================
# Pure
# ==============================
def test_only_our_halos():
    assert xbox_clips.game_of("Halo Infinite") == "halo-infinite"
    assert xbox_clips.game_of("Halo: The Master Chief Collection") == "halo-mcc"
    assert xbox_clips.game_of("Halo: la colección Jefe Maestro") == "halo-mcc"
    assert xbox_clips.game_of("Halo 5: Guardians") == "halo-5"
    for other in ("HELLDIVERS™ 2", "Halo Wars 2", "Call of Duty®", "", None):
        assert xbox_clips.game_of(other) is None


def test_clip_from_listing():
    c = xbox_clips.clip_from(raw("c1", T, 42.5, caption="  no scope "))
    assert c["id"] == "c1" and c["game"] == "halo-infinite" and c["seconds"] == 42.5
    assert c["start"] == T.replace(microsecond=123456) and c["end"] - c["start"] == dt.timedelta(seconds=42.5)
    assert c["uri"] == "https://dl.xbox/c1.MP4?sv=a%2Bb"          # untouched, not the manifest
    assert c["thumb"] == "https://t/c1.png" and c["caption"] == "no scope"
    assert xbox_clips.clip_from(raw("c2", T, uri_type="Download"))["uri"].endswith("c2.MP4?sv=a%2Bb")


def test_same_moment_and_picks():
    s = T
    same = xbox_clips.same_moment
    assert same(s, s + dt.timedelta(seconds=30), s + dt.timedelta(seconds=10), s + dt.timedelta(seconds=60))
    assert same(s, s + dt.timedelta(seconds=30), s + dt.timedelta(seconds=40), s + dt.timedelta(seconds=50))
    assert not same(s, s + dt.timedelta(seconds=30), s + dt.timedelta(seconds=90), s + dt.timedelta(seconds=99))
    assert xbox_clips.picks_from([], 3) == []
    assert xbox_clips.picks_from(["1,3"], 3) == [0, 2]
    assert xbox_clips.picks_from(["2-3"], 3) == [1, 2]
    assert xbox_clips.picks_from(["4"], 3) is None and xbox_clips.picks_from(["x"], 3) is None


def test_manager_publish_of_an_xbox_clip_queues_the_copy():
    pub = {"status": "approved"}
    assert xbox_clips is not None
    assert portal._xbox_publish(pub, {"source": "xbox", "video_id": None}) == {"status": "uploading"}
    assert portal._xbox_publish(pub, {"source": "xbox", "video_id": "abc"}) == pub
    assert portal._xbox_publish(pub, {"source": "groupme"}) == pub


# ==============================
# Full runs, with the database
# ==============================
class FakeXbox(FakeYouTube):
    """Xbox listing (GET gameclipsmetadata) + the YouTube upload of test_yt_upload."""

    def __init__(self, listings, activity=None, **kw):
        super().__init__(**kw)
        self.listings = listings
        self.activity = activity or {}
        self.listed = []

    def get(self, url, params=None, headers=None, timeout=None, stream=False):
        if "avty.xboxlive.com" in url:
            assert params["activityTypes"] == "GameDVR" and headers["x-xbl-contract-version"] == "2"
            xuid = url.split("xuid(")[1].split(")")[0]

            class A:
                status_code = 200

                def json(_):
                    return {"activityItems": self.activity.get(xuid, []), "contToken": None}
            return A()
        if "gameclipsmetadata" not in url:
            return super().get(url, stream=stream, timeout=timeout)
        assert headers["Authorization"] == "XBL3.0 x=1;tok" and headers["x-xbl-contract-version"] == "1"
        xuid = url.split("xuid(")[1].split(")")[0]
        self.listed.append(xuid)

        class R:
            status_code = 200 if xuid in self.listings else 403

            def json(_):
                return {"gameClips": self.listings.get(xuid, [])}
        return R()


def opener(req, timeout=None):
    assert req.full_url.startswith("https://dl.xbox/") and "%2B" in req.full_url
    return io.BytesIO(VIDEO)


@pytest.fixture
def xbox(chat, monkeypatch):     # noqa: F811
    for k, v in {"XBOX_CLIPS": "1", "YOUTUBE_AUTO_UPLOAD": "1", "YT_CLIENT_ID": "id",
                 "YT_CLIENT_SECRET": "s", "YT_UPLOAD_REFRESH_TOKEN": "r"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(xbox_clips.time, "sleep", lambda s: None)
    return chat


def _run(listings, activity=None, **kw):
    fake = FakeXbox(listings, activity, **kw)
    return xbox_clips.run(auth="XBL3.0 x=1;tok", http=fake, opener=opener), fake


def _rows():
    with db.connection() as conn:
        rows = conn.execute("SELECT xbox_clip_id, status, xbox_flag, night_date, match_id, title, "
                            "confirm_code, video_id, moment_id, is_primary, kind FROM media "
                            "WHERE source = 'xbox' ORDER BY xbox_clip_id").fetchall()
    keys = ("id", "status", "flag", "night", "match", "title", "code", "video", "moment",
            "primary", "kind")
    return {r[0]: dict(zip(keys, r)) for r in rows}


# First group game of the night: T+30 to T+40 min; second: T+60 to T+70 (Hidan MX + Dark Samurai)
IN_GAME = T + dt.timedelta(minutes=35)


def test_ask_mode_offers_in_the_recap_and_confirm_sends_to_youtube(xbox):
    listing = {A: [raw("a1", IN_GAME, 30),
                   raw("a2", IN_GAME + dt.timedelta(seconds=10), 12),       # same moment, shorter
                   raw("a3", IN_GAME + dt.timedelta(minutes=2), 3),          # 3 s: accident
                   raw("a4", T + dt.timedelta(minutes=50), 30),              # between games
                   raw("a5", IN_GAME + dt.timedelta(minutes=27), 25),        # second game
                   raw("cod", IN_GAME, 30, title="Call of Duty®")],          # not Halo
               B: []}
    result, fake = _run(listing)
    assert result["halo"] == 5 and result["new"] == 5 and result["offered"] == 2
    assert result["flagged"] == 3 and result["youtube"]["uploaded"] == 0
    rows = _rows()
    assert "cod" not in rows
    assert rows["a1"]["status"] == "awaiting_confirm" and rows["a1"]["match"]
    assert rows["a1"]["night"] == dt.date(2026, 11, 27) and "Nov 27" in rows["a1"]["title"]
    assert (rows["a2"]["status"], rows["a2"]["flag"]) == ("xbox_new", "dup")
    assert rows["a3"]["flag"] == "short" and rows["a4"]["flag"] == "outside"
    code = rows["a1"]["code"]
    assert rows["a5"]["code"] == code                          # one code per Tree and night
    assert clips.page_data()[0]["count"] == 0                  # nothing public yet

    lines = clips.recap_lines()
    line = next(ln for ln in lines if "Halo clips from Xbox" in ln)
    assert f"Hidan MX ×2 [{code}]" in line and f"confirm! {code} 1,2" in line
    clips.after_post("\n".join(lines), dt.datetime.now(dt.timezone.utc))
    assert not any("Halo clips from Xbox" in ln for ln in clips.recap_lines())   # once

    assert xbox.say(f"confirm! {code} 2", sender="222", name="Dark").startswith("🔒")
    answer = xbox.say(f"confirm! {code} 2")
    assert answer.startswith(f"✅ [{code}] On its way") and "/night/2026-11-27" in answer
    rows = _rows()
    assert rows["a5"]["status"] == "uploading" and rows["a1"]["status"] == "cancelled"

    result, fake = _run(listing)
    assert result["new"] == 0 and result["youtube"]["uploaded"] == 1
    assert fake.meta[0]["snippet"]["description"].startswith("Recorded on Xbox by Hidan MX")
    rows = _rows()
    assert rows["a5"]["status"] == "approved" and rows["a5"]["kind"] == "youtube"
    assert rows["a5"]["video"] == "NEWVID12345"
    clips.clear_cache()
    assert clips.page_data()[0]["count"] == 1
    assert any("New clip" in ln for ln in clips.recap_lines())  # announced next morning
    assert xbox.say(f"confirm! {code}").startswith(f"👌 [{code}] was already decided")


def test_auto_mode_moments_cancel_and_gone(xbox):
    db.set_autoclips(int(B), "auto")
    listing = {A: [raw("a1", IN_GAME, 30)],
               B: [raw("b1", IN_GAME + dt.timedelta(seconds=5), 40),          # same play, other POV
                   raw("b2", T + dt.timedelta(minutes=50), 30)]}              # between games
    result, _ = _run(listing)
    assert result["auto"] == 1 and result["offered"] == 1 and result["youtube"]["uploaded"] == 1
    rows = _rows()
    assert rows["b1"]["status"] == "approved" and rows["b2"]["status"] == "xbox_new"
    assert rows["a1"]["moment"] and rows["a1"]["moment"] == rows["b1"]["moment"]
    assert rows["b1"]["primary"] and not rows["a1"]["primary"]       # the longest view opens first

    assert xbox.say(f"cancel! {rows['a1']['code']}").startswith("👍")
    assert _rows()["a1"]["status"] == "cancelled"

    # Published from the manager, but Xbox deleted it before the copy
    db.xbox_update(_rows_id("b2"), status="uploading")
    result, _ = _run({A: [], B: []})
    assert result["youtube"]["gone"] == 1 and _rows()["b2"]["status"] == "failed"


def _rows_id(cid):
    with db.connection() as conn:
        return conn.execute("SELECT id FROM media WHERE xbox_clip_id = %s", (cid,)).fetchone()[0]


def test_outside_clip_is_matched_again_when_the_game_arrives_late(xbox, monkeypatch):
    real = db.upload_match
    monkeypatch.setattr(db, "upload_match", lambda *a, **k: None)   # matches not ingested yet
    listing = {A: [raw("a1", IN_GAME, 30)], B: []}
    _run(listing)
    assert _rows()["a1"]["flag"] == "outside"
    monkeypatch.setattr(db, "upload_match", real)
    result, _ = _run(listing)
    assert result["rechecked"] == 1
    row = _rows()["a1"]
    assert row["status"] == "awaiting_confirm" and row["flag"] is None and row["match"]


def test_quota_and_lock_keep_clips_waiting(xbox):
    db.set_autoclips(int(A), "auto")
    listing = {A: [raw("a1", IN_GAME, 30)], B: []}
    result, _ = _run(listing, insert_status=403, reason="quotaExceeded")
    assert result["youtube"]["failed"] == 0 and _rows()["a1"]["status"] == "uploading"
    result, _ = _run(listing, privacy="private")
    assert yt_upload.locked() and _rows()["a1"]["status"] == "uploading"
    result, _ = _run(listing)
    assert result["youtube"]["skipped"] == "locked"


def test_off_mode_and_dry_run(xbox, monkeypatch):
    db.set_autoclips(int(A), "off")
    result, fake = _run({A: [raw("a1", IN_GAME)], B: [raw("b1", IN_GAME)]})
    assert A not in fake.listed and result["new"] == 1
    fake = FakeXbox({B: [raw("b2", IN_GAME + dt.timedelta(minutes=27))]})
    monkeypatch.setenv("XBOX_PROBE_OWN", "0")
    dry = xbox_clips.run(dry_run=True, auth="XBL3.0 x=1;tok", http=fake, opener=opener)
    assert dry["new"] == 1 and "b2" not in _rows()


def test_autoclips_command(xbox):
    assert xbox.say("autoclips! on").startswith("✅ Hidan MX")
    assert db.get_autoclips(int(A)) == "auto"
    assert xbox.say("autoclips! preguntar").startswith("👍 Hidan MX: el post")
    assert db.get_autoclips(int(A)) == "ask"
    assert xbox.say("autoclips! no").startswith("🙈")
    now = xbox.say("autoclips!")
    assert "never" in now and "nunca" in now
    assert xbox.say("autoclips! maybe").startswith("🎮 autoclips! on | ask | off")
    assert xbox.say("autoclips! on", sender="999", name="New").startswith("🤔")


def test_dry_run_describes_what_xbox_lists():
    now = T + dt.timedelta(hours=5)
    line = xbox_clips.describe("Hidan MX", [raw("a1", IN_GAME), raw("c", IN_GAME, title="Call of Duty®")], now)
    assert line.startswith("Hidan MX: 2 clips") and "Halo Infinite (1)" in line
    assert "HALO/6" in line and "other/6" in line
    assert xbox_clips.describe("X", [], now) == "X: no clips listed"


def test_clip_state_as_name_or_number():
    assert xbox_clips.published(6) and xbox_clips.published("6") and xbox_clips.published("Published")
    assert xbox_clips.published(None)
    assert not xbox_clips.published(2) and not xbox_clips.published("PendingUpload")


def test_probe_own_never_raises():
    class Boom:
        def get(self, *a, **k):
            raise RuntimeError("no network")
        post = get
    lines = xbox_clips.probe_own("XBL3.0 x=1;tok", Boom())
    assert lines[0].startswith("own account: profile failed") and len(lines) == 4


def act(cid, start, title=HALO):
    """A GameDVR item of the activity history (no length, locators instead of URIs)."""
    return {"activityItemType": "GameDVR", "contentTitle": title, "titleId": "2043073184",
            "clipId": cid, "dateRecorded": start.strftime("%Y-%m-%dT%H:%M:%S.123Z"),
            "clipCaption": "", "clipName": "",
            "gameMediaContentLocators": [
                {"LocatorType": "Download", "Uri": f"https://dl.xbox/{cid}.MP4?sv=a%2Bb"},
                {"LocatorType": "Thumbnail_Large", "Uri": f"https://t/{cid}.png"}],
            "activity": {"activityItemType": "GameDVR", "clipId": cid}}


def test_activity_item_reads_like_a_clip():
    c = xbox_clips.clip_from(xbox_clips.from_activity(act("h1", IN_GAME)))
    assert c["id"] == "h1" and c["game"] == "halo-infinite" and c["source"] == "activity"
    assert c["uri"] == "https://dl.xbox/h1.MP4?sv=a%2Bb" and c["thumb"] == "https://t/h1.png"
    assert not c["seconds_known"] and c["seconds"] == xbox_clips.UNKNOWN_SECONDS


def test_clips_only_in_the_activity_history_are_found_once(xbox):
    db.set_autoclips(int(A), "auto")
    listing = {A: [raw("old", T - dt.timedelta(days=20), 30, title="HELLDIVERS™ 2")], B: []}
    history = {A: [act("h1", IN_GAME), act("old", T - dt.timedelta(days=20), "HELLDIVERS™ 2"),
                   {"activityItemType": "Screenshot", "screenshotId": "s1"}]}
    result, fake = _run(listing, history)
    assert result["halo"] == 1 and result["auto"] == 1 and result["youtube"]["uploaded"] == 1
    row = _rows()["h1"]
    assert row["status"] == "approved" and row["flag"] is None and row["match"]
    line = xbox_clips.describe("Hidan MX", xbox_clips.list_clips("XBL3.0 x=1;tok", A, fake), IN_GAME)
    assert "from {'clips': 1, 'activity': 1}" in line


def test_activity_history_waits_when_xbox_says_429():
    calls, waits = [], []

    class R:
        def __init__(self, status, body=None):
            self.status_code, self._b, self.headers = status, body or {}, {"Retry-After": "7"}

        def json(self):
            return self._b

    class H:
        def get(self, url, params=None, headers=None, timeout=None):
            calls.append(url)
            if len(calls) < 3:
                return R(429)
            return R(200, {"activityItems": [act("h1", IN_GAME)], "contToken": None})
    got = xbox_clips.list_activity_clips("tok", A, H(), now=IN_GAME, sleep=waits.append)
    assert [c["gameClipId"] for c in got] == ["h1"] and waits == [7.0, 7.0]


# ==============================
# Xbox twins: the same clip from Xbox and from GroupMe
# ==============================
VID = {"type": "video", "url": "https://v.groupme.com/1/2/video.mp4",
       "preview_url": "https://v.groupme.com/1/2/thumb.jpg"}
LATER = int((IN_GAME + dt.timedelta(hours=2)).timestamp())


def test_spotted_video_of_an_offered_xbox_clip_is_left_alone(xbox, monkeypatch):
    monkeypatch.setenv("CLIP_SPOTTING", "1")
    _run({A: [raw("a1", IN_GAME, 30)], B: []})
    assert _rows()["a1"]["status"] == "awaiting_confirm"
    before = len(xbox.posted)
    xbox.say("", attachments=[VID], at=LATER)              # the same clip, shared from the phone
    assert len(xbox.posted) == before and db.upload_codes_in_use() == {_rows()["a1"]["code"]}


def test_upload_of_an_offered_xbox_clip_withdraws_the_offer(xbox):
    _run({A: [raw("a1", IN_GAME, 30)], B: []})
    prompt = xbox.say("upload! My clip", attachments=[VID], at=LATER)
    assert "Ready to add" in prompt
    assert (_rows()["a1"]["status"], _rows()["a1"]["flag"]) == ("xbox_new", "dup")


def test_upload_of_a_published_xbox_clip_says_so(xbox):
    db.set_autoclips(int(A), "auto")
    _run({A: [raw("a1", IN_GAME, 30)], B: []})
    assert _rows()["a1"]["status"] in ("uploading", "approved")
    answer = xbox.say("upload!", attachments=[VID], at=LATER)
    assert answer.startswith("👍 That clip already came from Xbox") and "/night/2026-11-27" in answer
    assert not any(r for r in db.upload_codes_in_use())


def test_xbox_clip_already_sent_to_groupme_is_flagged_dup(xbox):
    xbox.say("upload! Mine", attachments=[VID], at=LATER)  # sent first through GroupMe
    _run({A: [raw("a1", IN_GAME, 30)], B: []})
    assert (_rows()["a1"]["status"], _rows()["a1"]["flag"]) == ("xbox_new", "dup")


def test_two_xbox_clips_in_the_window_are_not_guessed(xbox, monkeypatch):
    monkeypatch.setenv("CLIP_SPOTTING", "1")
    _run({A: [raw("a1", IN_GAME, 30), raw("a5", IN_GAME + dt.timedelta(minutes=27), 25)], B: []})
    offer = xbox.say("", attachments=[VID], at=LATER)     # which one? nobody can tell: offered
    assert offer.startswith("🎬 Halo clip?")


MCC = "Halo: The Master Chief Collection"
NO_GAMES = T - dt.timedelta(days=10)        # a night with no Infinite group games


def test_mcc_clip_of_a_night_without_infinite_games_is_offered(xbox):
    db.set_autoclips(int(B), "auto")
    listing = {A: [raw("m1", NO_GAMES, 30, title=MCC)],
               B: [raw("m2", NO_GAMES, 40, title=MCC),               # auto, but only offered
                   raw("m3", IN_GAME, 30, title=MCC)]}               # group night: auto as before
    result, _ = _run(listing)
    rows = _rows()
    assert (rows["m1"]["status"], rows["m1"]["flag"]) == ("awaiting_confirm", None)
    assert rows["m1"]["night"] and rows["m1"]["code"]
    assert (rows["m2"]["status"], rows["m2"]["flag"]) == ("awaiting_confirm", None)
    assert rows["m3"]["status"] in ("uploading", "approved") and rows["m3"]["flag"] is None
    assert result["flagged"] == 0


def test_mcc_clip_flagged_by_the_old_rule_is_offered_on_the_next_run(xbox):
    listing = {A: [raw("m1", NO_GAMES, 30, title=MCC)], B: []}
    _run(listing)
    db.xbox_update(_rows_id("m1"), status="xbox_new", xbox_flag="outside", confirm_code=None)
    result, _ = _run(listing)
    assert result["rechecked"] == 1
    row = _rows()["m1"]
    assert (row["status"], row["flag"]) == ("awaiting_confirm", None) and row["code"]
