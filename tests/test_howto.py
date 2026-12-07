"""howto! (howto.py) and the /howto page."""

import os

import app as bot
import howto
from test_bot import client, say, texts  # noqa: F401 (pytest fixture)

STATIC = os.path.join(os.path.dirname(bot.__file__), "static", "howto")


def test_every_guide_has_its_picture_and_source():
    root = os.path.dirname(bot.__file__)
    for name in howto.GUIDES:
        png = os.path.join(STATIC, f"{name}.png")
        assert os.path.isfile(png), name
        assert os.path.getsize(png) < 1_500_000
        assert os.path.isfile(os.path.join(root, "howto_art", f"{name}.html")), name


def test_guide_words():
    assert howto.guide_for("") == "upload"
    assert howto.guide_for("  Videos ") == "upload"
    assert howto.guide_for("subir") == "upload"
    assert howto.guide_for("pizza") is None


def test_howto_sends_link_without_groupme_image(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("HOWTO_UPLOAD_IMAGE", raising=False)
    say(client, "HowTo!")
    assert len(client.posted) == 1
    assert "/howto/upload" in texts(client)[0]
    assert not client.posted[0].get("attachments")


def test_howto_posts_the_picture_when_set(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("HOWTO_UPLOAD_IMAGE", "https://i.groupme.com/1080x2122.png.abc")
    say(client, "howto! upload")
    assert client.posted[0]["attachments"] == [
        {"type": "image", "url": "https://i.groupme.com/1080x2122.png.abc"}]


def test_howto_unknown_guide(client):  # noqa: F811
    say(client, "howto! pizza")
    assert "howto! upload" in texts(client)[0]


def test_menu_mentions_howto(client):  # noqa: F811
    say(client, "menu!")
    assert "howto!" in "".join(texts(client))


def test_page_shows_the_picture_with_preview():
    c = bot.app.test_client()
    html = c.get("/howto").get_data(as_text=True)
    assert "/static/howto/upload.png" in html
    assert 'property="og:image" content="https://' in html
    assert c.get("/howto/upload").status_code == 200
    assert c.get("/howto/nope").status_code == 404


def test_web_app_address_becomes_image_service_url(monkeypatch):
    monkeypatch.setenv("HOWTO_UPLOAD_IMAGE",
                       " https://m.groupme.com/uploads/fc35e41fb4184420aac0cff57311043d/1080x2122.original.png ")
    assert howto.groupme_image("upload") == \
        "https://i.groupme.com/1080x2122.png.fc35e41fb4184420aac0cff57311043d"
