"""upload! / subir!: clips and captures from the GroupMe chat into the gallery (uploads.py)."""

import datetime as dt
import io
import re

import pytest
from PIL import Image

import app as bot
import clips
import db
import i18n
import r2
import sheets
import uploads
from test_clips import A, B, NIGHT, T, _store_night

NOW = dt.datetime(2026, 12, 4, 23, 30, tzinfo=db.CDMX)
GAMES = [
    {"slug": "halo-infinite", "name": "Halo Infinite", "name_es": "Halo Infinite",
     "short": "Infinite", "aliases": ["halo infinite", "infinite", "hi"]},
    {"slug": "halo-mcc", "name": "Halo: The Master Chief Collection",
     "name_es": "Halo: la colección Jefe Maestro", "short": "MCC",
     "aliases": ["halo mcc", "mcc", "master chief collection", "coleccion jefe maestro"]},
    {"slug": "halo-5", "name": "Halo 5: Guardians", "name_es": "Halo 5: Guardians",
     "short": "Halo 5", "aliases": ["halo 5", "halo5", "h5", "halo 5 guardians"]},
]


# ==============================
# Pure
# ==============================
def test_both_languages_have_the_same_texts():
    assert set(i18n.MESSAGES["en"]) == set(i18n.MESSAGES["es"])
    for lang, texts in i18n.MESSAGES.items():
        for key, text in texts.items():
            assert set(re.findall(r"{(\w+)}", text)) == set(
                re.findall(r"{(\w+)}", i18n.MESSAGES["en"][key])), (lang, key)


def test_find_command():
    assert uploads.find_command("upload! Killtacular") == ("en", "Killtacular")
    assert uploads.find_command("SUBIR! noche lunes") == ("es", "noche lunes")
    assert uploads.find_command("nice one subir!") == ("es", "nice one")
    assert uploads.find_command("I will upload! it later maybe") == (None, None)


def test_parse_everything():
    f = uploads.parse_fields("Killtacular 🔥 @Hidan night last friday game mcc #clutch #Fail",
                             NOW, "en", GAMES)
    assert f["title_words"] == ["Killtacular", "🔥"] and f["at"] == ["Hidan"]
    assert f["night"] == dt.date(2026, 11, 27) and f["game"] == "halo-mcc"
    assert f["tags"] == [("clutch", "clutch"), ("fail", "Fail")] and f["error"] is None


def test_parse_spanish_numbers_and_game_names():
    f = uploads.parse_fields("noche 03/12 juego halo 5 la jugada", NOW, "es", GAMES)
    assert f["night"] == dt.date(2026, 12, 3) and f["game"] == "halo-5"
    assert f["title_words"] == ["la", "jugada"]
    f = uploads.parse_fields("night 12/03", NOW, "en", GAMES)
    assert f["night"] == dt.date(2026, 12, 3)


def test_night_word_in_a_title_is_just_a_title():
    f = uploads.parse_fields("Night ops on Streets", NOW, "en", GAMES)
    assert f["night"] is None and f["error"] is None
    assert f["title_words"] == ["Night", "ops", "on", "Streets"]
    f = uploads.parse_fields("game winning snipe", NOW, "en", GAMES)
    assert f["error"] is None and f["title_words"] == ["game", "winning", "snipe"]


def test_parse_errors():
    assert uploads.parse_fields("x night dec 99", NOW, "en", GAMES)["error"] == ("bad_date", "dec 99")
    assert uploads.parse_fields("x night dec 25 2026", NOW, "en", GAMES)["error"] == \
        ("future_date", "dec 25 2026")
    assert uploads.parse_fields("x game cod", NOW, "en", GAMES)["error"] == ("bad_game", "cod")
    assert uploads.parse_fields("juego gears #fail", NOW, "es", GAMES)["error"] == ("bad_game", "gears")


def test_title_keyword():
    f = uploads.parse_fields("title The best snipe ever night tonight", NOW, "en", GAMES)
    assert f["title"] == "The best snipe ever" and f["night"] == dt.date(2026, 12, 4)
    assert uploads.parse_fields("título La jugada #clutch", NOW, "es", GAMES)["title"] == "La jugada"


def test_strip_mention_spans_with_emoji():
    text = "upload! 🔥🔥 @Hidan MX y @Dark Samurai #clutch"
    loci = [[13, 9], [25, 13]]          # UTF-16 positions (each 🔥 counts 2)
    out, names = uploads.strip_spans(text, loci)
    assert names == ["@Hidan MX", "@Dark Samurai"]
    assert out.split() == ["upload!", "🔥🔥", "y", "#clutch"]


