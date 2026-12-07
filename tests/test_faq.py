"""/faq: every question in both languages, unique anchors, linked from every page."""
import app as bot
import faq


def test_every_item_has_both_languages():
    ids = []
    for s in faq.SECTIONS:
        assert set(s["title"]) == set(faq.LANGS)
        for i in s["items"]:
            ids.append(i["id"])
            for field in ("q", "a"):
                assert set(i[field]) == set(faq.LANGS), (i["id"], field)
                assert all(i[field][l].strip() for l in faq.LANGS), (i["id"], field)
    assert len(ids) == len(set(ids))                     # anchors must be unique


def test_faq_page():
    client = bot.app.test_client()
    page = client.get("/faq")
    assert page.status_code == 200
    html = page.data.decode()
    assert 'id="iam"' in html and 'id="es-iam"' in html
    assert "<code>iam! &lt;gamertag&gt;</code>" in html  # answers render as HTML, not escaped
    assert 'href="/faq"' in client.get("/privacy").data.decode()   # footer link on every page


def test_internal_links_exist():
    client = bot.app.test_client()
    import re
    links = set()
    for s in faq.SECTIONS:
        for i in s["items"]:
            for l in faq.LANGS:
                links.update(re.findall(r'href="(/[^"#]*)', i["a"][l]))
    rules = {r.rule for r in bot.app.url_map.iter_rules()}
    for link in links:
        assert link in rules or any(r.startswith(link.rsplit("/", 1)[0] + "/<") for r in rules), link
