"""Installable site: manifest, icons, the bottom banner (app / Suggestion Box / Snake Magic)."""

import os

import app as bot

STATIC = os.path.join(os.path.dirname(bot.__file__), "static")


def test_manifest():
    r = bot.app.test_client().get("/manifest.webmanifest")
    assert r.status_code == 200 and r.mimetype == "application/manifest+json"
    m = r.get_json()
    assert m["name"] == "Trees in Space" and m["display"] == "standalone" and m["scope"] == "/"
    sizes = {(i["sizes"], i["purpose"]) for i in m["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes
    for i in m["icons"]:
        assert os.path.exists(os.path.join(STATIC, i["src"].rsplit("/", 1)[1])), i["src"]


def test_icons_exist():
    for name in ("logo.png", "favicon.ico", "apple-touch-icon.png", "icon-192.png", "icon-512.png",
                 "icon-maskable-512.png"):
        assert os.path.exists(os.path.join(STATIC, name)), name


def test_every_page_has_icons_and_bottom_banner(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(bot, "site_data", lambda: {"records": {}, "members": [], "club69": [],
                                                    "updated": "now"})
    web = bot.app.test_client()
    for path in ("/", "/records", "/calendar", "/most-wanted", "/roots", "/player/Alpha",
                 "/night/2026-01-02", "/wingmen", "/blacklist"):
        html = web.get(path).get_data(as_text=True)
        assert '<link rel="manifest" href="/manifest.webmanifest">' in html, path
        assert 'rel="apple-touch-icon"' in html, path
        assert 'id="sf-app"' in html and 'id="sf-dialog"' in html, path
        assert "https://snakemagic.com" in html and "suggestion-box.jpg" in html, path
        assert 'id="sf-sugg-dlg"' in html, path                 # Suggestion Box opens in-page (app has no back)
        assert html.count("https://snakemagic.com") == 1, path      # only the banner button


def test_records_page_lost_the_old_promo(monkeypatch):
    monkeypatch.setattr(bot, "site_data", lambda: {"records": {}, "members": [], "club69": [],
                                                    "updated": "now"})
    html = bot.app.test_client().get("/records").get_data(as_text=True)
    assert 'class="promo"' not in html and 'class="suggest"' not in html


def test_random_logo(monkeypatch):
    import random
    assert set(bot.LOGO_TREES) == {"pine", "oak", "palm", "willow", "cypress",
                                   "baobab", "cherry", "maple", "saguaro", "acacia"}
    for tree in bot.LOGO_TREES:
        assert os.path.exists(os.path.join(STATIC, "logos", f"{tree}.png"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(random, "choice", lambda seq: "oak")
    html = bot.app.test_client().get("/").get_data(as_text=True)
    assert html.count('src="/static/logos/oak.png"') == 2      # top bar + hero, same tree
    assert '<link rel="icon" href="/static/logos/oak.png" type="image/png">' in html   # tab icon too


def test_app_tile_opens_the_guide_and_the_guide_has_the_install_button():
    from flask import render_template
    with bot.app.test_request_context("/"):
        foot = render_template("_sitefoot.html")
    assert 'tile.addEventListener("click", open)' in foot
    assert 'id="sf-quick" hidden' in foot and 'id="sf-install"' in foot
