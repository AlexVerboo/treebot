"""Members sheet read by headers (with the old AB/AC/AD layout still working), daysoff! gone,
and the 69 Club on the records page."""

import asyncio
import datetime as dt

import app as bot
import ingest
import sheets
from fakes import FakeHalo, match

LEGACY = [
    [""] * 27 + [" Hidan MX", "Peak Hidan", "96917940"],
    [""] * 27 + [" Verlock", "Verlock", "112388340"],
    [],
    [""] * 27 + ["Twiz Halo", "", "133378720"],
]
NEW = [
    ["Gamertag", "GroupMe name", "GroupMe ID", "Halo Tracker"],
    ["Hidan MX", "Peak Hidan", "96917940", ""],
    ["Verlock", "Verlock", "'112388340",
     "https://halotracker.com/halo-infinite/profile/xbl/Verlock/overview"],
    [],
    ["Twiz Halo", "", "133378720"],
]


def test_legacy_layout_still_works():
    cols, start = sheets.members_layout(LEGACY)
    assert (cols["gamertag"], cols["groupme_id"], start) == (27, 29, 0)
    rows = sheets.member_rows(LEGACY)
    assert [m["gamertag"] for m in rows] == ["Hidan MX", "Verlock", "Twiz Halo"]
    assert [m["row"] for m in rows] == [1, 2, 4]


def test_header_layout():
    cols, start = sheets.members_layout(NEW)
    assert (cols["gamertag"], cols["groupme_name"], cols["groupme_id"], start) == (0, 1, 2, 1)
    rows = sheets.member_rows(NEW)
    assert [m["gamertag"] for m in rows] == ["Hidan MX", "Verlock", "Twiz Halo"]
    assert rows[0]["groupme_name"] == "Peak Hidan" and rows[2]["row"] == 5
    assert "Gamertag" not in [m["gamertag"] for m in rows]


def test_members_and_mystats_with_headers(monkeypatch):
    monkeypatch.setattr(sheets, "_values", lambda name, use_cache=True, raw=False: NEW)
    monkeypatch.setattr(sheets, "get_player_stats", lambda: ({}, ""))
    members = sheets.get_members()
    assert [m["gamertag"] for m in members] == ["Hidan MX", "Verlock", "Twiz Halo"]
    assert members[1]["profile"].endswith("/xbl/Verlock/overview")
    assert sheets.member_gamertags() == ["Hidan MX", "Verlock", "Twiz Halo"]
    assert "Hidan MX" in sheets.personal_stats("96917940")
    assert "iam!" in sheets.personal_stats("1")


def test_update_name_writes_the_groupme_column(monkeypatch):
    calls = []

    class WS:
        def get_all_values(self):
            return NEW

        def update_cell(self, r, c, v):
            calls.append((r, c, v))

    class Book:
        def worksheet(self, name):
            return WS()
    monkeypatch.setattr(sheets, "_get_book", lambda: Book())
    assert "I will update" in sheets.update_name("Peak Hidan", "Hidan")
    assert calls == [(2, 2, "Hidan")]


def test_daysoff_is_gone():
    assert "daysoff" not in bot.show_help()
    assert not hasattr(sheets, "days_off")


# ---------- 69 Club ----------
A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}


def cdmx(y, mo, d, h):
    return dt.datetime(y, mo, d, h, tzinfo=dt.timezone.utc) + dt.timedelta(hours=6)


def test_club_69(database):
    games = [  # (start, players, our team result/score, their score)
        (cdmx(2026, 11, 27, 21), [(A, 0), (B, 0)], "win", 100, 69),     # in
        (cdmx(2026, 11, 27, 22), [(A, 0), (B, 0)], "loss", 69, 100),    # we had 69: out
        (cdmx(2026, 11, 27, 23), [(C, 0)], "win", 100, 69),             # solo: out
        (cdmx(2026, 11, 28, 21), [(A, 0), (C, 0)], "win", 50, 43),      # other score: out
    ]
    hist = {x: [] for x in MEMBERS}
    for i, (start, players, res, mine, theirs) in enumerate(games, 1):
        other = {"win": "loss", "loss": "win"}[res]
        m = match(i, start, [(x, t, res, 10) for x, t in players],
                  teams=((0, res, mine), (1, other, theirs)))
        for x, _ in players:
            hist[x].insert(0, m)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))
    club = database.sixty_nine_wins()
    assert [(c["night_date"], c["score"], c["squad"]) for c in club] == \
        [("2026-11-27", "100-69", ["Alpha", "Bravo"])]
    assert bot.club_69() == club


def test_club_69_without_database():
    assert bot.club_69() == []


def test_tree_since_override_column(monkeypatch):
    rows = [["Gamertag", "GroupMe ID", "Tree since (override)"],
            ["Hidan MX", "1", ""], ["Verlock", "2", "Nov 2018"]]
    got = sheets.member_rows(rows)
    assert got[0]["tree_since_override"] == "" and got[1]["tree_since_override"] == "Nov 2018"
    monkeypatch.setattr(sheets, "_values", lambda *a, **k: rows)
    assert sheets.tree_since_overrides() == {"Verlock": "Nov 2018"}
    old = [["Gamertag", "GroupMe ID"], ["Hidan MX", "1"]]
    monkeypatch.setattr(sheets, "_values", lambda *a, **k: old)
    assert sheets.tree_since_overrides() == {}