def test_resolve_people():
    players = [(1, "Hidan MX"), (2, "Dark Samurai112"), (3, "Darkness X")]
    gm = {"111": "Hidan MX"}
    found, unknown = uploads.resolve_people([("111", "@Hidan"), ("999", "@Who")],
                                            ["DarkSam", "Dark", "nobody"], gm, players)
    assert found == [1, 2] and unknown == ["@Who", "@Dark", "@nobody"]


def test_media_items():
    atts = [{"type": "image", "url": "https://i.groupme.com/1024x768.jpeg.abc"},
            {"type": "mentions", "user_ids": ["1"], "loci": [[0, 3]]},
            {"type": "video", "url": "https://v.groupme.com/1/2/video.mp4",
             "preview_url": "https://v.groupme.com/1/2/thumb.jpg"},
            {"type": "image", "url": "http://insecure"}]
    assert [(i["kind"], i["attachment"]) for i in uploads.media_items(atts)] == [("image", 0), ("video", 2)]


def test_prompt_text():
    night = dt.date(2026, 11, 27)
    row = {"games": 5, "wins": 3, "losses": 1, "ties": 1}
    match = {"map": "Breaker", "mode": "Capture the Flag", "score": "3–1"}
    en = uploads.prompt_text("K7", "en", ["video"], "Killtacular", "halo-infinite", night, row,
                             match, ["Hidan MX", "Luke"], ["clutch"], 24)
    assert en.startswith("🎬 Ready to add [K7]: “Killtacular”")
    assert "Night of Fri Nov 27" in en and "5 games · 3W-1L-1T" in en
    assert "Breaker Capture the Flag 3–1" in en and "With: Hidan MX, Luke" in en and "#clutch" in en
    assert uploads.PROMPT_RE.search(en).group(1) == "K7"
    es = uploads.prompt_text("M2", "es", ["image", "image"], "Capturas", "halo-5", night, None,
                             None, [], [], 24)
    assert es.startswith("📸 Listo para agregar 2 archivos [M2]")
    assert "Noche del vie 27 nov" in es and "sin partidas del grupo" in es and "Vence en 24 h" in es
    assert uploads.PROMPT_RE.search(es).group(1) == "M2"


def test_new_code_avoids_codes_in_use():
    taken = {a + d for a in uploads.CODE_LETTERS for d in uploads.CODE_DIGITS} - {"Z9"}
    assert uploads.new_code(taken) == "Z9"


# ==============================
# Through the webhook, with the database
# ==============================
ROWS = [
    ["Gamertag", "GroupMe name", "GroupMe ID", "Halo Tracker"],
    ["Hidan MX", "Peak Hidan", "111", ""],
    ["Dark Samurai112", "Dark", "222", ""],
]
MSG_TIME = int((T + dt.timedelta(minutes=35)).timestamp())     # during the first game of the night


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (2560, 1440), (10, 120, 60)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def chat(database, monkeypatch, sent_alerts):
    _store_night()
    posted, stored = [], {}

    def fake_post(url, json=None, timeout=None, **kw):
        posted.append(json)

        class R:
            status_code = 202

            def raise_for_status(self):
                pass
        return R()

    class Got:
        status_code = 200
        content = _jpeg()

        def raise_for_status(self):
            pass

    monkeypatch.setattr(bot.requests, "post", fake_post)
    monkeypatch.setattr(uploads.requests, "get", lambda url, timeout=None: Got())
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(bot._executor, "submit", lambda fn, *a: fn(*a))
    monkeypatch.setattr(bot._side_executor, "submit",
                        lambda fn, *a: fn(*a) if fn is uploads.remember_prompt else None)
    monkeypatch.setattr(bot, "WEBHOOK_TOKEN", "")
    monkeypatch.setattr(sheets, "_values", lambda name, use_cache=True, raw=False: ROWS)
    for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.setenv(k, "x")
    monkeypatch.delenv("R2_PUBLIC_BASE", raising=False)
    monkeypatch.setattr(r2, "put", lambda key, data, content_type="image/webp": stored.update({key: data}))
    monkeypatch.setattr(r2, "get", lambda key: (stored[key], "image/webp") if key in stored else None)
    clips.clear_cache()
    c = bot.app.test_client()
    c.posted, c.stored, c.alerts = posted, stored, sent_alerts
    c.n = 0

    # the chat of these tests happens on a fixed night: do not forget its media as "old"
    remember = db.remember_groupme_media
    monkeypatch.setattr(db, "remember_groupme_media",
                        lambda *a, **k: remember(*a, **{**k, "keep_days": 36500}))

    def say(text, sender="111", attachments=(), name="Peak Hidan", at=MSG_TIME):
        c.n += 1
        c.post("/", json={"id": f"m{c.n}", "text": text, "name": name, "sender_id": sender,
                          "sender_type": "user", "created_at": at, "attachments": list(attachments)})
        return posted[-1]["text"] if posted else None

    def bot_echo():
        """GroupMe sends the bot's own message back to the callback: that gives its id."""
        c.n += 1
        c.post("/", json={"id": f"p{c.n}", "text": posted[-1]["text"], "name": bot.BOT_NAME,
                          "sender_type": "bot", "sender_id": "bot", "attachments": []})
        return f"p{c.n}"
    c.say, c.bot_echo = say, bot_echo
    return c


