import datetime as dt

import history_probe as hp


def d(y, m=1, day=1):
    return dt.datetime(y, m, day, tzinfo=dt.timezone.utc)


def test_per_year_counts_oldest_first():
    assert hp.per_year([d(2023), d(2021), d(2023), d(2022)]) == {2021: 1, 2022: 1, 2023: 2}


def test_spread_sample_includes_both_ends():
    items = list(range(100))            # newest first
    s = hp.spread_sample(items, 5)
    assert s[0] == 0 and s[-1] == 99 and len(s) == 5


def test_spread_sample_small_and_edge_cases():
    assert hp.spread_sample([1, 2, 3], 10) == [1, 2, 3]
    assert hp.spread_sample([], 5) == []
    assert hp.spread_sample([1, 2, 3], 0) == []
    assert hp.spread_sample([1, 2, 3], 1) == [3]   # the oldest is the one that matters
