"""Neon network transfer: the compact matches_since, the group filter in Postgres, the year read
shared by Most Wanted and Wingmen, and the skipped rebuild when a night brings nothing new."""

import asyncio
import datetime as dt

import db as dbmod
import ingest
import most_wanted as mw
import nights
from fakes import FakeHalo, match

A, B, C = "2533274800000001", "2533274800000002", "2533274800000003"
MEMBERS = {A: "Alpha", B: "Bravo", C: "Charlie"}
T = dt.datetime(2026, 11, 28, 3, 0, tzinfo=dt.timezone.utc)

# What matches_since returned before the compact rows (json_build_object with key names)
OLD_SQL = """
    SELECT m.match_id, m.start_time, m.map_name, m.mode, m.is_ranked,
           COALESCE((SELECT json_agg(json_build_object(
                        'team_id', t.team_id, 'outcome', t.outcome, 'score', t.score)
                        ORDER BY t.team_id)
                     FROM match_teams t WHERE t.match_id = m.match_id), '[]'::json),
           json_agg(json_build_object(
               'xuid', mp.xuid::text, 'gamertag', p.gamertag, 'team_id', mp.team_id,
               'outcome', mp.outcome, 'kills', mp.kills, 'deaths', mp.deaths,
               'assists', mp.assists, 'damage_dealt', mp.damage_dealt,
               'personal_score', mp.personal_score, 'mode_stats', mp.mode_stats)
               ORDER BY mp.team_id, mp.xuid)
    FROM matches m
    JOIN match_players mp ON mp.match_id = m.match_id
    JOIN players p ON p.xuid = mp.xuid
    WHERE m.start_time >= %s AND m.start_time < %s AND mp.xuid = ANY(%s)
    GROUP BY m.match_id
    ORDER BY m.start_time
"""


def _old(since, until, with_mode_stats):
    with dbmod.connection() as conn:
        rows = conn.execute(OLD_SQL, (since, until, [int(x) for x in MEMBERS])).fetchall()
    out = []
    for r in rows:
        players = [dict(p) for p in r[6]]
        if not with_mode_stats:
            for p in players:
                p.pop("mode_stats")
        out.append({"match_id": str(r[0]), "start_time": r[1], "map": r[2], "mode": r[3],
                    "ranked": r[4], "teams": r[5], "players": players})
    return out


def _store():
    hist = {x: [] for x in MEMBERS}
    games = [[(A, 0, "win", 30), (B, 0, "win", 4)],                  # group game
             [(A, 0, "loss", 12)],                                   # solo
             [(A, 0, "win", 9), (B, 1, "loss", 7)],                  # two members, rival teams
             [(A, 1, "win", 5), (B, 1, "win", 6), (C, 1, "win", 8)]]  # group of three
    for n, players in enumerate(games, start=1):
        m = match(n, T + dt.timedelta(minutes=20 * n), players)
        for x, *_ in players:
            hist[x].insert(0, m)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, days=3650))


def test_compact_rows_match_the_old_query(database):
    _store()
    since, until = T - dt.timedelta(days=1), T + dt.timedelta(days=1)
    for with_mode_stats in (False, True):
        new = dbmod.matches_since(since, list(MEMBERS), until=until,
                                  with_mode_stats=with_mode_stats)
        assert new == _old(since, until, with_mode_stats)
        assert len(new) == 4


def test_min_squad_keeps_exactly_the_group_games(database):
    _store()
    since = T - dt.timedelta(days=1)
    every = dbmod.matches_since(since, list(MEMBERS))
    group = dbmod.matches_since(since, list(MEMBERS), min_squad=2)
    assert nights.group_games(group, 2) == nights.group_games(every, 2)
    assert len(group) == 2                                      # the solo and split games stay in Neon
    assert len(dbmod.matches_since(since, list(MEMBERS), min_squad=3)) == 1


def test_no_matches_no_names_query(database):
    assert dbmod.matches_since(T, list(MEMBERS)) == []


