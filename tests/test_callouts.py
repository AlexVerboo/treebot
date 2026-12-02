"""Name callouts (callouts.py + templates/_callouts.html)."""

import json
import os

import app as bot
import callouts

SOUNDS = os.path.join(os.path.dirname(bot.__file__), "static", "sounds", "names")


def test_every_callout_file_exists_and_is_small():
    for gt, fn in callouts.CALLOUTS.items():
        path = os.path.join(SOUNDS, fn)
        assert os.path.isfile(path), f"{gt}: missing {fn}"
        assert os.path.getsize(path) < 60_000, f"{fn} is too heavy; re-encode mono 64 kbps"


def test_keys_ignore_spaces_and_case():
    assert callouts.key("Hidan MX") == callouts.key("hidanmx") == "hidanmx"
    keys = [callouts.key(gt) for gt in callouts.CALLOUTS]
    assert len(keys) == len(set(keys))


def test_members_page_has_callout_map(monkeypatch):
    import sheets
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(sheets, "get_members", lambda: [{"gamertag": "Hidan MX", "profile": ""}])
    monkeypatch.setattr(sheets, "get_roles", lambda: ([], {}))
    html = bot.app.test_client().get("/members").get_data(as_text=True)
    start = html.index("const CALLOUTS = ") + len("const CALLOUTS = ")
    data = json.loads(html[start:html.index(";\n", start)])
    assert data["hidanmx"] == "/static/sounds/names/hidan.mp3"
    assert "calloutBtn(m.gamertag)" in html


def test_backfill_matches_gamertag_without_spaces():
    import ingest
    assert ingest._key("cam 608") == ingest._key("Cam608")
