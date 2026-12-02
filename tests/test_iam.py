"""iam!: the bot links a GroupMe person to their gamertag, and someone new in the chat
becomes a Tree (Add member)."""

import pytest

import add_member
import app as bot
import sheets

ROWS = [
    ["Gamertag", "GroupMe name", "GroupMe ID", "Halo Tracker"],
    ["Hidan MX", "Peak Hidan", "111", ""],
    ["Corpses Ashes", "Corpses Ashes", "", ""],
    ["Verlock", "Verlock", "222", ""],
]
MEMBERS = sheets.member_rows(ROWS)


@pytest.mark.parametrize("sender, gt, action, who", [
    ("111", "hidan mx", "already", "Hidan MX"),
    ("111", "Verlock", "linked_other", "Hidan MX"),
    ("999", "Verlock", "taken", "Verlock"),
    ("999", "CorpsesAshes", "link", "Corpses Ashes"),
    ("999", "Corpses Ashe", "did_you_mean", "Corpses Ashes"),
    ("999", "Brand New Guy", "new", "Brand New Guy"),
])
def test_plan_identity(sender, gt, action, who):
    got, member = sheets.plan_identity(MEMBERS, sender, gt)
    assert got == action
    assert (member["gamertag"] if isinstance(member, dict) else member) == who


def test_did_you_mean_only_for_members_without_id():
    # "Verloc" looks like Verlock, but Verlock is already linked: it's someone new
    assert sheets.plan_identity(MEMBERS, "999", "Verloc")[0] == "new"


@pytest.fixture
def client(monkeypatch, sent_alerts):
    posted, dispatched = [], []

    def fake_post(url, json=None, timeout=None, **kw):
        if "api.github.com" in url:
            dispatched.append(json)
        else:
            posted.append(json)

        class R:
            status_code = 204

            def raise_for_status(self):
                pass
        return R()

    monkeypatch.setattr(bot.requests, "post", fake_post)
    monkeypatch.setattr(bot.time, "sleep", lambda s: None)
    monkeypatch.setattr(bot._executor, "submit", lambda fn, *a: fn(*a))
    monkeypatch.setattr(bot._side_executor, "submit", lambda fn, *a: None)
    monkeypatch.setattr(bot, "WEBHOOK_TOKEN", "")
    monkeypatch.setattr(bot, "GH_DISPATCH_TOKEN", "token")
    monkeypatch.setattr(bot, "_iam_pending", {})
    links = []
    monkeypatch.setattr(sheets, "_values", lambda name, use_cache=True, raw=False: ROWS)
    monkeypatch.setattr(sheets, "link_groupme", lambda row, sid, name: links.append((row, sid, name)))
    c = bot.app.test_client()
    c.posted, c.dispatched, c.links, c.alerts = posted, dispatched, links, sent_alerts
    return c


def say(client, text, sender="999", name="Ash", **extra):
    msg = {"text": text, "name": name, "sender_id": sender, "sender_type": "user"}
    msg.update(extra)
    client.post("/", json=msg)
    return client.posted[-1]["text"] if client.posted else None


def test_iam_links_an_existing_member(client):
    assert "you're Corpses Ashes" in say(client, "iam! corpses ashes")
    assert client.links == [(3, "999", "Ash")] and not client.dispatched


def test_iam_new_person_becomes_a_tree(client):
    assert "Welcome to Trees in Space" in say(client, "iam! Brand New Guy")
    assert client.dispatched == [{"ref": "master", "inputs": {
        "gamertag": "Brand New Guy", "groupme_id": "999", "groupme_name": "Ash"}}]
    assert "still adding you" in say(client, "iam! Brand New Guy")   # cooldown
    assert len(client.dispatched) == 1


def test_iam_never_steals_a_gamertag(client):
    assert "someone else" in say(client, "iam! Verlock")
    assert client.alerts and not client.links and not client.dispatched


def test_iam_already_linked_elsewhere(client):
    assert "already linked to Hidan MX" in say(client, "iam! Verlock", sender="111")
    assert client.alerts and not client.links


def test_iam_usage_and_bad_input(client):
    assert "Usage" in say(client, "iam!")
    assert "doesn't look like" in say(client, "iam! <script>")
    assert not client.dispatched


def test_unknown_person_mystats_asks_for_iam(client):
    assert "iam!" in say(client, "mystats!", sender="555")


@pytest.mark.parametrize("text, names", [
    ("Bob has joined the group", ["Bob"]),
    ("Bob has rejoined the group", ["Bob"]),
    ("Hidan added Bob and Carl Jr to the group.", ["Bob", "Carl Jr"]),
    ("Hidan added Bob, Ann and Carl to the group", ["Bob", "Ann", "Carl"]),
    ("Hidan changed name to Peak Hidan", []),
])
def test_joined_names(text, names):
    assert bot.joined_names(text) == names


def test_welcome_on_join(client):
    msg = say(client, "Hidan added Bob to the group.", sender="system", name="GroupMe",
              system=True)
    assert msg.startswith("Welcome Bob") and "iam!" in msg


# ---------- add_member.link (the Add member workflow after iam!) ----------
@pytest.fixture
def linker(monkeypatch):
    posts, links = [], []
    monkeypatch.setattr(add_member, "post", posts.append)
    monkeypatch.setattr(sheets, "link_groupme", lambda row, sid, name: links.append((row, sid)))
    return posts, links


def test_add_member_links_and_announces(linker):
    posts, links = linker
    members = MEMBERS + [{"gamertag": "Brand New Guy", "groupme_id": "", "row": 5}]
    add_member.link(members, "Brand New Guy", "999", "Ash")
    assert links == [(5, "999")] and "officially a Tree" in posts[0]


def test_add_member_does_not_overwrite(linker):
    posts, links = linker
    add_member.link(MEMBERS, "Verlock", "999", "Ash")
    assert not links and "someone else" in posts[0]
