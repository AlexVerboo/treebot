"""mcc_probe.py: pure helpers (no network)."""

import datetime as dt

import mcc_probe as p


def m(t, title="HaloCEA", **kw):
    return {"datePlayed": t, "haloTitleId": title, **kw}


def test_match_list_and_time():
    assert p.match_list({"matches": [1]}) == [1] and p.match_list([2]) == [2] and p.match_list(None) == []
    assert p.when(m("2026-11-18T03:16:34.000Z")) == dt.datetime(2026, 11, 18, 3, 16, 34, tzinfo=dt.timezone.utc)
    assert p.when({}) is None


def test_night_of_cdmx():
    # 03:16 UTC = 21:16 CDMX on the 17th
    assert p.night_of(p.when(m("2026-11-18T03:16:34Z"))) == dt.date(2026, 11, 17)
    # 15:00 CDMX still counts for the night before
    assert p.night_of(p.when(m("2026-11-18T21:00:00Z"))) == dt.date(2026, 11, 17)


def test_group_games_by_id_or_time():
    trees = {"A": [m("2026-11-18T03:16:34Z", matchId="g1"), m("2026-11-18T04:00:00Z")],
             "B": [m("2026-11-18T03:16:40Z", matchId="g1"), m("2026-11-18T04:00:20Z")],
             "C": [m("2026-11-18T04:00:20Z", title="Halo3")]}
    together = p.group_games(trees)
    assert together["id:g1"] == ["A", "B"]
    assert together["t:2026-11-18T04:00|HaloCEA"] == ["A", "B"]          # same minute, same game
    assert len(together) == 2                                           # C played another game


def test_shape_cuts_values():
    s = p.shape({"a": "x" * 100, "b": [{"c": 1}, {"c": 2}]})
    assert len(s["a"]) == 60 and s["b"][1] == "… 2 items"
