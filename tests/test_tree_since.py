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
