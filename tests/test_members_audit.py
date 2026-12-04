"""Members audit and one member's full history (members_audit.py, member_history.py)."""

import asyncio
import datetime as dt

import pytest

import history
import ingest
import member_history
import members_audit as audit
from fakes import T0, FakeHalo, match

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def fast_gate(monkeypatch):
    monkeypatch.setattr(history, "HALO_RPS", 1000)


def row(**kw):
    base = {"xuid": A, "gamertag": "Alpha", "inf_games": 100, "inf_group": 40, "inf_last": T0,
            "scan_pages": 4, "scan_done": True, "h5_games": 50, "h5_group": 10,
            "h5_first_group": dt.date(2016, 1, 1), "h5_scan_done": True, "h5_scanned": True}
    base.update(kw)
    return base


# ---------- pure helpers ----------
def test_norm_and_similar_names():
    assert audit.norm("Cam 680") == "cam680"
    assert audit.similar("cam608", "cam 680")              # same letters, another order
    assert audit.similar("Hidan MX", "Hidan Mx2")          # close spelling
    assert not audit.similar("cam 680", "Cam680")          # same name is not "similar"
    assert not audit.similar("Hidan MX", "Verlock")
    assert not audit.similar("", "cam")


def test_flags_for_a_healthy_member():
    assert not audit.suspicious(audit.flags(row(), "Alpha", True))
    # case and spaces on Xbox do not matter
    assert not audit.suspicious(audit.flags(row(gamertag="Hidan MX"), "hidan mx", True))


def test_flags_for_a_misspelled_member():
    fl = audit.flags(row(gamertag="cam608", inf_group=0, h5_group=0), "cam608", True)
    texts = [t for _, t in fl]
    assert audit.suspicious(fl)
    assert "no group games in Infinite" in texts
    assert "Halo 5 history, but no games with other Trees" in texts


def test_flags_rename_missing_profile_and_few_games():
    assert any("now 'New Name'" in t for _, t in audit.flags(row(), "New Name", True))
    assert ("check", "Xbox did not return a profile for this XUID") in audit.flags(row(), None, True)
    assert audit.flags(row(), None, False) == []        # Xbox not reachable: no profile flag
    assert ("check", "only 3 group games in Infinite") in audit.flags(row(inf_group=3), "Alpha",
                                                                      True, few=5)


def test_flags_info_only_for_histories():
    fl = audit.flags(row(scan_done=False, h5_scanned=False), "Alpha", True)
    assert not audit.suspicious(fl)
    assert ("info", "Infinite full history not complete") in fl
    assert ("info", "Halo 5 history not read yet") in fl
    assert ("info", "no Halo 5 history") in audit.flags(row(h5_games=0, h5_group=0), "Alpha", True)


def test_suggestions_and_report():
    allies = [{"xuid": "9", "gamertag": "cam 680", "games": 78},
              {"xuid": "8", "gamertag": "cam 608x", "games": 3},
              {"xuid": "7", "gamertag": "Somebody", "games": 200}]
    assert [a["xuid"] for a in audit.suggestions("cam608", allies)] == ["9", "8"]
    stats = [row(), row(xuid=C, gamertag="cam608", inf_group=0, h5_group=0)]
    text, checks = audit.report(stats, {A: "Alpha", C: "cam608"}, True, allies,
                                not_found=["Kama At Me Bro"])
    assert checks == 2
    assert "**Kama At Me Bro**" in text
    assert "similar ally: **cam 680**, 78 group games, xuid 9" in text
    assert "| ⚠️ cam608 |" in text and "| Alpha |" in text


def test_find_member_and_describe():
    assert member_history.find_member(MEMBERS, "  bravo ") == (B, "Bravo")
    assert member_history.find_member({C: "cam 680"}, "Cam680") == (C, "cam 680")
    assert member_history.find_member(MEMBERS, "Delta") == (None, None)
    st = {"scan_done": True, "scan_pages": 3, "queued_pending": 0, "h5_done": False,
          "h5_matches": 0}
    assert not member_history.complete(st)
    assert "Halo 5 skipped" in member_history.describe("Bravo", st, h5_skipped=True)
    st["h5_done"] = True
    assert member_history.complete(st)
    assert member_history.describe("Bravo", st) == ("Bravo: Infinite complete; "
                                                    "Halo 5 complete (0 matches)")


# ---------- with the database ----------
def group(n, start, xuids, days_back):
    return match(n, T0 - dt.timedelta(days=days_back), [(x, 0, "win", 10) for x in xuids])


def test_audit_stats_from_the_database(database):
    games = [group(1, 1, (A, B), 1), group(2, 1, (A, B), 2), group(3, 1, (A, B), 3),
             group(4, 1, (C,), 4)]
    hist = {x: [g for g in games if any(p.player_id == f"xuid({x})" for p in g.players)]
            for x in MEMBERS}
    run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))
    # Halo 5: A and B shared one match; C played alone
    database.h5_scan_state([int(A), int(B), int(C)])
    m1, m2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    day = dt.date(2016, 1, 24)
    database.h5_save_page(A, [(m1, day, None, None, None, 3)], 1, True)
    database.h5_save_page(B, [(m1, day, None, None, None, 3)], 1, True)
    database.h5_save_page(C, [(m2, day, None, None, None, 1)], 1, True)

    stats = {r["gamertag"]: r for r in database.members_audit_stats()}
    assert stats["Alpha"]["inf_games"] == 3 and stats["Alpha"]["inf_group"] == 3
    assert stats["Charlie"]["inf_games"] == 1 and stats["Charlie"]["inf_group"] == 0
    assert stats["Alpha"]["h5_group"] == 1 and stats["Alpha"]["h5_first_group"] == day
    assert stats["Charlie"]["h5_games"] == 1 and stats["Charlie"]["h5_group"] == 0
    assert stats["Charlie"]["h5_scan_done"] and not stats["Charlie"]["scan_done"]
    assert audit.suspicious(audit.flags(stats["Charlie"], "Charlie", True))
    assert not audit.suspicious(audit.flags(stats["Alpha"], "Alpha", True, few=2))


def test_member_history_fills_one_member_from_scratch(database):
    """A fixed gamertag = a new XUID: its whole history is scanned and filled; the other
    members, already done, are not paged again."""
    database.sync_players(MEMBERS)
    database.history_scan_targets([A, C])
    for x in (A, C):                                  # A and C finished long ago
        database.history_save_page(x, [], 0, True)
    games = [group(i, 1, (B,), i) for i in range(1, 31)]
    halo = FakeHalo({A: [], B: games, C: []})
    run(member_history.infinite(halo, MEMBERS, B, "Bravo", 5))
    st = database.member_history_state(B)
    assert st["scan_done"] and st["queued_pending"] == 0 and st["scan_pages"] >= 2
    stats = {r["gamertag"]: r for r in database.members_audit_stats()}
    assert stats["Bravo"]["inf_games"] == 30
    # running it again does nothing new
    run(member_history.infinite(halo, MEMBERS, B, "Bravo", 5))
    assert database.member_history_state(B)["queued_pending"] == 0