IMG = {"type": "image", "url": "https://i.groupme.com/2560x1440.jpeg.abc123"}
VID = {"type": "video", "url": "https://v.groupme.com/1/2/video.mp4",
       "preview_url": "https://v.groupme.com/1/2/thumb.jpg"}


def _code(text):
    return uploads.PROMPT_RE.search(text).group(1)


def test_upload_alone_fills_everything_and_confirm_publishes(chat):
    prompt = chat.say("upload!", attachments=[IMG])
    code = _code(prompt)
    assert "📸 Ready to add" in prompt and "Halo Infinite" in prompt and "Nov 27" in prompt
    assert "Dark Samurai112, Hidan MX" in prompt          # the Trees of the match being played
    assert "2 games" in prompt
    group = db.upload_group(code=code)
    assert group[0]["status"] == "awaiting_confirm" and group[0]["match_id"]
    assert clips.page_data()[0]["count"] == 0                  # nothing public yet
    answer = chat.say("confirm!")
    assert answer.startswith("✅ Added to the night of") and "/night/2026-11-27" in answer
    assert len(chat.stored) == 2                               # WebP + thumbnail in R2
    clips.clear_cache()
    data = clips.page_data()[0]
    item = data["clips"][0]
    assert data["count"] == 1 and item["kind"] == "image" and item["image_url"].startswith("/m/img/")
    assert item["thumbnail_url"].endswith("-t.webp") and item["night"] == "2026-11-27"
    got = chat.get(item["image_url"])
    assert got.status_code == 200 and got.data[:4] == b"RIFF"
    assert "immutable" in got.headers["Cache-Control"]
    assert chat.say("confirm!") == "🤷 You have nothing waiting for confirm!."


def test_spanish_upload_with_details_reply_fix_and_cancel(chat, monkeypatch):
    prompt = chat.say("subir! La jugada noche 26/11 juego mcc #fail", attachments=[VID],
                      name="Dark", sender="222")
    code = _code(prompt)
    assert prompt.startswith("🎬 Listo para agregar") and "“La jugada”" in prompt
    assert "Halo MCC" in prompt and "jue 26 nov" in prompt and "#fail" in prompt
    assert "Con: Dark Samurai112" in prompt
    prompt_id = chat.bot_echo()
    assert db.upload_group(message_id=prompt_id)[0]["confirm_code"] == code
    # A reply from someone else (not an admin) is just chat
    monkeypatch.setenv("MEDIA_ADMINS", "Nobody")
    before = len(chat.posted)
    chat.say("night 27/11 lol", sender="111", attachments=[{"type": "reply", "reply_id": prompt_id}])
    assert len(chat.posted) == before
    fixed = chat.say("noche 27/11 juego halo 5 título Mejor jugada",
                     sender="222", attachments=[{"type": "reply", "reply_id": prompt_id}])
    assert "Halo 5" in fixed and "vie 27 nov" in fixed and "“Mejor jugada”" in fixed
    assert chat.say("hello", sender="222",
                    attachments=[{"type": "reply", "reply_id": prompt_id}]) == fixed  # just chat
    assert chat.say(f"cancelar! {code}", sender="222") == f"🗑️ Descartado [{code}]."
    assert db.upload_group(code=code)[0]["status"] == "cancelled"