def test_shared_year_read_is_reused_and_filtered(monkeypatch):
    calls = []
    t1 = T - dt.timedelta(days=300)
    t2 = T

    def fake_matches(since, members, min_squad=None):
        calls.append((since, min_squad))
        return [{"match_id": "m1", "start_time": t1, "teams": [],
                 "players": [{"team_id": 0, "outcome": "win", "xuid": A},
                             {"team_id": 0, "outcome": "win", "xuid": B}]},
                {"match_id": "m2", "start_time": t2, "teams": [],
                 "players": [{"team_id": 0, "outcome": "win", "xuid": A},
                             {"team_id": 0, "outcome": "win", "xuid": B}]}]

    monkeypatch.setattr(mw.db, "matches_since", fake_matches)
    monkeypatch.setattr(mw.db, "rival_rows",
                        lambda ids: [{"match_id": i, "xuid": "9"} for i in ids])
    monkeypatch.setattr(nights, "min_players", lambda: 2)
    mw._shared.clear()
    now = [1000.0]
    since = T - dt.timedelta(days=365)
    g1, r1 = mw.group_games_with_rivals(since, [A, B], clock=lambda: now[0])
    now[0] += 5
    later = T - dt.timedelta(days=100)                          # the second caller starts later
    g2, r2 = mw.group_games_with_rivals(later, [B, A], clock=lambda: now[0])
    assert calls == [(since, 2)]                                # one read, filtered in Postgres
    assert [g[0]["match_id"] for g in g1] == ["m1", "m2"] and len(r1) == 2
    assert [g[0]["match_id"] for g in g2] == ["m2"] and [r["match_id"] for r in r2] == ["m2"]
    now[0] += mw.SHARED_TTL + 1                                 # too old: read again
    mw.group_games_with_rivals(later, [A, B], clock=lambda: now[0])
    assert len(calls) == 2
    mw._shared.clear()


def test_night_without_new_matches_skips_the_year_rebuild(database, monkeypatch):
    _store()
    refreshed = []

    async def fake_refresh(*a, **k):
        refreshed.append(1)

    import wingmen
    monkeypatch.setattr(mw, "refresh", fake_refresh)
    monkeypatch.setattr(wingmen, "refresh", fake_refresh)
    hist = {x: [] for x in MEMBERS}
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, source="night"))
    assert refreshed == [1, 1]                                  # no snapshots yet: rebuilt
    dbmod.save_snapshot("most_wanted", {"x": 1})
    dbmod.save_snapshot("wingmen", {"x": 1})
    refreshed.clear()
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, source="night"))
    assert refreshed == []                                      # fresh snapshots, nothing new
    monkeypatch.setattr(ingest, "WANTED_FRESH_HOURS", 0)
    asyncio.run(ingest.run(FakeHalo(hist), MEMBERS, source="night"))
    assert refreshed == [1, 1]                                  # snapshots too old: rebuilt


def test_compact_rival_rows_match_the_old_query(database):
    _store()
    with dbmod.connection() as conn:
        ids = [r[0] for r in conn.execute("SELECT match_id FROM matches").fetchall()]
        conn.execute("INSERT INTO rivals (xuid, gamertag) VALUES (91, 'r1'), (92, 'r2')")
        for n, mid in enumerate(ids):
            for x in (91, 92)[: 1 + n % 2]:
                conn.execute("INSERT INTO match_rivals (match_id, xuid, start_time, team_id, "
                             "kills, deaths, assists, damage_dealt, personal_score) "
                             "VALUES (%s, %s, now(), 1, %s, 4, 2, NULL, 900)", (mid, x, n))
        conn.commit()
        old = conn.execute("SELECT match_id, xuid, team_id, kills, deaths, assists, "
                           "damage_dealt, personal_score FROM match_rivals "
                           "WHERE match_id = ANY(%s)", (ids,)).fetchall()
    keys = ("match_id", "xuid", "team_id", "kills", "deaths", "assists", "damage_dealt",
            "personal_score")
    old = [{**dict(zip(keys, r)), "match_id": str(r[0]), "xuid": str(r[1])} for r in old]
    new = dbmod.rival_rows(ids)
    key = lambda r: (r["match_id"], r["xuid"])                  # noqa: E731
    assert old and sorted(new, key=key) == sorted(old, key=key)
    assert dbmod.rival_rows([]) == []
