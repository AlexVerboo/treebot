"""Tree since report (tree_since.py)."""

import datetime as dt

import tree_since as ts

A, B, C, D = "1", "2", "3", "4"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie", D: "Delta"}


def day(y, m, d):
    return dt.date(y, m, d)


def series(start, n, xuids, step=1):
    return [(start + dt.timedelta(days=i * step), list(xuids)) for i in range(n)]


def test_night_date_uses_the_calendar_night():
    late = dt.datetime(2026, 11, 28, 7, 40, tzinfo=dt.timezone.utc)       # 01:40 Mexico City
    assert ts.night_date(late) == dt.date(2026, 11, 27)
    evening = dt.datetime(2026, 11, 28, 3, 0, tzinfo=dt.timezone.utc)     # 21:00 Mexico City
    assert ts.night_date(evening) == dt.date(2026, 11, 27)


def test_group_days():
    g = ts.group_days([(day(2016, 1, 1), [A, B]), (day(2016, 1, 1), [A, C]), (day(2016, 1, 2), [A])])
    assert g[A] == {day(2016, 1, 1): {B, C}}
    assert g[B] == {day(2016, 1, 1): {A}}


def test_founders_and_a_sustained_newcomer():
    events = (series(day(2015, 10, 27), 5, (A, B))                     # A and B from launch
              + series(day(2018, 11, 24), 4, (A, C), step=3))          # C joins in Nov 2018
    got = ts.tree_since(ts.group_days(events), 30, 3, 1)
    assert got[A][0] == got[B][0] == day(2015, 10, 27)
    assert got[C][0] == day(2018, 11, 24)
    assert got[C][1]["days"] == 4 and got[C][1]["trees"] == [A]


def test_one_game_is_not_joining():
    """D met a Tree once in 2016 and became a regular in Infinite."""
    events = (series(day(2015, 10, 27), 5, (A, B))
              + [(day(2016, 11, 24), [A, D])]
              + series(day(2021, 11, 20), 5, (A, B, D)))
    gd = ts.group_days(events)
    got = ts.tree_since(gd, 30, 3, 2)
    assert got[D][0] == day(2021, 11, 20)
    assert ts.era(got[D][0]) == "Infinite"
    assert ts.first_game(gd, D) == day(2016, 11, 24)


def test_newcomers_do_not_pull_each_other_in():
    """C and D played a lot together before either was a Tree: only Trees count."""
    events = (series(day(2015, 10, 27), 5, (A, B))
              + series(day(2016, 3, 1), 10, (C, D))
              + series(day(2017, 6, 1), 3, (A, C))
              + series(day(2017, 6, 2), 3, (C, D)))
    got = ts.tree_since(ts.group_days(events), 30, 3, 1)
    assert got[C][0] == day(2017, 6, 1)
    assert got[D][0] == day(2017, 6, 2)                 # with C, once C was a Tree


def test_min_trees_and_no_date():
    events = series(day(2015, 10, 27), 5, (A, B)) + series(day(2019, 1, 1), 3, (A, C))
    gd = ts.group_days(events)
    assert C in ts.tree_since(gd, 30, 3, 1)
    assert C not in ts.tree_since(gd, 30, 3, 2)          # only ever played with one Tree


def test_report_table():
    events_h5 = series(day(2015, 10, 27), 5, (A, B)) + [(day(2016, 11, 24), [A, D])]
    events_inf = series(day(2021, 11, 20), 5, (A, B, D))
    text, rows = ts.report(MEMBERS, events_h5, events_inf)
    by = {r["gamertag"]: r for r in rows}
    assert by["Delta"]["first_h5"] == day(2016, 11, 24)
    assert by["Delta"]["B"] == day(2021, 11, 20)
    assert by["Charlie"]["B"] is None
    assert "| Alpha | 2015-10-27 | 2021-11-20 | 2015-10-27 · Halo 5" in text
    assert "With **B**: Halo 5 2; Infinite 1; no date 1" in text
    assert rows[-1]["gamertag"] == "Charlie"            # no date goes last


def test_a_one_off_guest_is_not_a_founder():
    events = series(day(2015, 10, 27), 5, (A, B)) + [(day(2015, 10, 28), [A, B, C])]
    got = ts.tree_since(ts.group_days(events), 30, 3, 1)
    assert got[A][0] == got[B][0] == day(2015, 10, 27)
    assert C not in got


def test_founders_never_join_before_their_first_game():
    """Kaboose416's case: a founder who first played with the group a few days after launch."""
    events = (series(day(2015, 10, 27), 6, (A, B))
              + series(day(2015, 11, 2), 4, (A, B, C)))
    got = ts.tree_since(ts.group_days(events), 30, 3, 1)
    assert got[A][0] == got[B][0] == day(2015, 10, 27)
    assert got[C][0] == day(2015, 11, 2)
    assert got[C][1]["founder"]


def test_parse_override():
    p = ts.parse_override
    assert p("") is None and p("   ") is None and p(None) is None
    assert p("2018-11-24") == day(2018, 11, 24)
    assert p("2018-11") == day(2018, 11, 1) and p("2018") == day(2018, 1, 1)
    assert p("24/11/2018") == day(2018, 11, 24)       # day first, like the sheet
    assert p("11/24/2018") == day(2018, 11, 24)       # 24 cannot be a month
    assert p("05/06/2018") == day(2018, 6, 5)
    assert p("Nov 2018") == day(2018, 11, 1) and p("november 2018") == day(2018, 11, 1)
    assert p("43428") == day(2018, 11, 24)            # Sheets serial number
    assert p("soon") is None and p("2018-13-01") is None and p("Foo 2018") is None


def test_compute_rule_b_and_manual_override():
    events_h5 = (series(day(2015, 10, 27), 5, (A, B))
                 + [(day(2016, 11, 24), [A, D])])
    events_inf = series(day(2021, 11, 20), 5, (A, B, D))
    rows = ts.compute(MEMBERS, events_h5, events_inf, overrides={B: day(2016, 3, 1)})
    assert rows[A]["tree_since"] == day(2015, 10, 27) and rows[A]["tree_era"] == "Halo 5"
    assert rows[A]["source"] == "calculated"
    assert rows[D]["tree_since"] == day(2021, 11, 20) and rows[D]["tree_era"] == "Infinite"
    assert rows[D]["first_h5"] == day(2016, 11, 24) and rows[D]["first_inf"] == day(2021, 11, 20)
    assert rows[B]["tree_since"] == day(2016, 3, 1) and rows[B]["source"] == "manual"
    assert rows[B]["calc"] == day(2015, 10, 27)                  # the rule is kept apart
    assert rows[C]["tree_since"] is None and rows[C]["source"] is None


def test_sheet_overrides(monkeypatch):
    import sheets
    monkeypatch.setattr(sheets, "tree_since_overrides",
                        lambda: {"bravo": "Nov 2018", "Charlie": "someday", "Zulu": "2019"})
    assert ts.sheet_overrides(MEMBERS) == {B: day(2018, 11, 1)}


def test_refresh_never_raises(monkeypatch):
    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(ts, "save", boom)
    assert ts.refresh(rebuild_halo5=False) is False