def test_only_the_author_or_an_admin_decides(chat, monkeypatch):
    code = _code(chat.say("upload! mine", attachments=[VID]))
    monkeypatch.setenv("MEDIA_ADMINS", "Somebody Else")
    assert chat.say(f"confirm! {code}", sender="222", name="Dark") == \
        f"✋ [{code}] is Hidan MX's: only they (or an admin) can do that."
    monkeypatch.setenv("MEDIA_ADMINS", "Dark Samurai112")
    assert chat.say(f"confirm! [{code}]", sender="222", name="Dark").startswith("✅ Added")


def test_reply_ok_confirms(chat):
    chat.say("upload! @DarkSam what a shot", attachments=[VID])
    prompt_id = chat.bot_echo()
    assert "With: Dark Samurai112, Hidan MX" in chat.posted[-1]["text"]
    assert chat.say("ok", attachments=[{"type": "reply", "reply_id": prompt_id}]).startswith("✅")


def test_several_waiting_asks_which(chat):
    a = _code(chat.say("upload! one", attachments=[VID]))
    b = _code(chat.say("upload! two", attachments=[IMG]))
    assert chat.say("confirm!") == f"🤔 You have several waiting: {a}, {b}. " \
                                   "Say confirm! <code> (or cancel! <code>)."


def test_expired_uploads_are_never_published(chat):
    code = _code(chat.say("upload! late", attachments=[VID]))
    with db.connection() as conn:
        conn.execute("UPDATE media SET confirm_expires_at = now() - interval '1 minute'")
        conn.commit()
    assert chat.say(f"confirm! {code}") == \
        f"⌛ [{code}] expired. Send upload! again with the photo or video."
    assert db.upload_group(code=code)[0]["status"] == "expired"


def test_reminder_line_once(chat):
    code = _code(chat.say("upload! waiting", attachments=[VID]))
    line = uploads.recap_line()
    assert line == f"⏳ 1 upload waiting for confirm! ({code})"
    assert line in clips.recap_lines()
    clips.after_post("GGs\n" + line, dt.datetime.now(dt.timezone.utc))
    assert uploads.recap_line() is None


def test_answers_without_media_or_identity(chat):
    assert chat.say("upload!").startswith("🎬 To add a clip")
    assert chat.say("subir!", attachments=[{"type": "reply", "reply_id": "x"}]).startswith(
        "📎 No tengo ese")
    assert chat.say("upload!", sender="999", attachments=[IMG]).startswith("🌲 Tell me who you are")
    assert chat.say("upload! x night dec 99", attachments=[IMG]).startswith("📅 I didn't get")
    assert chat.say("confirm! Q7") == "🤷 I don't have anything waiting with the code Q7."
    assert db.upload_codes_in_use() == set()


def test_same_message_twice_is_stored_once(chat):
    chat.say("upload!", attachments=[IMG, VID])
    first = len(chat.posted)
    chat.n -= 1                                                  # GroupMe retries the same id
    chat.say("upload!", attachments=[IMG, VID])
    assert len(chat.posted) == first
    code = _code(chat.posted[-1]["text"])
    assert len(db.upload_group(code=code)) == 2
    assert "🎬📸 Ready to add 2 files" in chat.posted[-1]["text"]


def test_groupme_attachment_link_is_not_a_title():
    url = "https://v.groupme.com/123/2026-12-04T18:40:00Z/abc.1920x1080r90.mp4"
    f = uploads.parse_fields(url, NOW, "en", GAMES)
    assert f["title_words"] == [] and f["title"] is None
    f = uploads.parse_fields(f"Killtacular {url} #clutch", NOW, "en", GAMES)
    assert f["title_words"] == ["Killtacular"]
    assert uploads.parse_fields(f"title La jugada {url}", NOW, "es", GAMES)["title"] == "La jugada"


def test_upload_as_a_reply_to_an_earlier_video(chat):
    # Dark Samurai sends a video during the first game; later Hidan replies upload! to it
    chat.say("lol look at this", sender="222", name="Dark", attachments=[VID])
    original = f"m{chat.n}"
    assert db.groupme_media(original)["sender_id"] == "222"
    later = MSG_TIME + 3 * 3600
    prompt = chat.say("upload! The splatter #funny", at=later,
                      attachments=[{"type": "reply", "reply_id": original, "base_reply_id": original}])
    code = _code(prompt)
    group = db.upload_group(code=code)
    assert len(group) == 1 and group[0]["groupme_message_id"] == original
    assert group[0]["source_url"] == VID["url"] and group[0]["title"] == "The splatter"
    assert group[0]["published_at"] == dt.datetime.fromtimestamp(MSG_TIME, dt.timezone.utc)
    assert group[0]["match_id"]                                   # the match Dark was playing
    assert "Dark Samurai112, Hidan MX" in prompt and "Nov 27" in prompt
    assert chat.say("confirm!").startswith("✅ Added to the night of")
    # replying upload! to the same video again says it is already in
    again = chat.say("upload!", attachments=[{"type": "reply", "reply_id": original}])
    assert again.startswith(f"👍 [{code}] is already in the gallery")


