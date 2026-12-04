"""Soundboard (soundboard.py + templates/soundboard.html)."""

import json
import os

import app as bot
import callouts
import soundboard

STATIC = os.path.join(os.path.dirname(bot.__file__), "static", "sounds")


def _page(client):
    html = client.get("/soundboard").get_data(as_text=True)
    start = html.index("const DATA = ") + len("const DATA = ")
    return html, json.loads(html[start:html.index(";\n", start)])


def test_every_clip_file_exists_and_is_small():
    for _, fn in soundboard.GROUP:
        assert os.path.isfile(os.path.join(STATIC, fn)), fn
    for label, fn in soundboard.EXTRAS.items():
        path = os.path.join(STATIC, "names", fn)
        assert os.path.isfile(path), f"{label}: missing {fn}"
        assert os.path.getsize(path) < 60_000


def test_sound_files_exist_are_small_and_unique():
    labels = [label for label, _ in soundboard.SOUNDS]
    files = [fn for _, fn in soundboard.SOUNDS]
    assert len(set(labels)) == len(labels) and len(set(files)) == len(files)
    for label, fn in soundboard.SOUNDS:
        path = os.path.join(STATIC, "fx", fn)
        assert os.path.isfile(path), f"{label}: missing {fn}"
        assert os.path.getsize(path) < 60_000, f"{fn} is too heavy; re-encode mono 64 kbps"
    on_disk = {f for f in os.listdir(os.path.join(STATIC, "fx")) if f.endswith(".mp3")}
    assert on_disk == set(files), "every file in static/sounds/fx needs a line in SOUNDS"


def test_extras_are_not_also_callouts():
    keys = {callouts.key(gt) for gt in callouts.CALLOUTS}
    files = set(callouts.CALLOUTS.values())
    for label, fn in soundboard.EXTRAS.items():
        assert callouts.key(label) not in keys and fn not in files, label


def test_page_lists_every_clip_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    resp = bot.app.test_client().get("/soundboard")
    assert resp.status_code == 200
    html, data = _page(bot.app.test_client())
    assert len(data["trees"]) == len(callouts.CALLOUTS) + len(soundboard.EXTRAS)
    assert data["group"][0]["src"] == "/static/sounds/welcome-to-trees-in-space.mp3"
    assert len(data["sounds"]) == len(soundboard.SOUNDS)
    assert data["sounds"][0]["src"].startswith("/static/sounds/fx/")
    hidan = next(t for t in data["trees"] if t["gamertag"] == "Hidan MX")
    assert hidan["src"] == "/static/sounds/names/hidan.mp3" and hidan["gamerpic"] is None
    labels = [t["label"].lower() for t in data["trees"]]
    assert labels == sorted(labels)
    assert 'preload = "none"' in html


def test_gamerpics_come_from_the_database(monkeypatch):
    import db
    monkeypatch.setattr(db, "enabled", lambda: True)
    monkeypatch.setattr(db, "gamerpics", lambda: {"hidanmx": "https://pic/hidan.png"})
    data = bot.app.test_client().get("/api/soundboard").get_json()
    hidan = next(t for t in data["trees"] if t["gamertag"] == "Hidan MX")
    assert hidan["gamerpic"] == "https://pic/hidan.png"


def test_database_error_does_not_break_the_board(monkeypatch):
    import db
    monkeypatch.setattr(db, "enabled", lambda: True)

    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(db, "gamerpics", boom)
    assert bot.app.test_client().get("/soundboard").status_code == 200


def test_home_has_soundboard_card():
    html = open(os.path.join(os.path.dirname(bot.__file__), "templates", "home.html")).read()
    assert 'href="/soundboard"' in html