def test_plain_chat_media_is_remembered_but_not_uploaded(chat):
    chat.say("", sender="222", name="Dark", attachments=[IMG])
    assert db.groupme_media(f"m{chat.n}") is not None
    assert db.upload_codes_in_use() == set() and chat.posted == []
    chat.say("nice", attachments=[{"type": "reply", "reply_id": f"m{chat.n}"}])
    assert chat.posted == []                                      # a reply without upload! is chat


# ==============================
# Spotting: a video sent without upload! (e.g. shared from the Xbox app)
# Off by default (Dec 2026); these tests turn it on with CLIP_SPOTTING=1.
# ==============================
@pytest.fixture
def spotting(monkeypatch):
    monkeypatch.setenv("CLIP_SPOTTING", "1")


def test_spotting_is_off_by_default(chat, monkeypatch):
    monkeypatch.delenv("CLIP_SPOTTING", raising=False)
    chat.say("", attachments=[VID])
    assert db.upload_codes_in_use() == set()
    assert not any("TreesTV [" in (p.get("text") or "") for p in chat.posted)


def test_video_without_command_is_spotted_and_ok_publishes(chat, spotting):
    offer = chat.say("", attachments=[VID])
    assert offer.startswith("🎬 Halo clip? Ready to add it to TreesTV [")
    code = _code(offer)                                   # PROMPT_RE finds it: a reply works
    group = db.upload_group(code=code)
    assert group[0]["status"] == "awaiting_confirm" and group[0]["match_id"]
    assert group[0]["game"] == "halo-infinite" and "Nov 27" in group[0]["title"]
    assert {x for x, _ in group[0]["players"]} == {int(A), int(B)}
    assert db.uploads_to_remind() == []                   # never in the recap's ⏳ line
    prompt_id = chat.bot_echo()
    answer = chat.say("ok", attachments=[{"type": "reply", "reply_id": prompt_id}])
    assert answer.startswith("✅ Added to the night of")
    assert db.upload_group(code=code)[0]["status"] == "approved"


def test_spotted_video_text_is_title_and_game(chat, spotting):
    offer = chat.say("clutch on the pit mcc https://x.y/z", attachments=[VID])
    group = db.upload_group(code=_code(offer))
    assert group[0]["title"] == "clutch on the pit mcc" and group[0]["game"] == "halo-mcc"
    assert group[0]["match_id"] is None                   # match times are Infinite only


def test_what_is_never_spotted(chat, monkeypatch, spotting):
    chat.say("", attachments=[IMG])                       # photos
    chat.say("", sender="999", name="Who", attachments=[VID])          # not a Tree yet
    chat.say("snakemagic!", attachments=[VID])            # another command
    db.set_autoclips(int(A), "off")
    chat.say("", attachments=[VID])                       # autoclips! off
    db.set_autoclips(int(A), "ask")
    monkeypatch.setenv("CLIP_SPOTTING", "0")
    chat.say("", attachments=[VID])
    assert db.upload_codes_in_use() == set()
    assert not any("TreesTV [" in (p.get("text") or "") for p in chat.posted)


def test_confirm_and_upload_reply_on_a_spotted_video(chat, spotting):
    chat.say("look", sender="222", name="Dark", attachments=[VID])
    original = f"m{chat.n}"
    assert db.upload_group(message_id=original)[0]["uploaded_by"] == int(B)
    # Hidan answers upload! with a title: his upload replaces the offer
    prompt = chat.say("upload! The splatter",
                      attachments=[{"type": "reply", "reply_id": original}])
    group = db.upload_group(message_id=original)
    assert len(group) == 1 and group[0]["title"] == "The splatter"
    assert group[0]["uploaded_by"] == int(A) and group[0]["confirm_code"] == _code(prompt)
    assert chat.say("confirm!").startswith("✅ Added")
