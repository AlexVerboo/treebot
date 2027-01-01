"""
Postgres (Neon) access for TreeBot v2.0. All SQL lives here.

- DATABASE_URL turns the database on. Without it every caller skips the DB and the bot
  works exactly as in v1 (Sheets only). In GitHub Actions the secret is NEON_PROD_POOLER,
  mapped to DATABASE_URL in the workflows; on Render the variable is DATABASE_URL.
- Use Neon's *pooled* connection string (host with "-pooler"). The pooler is PgBouncer in
  transaction mode, which does not support prepared statements, so they are turned off
  (prepare_threshold=None).
- sslmode=require is forced for any host that is not local.
- The pool keeps no idle connections (min_size=0, max_idle=60 s), so Neon can suspend its
  compute when nobody is using it (the free plan counts compute hours).

psycopg is imported lazily: importing this module never fails, even if the package is missing.
"""

import datetime as dt
import os
import threading
import uuid
from contextlib import contextmanager

CDMX = dt.timezone(dt.timedelta(hours=-6))   # Mexico City has no DST since 2022
CONNECT_TIMEOUT = int(os.getenv("DB_CONNECT_TIMEOUT", "10"))
POOL_MAX = int(os.getenv("DB_POOL_MAX", "4"))

_pool = None
_pool_lock = threading.Lock()


class DatabaseDisabled(RuntimeError):
    """DATABASE_URL is not set."""


def url():
    return (os.getenv("DATABASE_URL") or "").strip()


def enabled():
    return bool(url())


def conninfo(raw=None):
    """Connection string with sslmode=require added when it is missing (non-local hosts)."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    raw = raw if raw is not None else url()
    if not raw:
        raise DatabaseDisabled("DATABASE_URL is not set")
    params = conninfo_to_dict(raw)
    host = str(params.get("host") or "")
    local = host in ("", "localhost", "127.0.0.1", "::1") or host.startswith("/")
    if not local and "sslmode" not in params:
        params["sslmode"] = "require"
    return make_conninfo(**params)


def _connect_kwargs():
    return {"prepare_threshold": None, "connect_timeout": CONNECT_TIMEOUT,
            "application_name": os.getenv("DB_APP_NAME", "treebot")}


def get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            from psycopg_pool import ConnectionPool
            _pool = ConnectionPool(conninfo(), min_size=0, max_size=POOL_MAX, max_idle=60,
                                   timeout=CONNECT_TIMEOUT + 5, kwargs=_connect_kwargs(),
                                   name="treebot", open=True)
        return _pool


def close():
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def connection(timeout=None):
    """A pooled connection. Commits on success, rolls back on error."""
    with get_pool().connection(timeout=timeout) as conn:
        yield conn


def connect_direct(timeout=None):
    """One connection outside the pool (migrations, health checks)."""
    import psycopg
    kwargs = _connect_kwargs()
    if timeout:
        kwargs["connect_timeout"] = max(1, int(timeout))
    return psycopg.connect(conninfo(), **kwargs)


def _jsonb(value):
    from psycopg.types.json import Jsonb
    return None if value is None else Jsonb(value)


def _uuid(value):
    if value is None or isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


# ==============================
# Health
# ==============================
def health(timeout=3):
    """{"status": "ok", "last_ingest": {...} | None}. Raises if the DB does not answer."""
    with connect_direct(timeout=timeout) as conn:
        conn.execute(f"SET statement_timeout = {int(timeout * 1000)}")
        conn.execute("SELECT 1")
        last = None
        try:
            row = conn.execute(
                "SELECT source, started_at, finished_at, new_matches, status "
                "FROM ingest_runs ORDER BY id DESC LIMIT 1").fetchone()
        except Exception:      # tables not created yet (migrate.py not run)
            row = None
        if row:
            last = {"source": row[0], "started_at": row[1].isoformat(),
                    "finished_at": row[2].isoformat() if row[2] else None,
                    "new_matches": row[3], "status": row[4]}
        return {"status": "ok", "last_ingest": last}


# ==============================
# Players
# ==============================
def sync_players(members):
    """Mirror the Sheets members list. members: {xuid (str|int): gamertag}.
    Inserts new members, renames, reactivates, and marks missing ones inactive.
    Returns the xuids (str) that are new or came back: they need a longer backfill."""
    if not members:          # empty list = Sheets problem, never deactivate everyone
        return []
    wanted = {int(x): gt for x, gt in members.items()}
    with connection() as conn, conn.transaction():
        before = dict(conn.execute("SELECT xuid, active FROM players").fetchall())
        # 1) free the gamertags of people who left (unique index on active gamertags)
        conn.execute("UPDATE players SET active = false, updated_at = now() "
                     "WHERE active AND NOT (xuid = ANY(%s))", (list(wanted),))
        # 2) add new members, rename and reactivate (rows that did not change are not touched)
        for xuid, gt in wanted.items():
            conn.execute(
                "INSERT INTO players (xuid, gamertag) VALUES (%s, %s) "
                "ON CONFLICT (xuid) DO UPDATE SET gamertag = EXCLUDED.gamertag, active = true, "
                "updated_at = now() "
                "WHERE players.gamertag IS DISTINCT FROM EXCLUDED.gamertag OR NOT players.active",
                (xuid, gt))
    return [str(x) for x in wanted if before.get(x) is not True]


def save_gamerpics(pics):
    """pics: {xuid (str|int): image URL}. Only rows whose URL changed are written. Returns that count."""
    if not pics:
        return 0
    n = 0
    with connection() as conn, conn.transaction():
        for xuid, url in pics.items():
            cur = conn.execute(
                "UPDATE players SET gamerpic = %s, gamerpic_at = now() "
                "WHERE xuid = %s AND gamerpic IS DISTINCT FROM %s", (url, int(xuid), url))
            n += cur.rowcount
    return n


def gamerpics():
    """{gamertag key (lowercase, no spaces): URL} of the active members that have one."""
    with connection() as conn:
        rows = conn.execute("SELECT gamertag, gamerpic FROM players "
                            "WHERE active AND gamerpic IS NOT NULL").fetchall()
    return {"".join(gt.lower().split()): url for gt, url in rows}


def import_players(rows):
    """One-time import: rows = [(xuid, gamertag, active)]. Existing rows are left alone."""
    with connection() as conn, conn.transaction():
        n = 0
        for xuid, gt, active in rows:
            cur = conn.execute("INSERT INTO players (xuid, gamertag, active) VALUES (%s, %s, %s) "
                               "ON CONFLICT DO NOTHING", (int(xuid), gt, active))
            n += cur.rowcount
        return n


# ==============================
# Matches
# ==============================
def existing_rows(match_ids):
    """{(match_id str, xuid str)} already stored, among the given match ids."""
    ids = [_uuid(m) for m in match_ids]
    if not ids:
        return set()
    with connection() as conn:
        rows = conn.execute("SELECT match_id, xuid FROM match_players WHERE match_id = ANY(%s)",
                            (ids,)).fetchall()
    return {(str(m), str(x)) for m, x in rows}


MATCH_COLS = ("match_id", "start_time", "end_time", "duration_s", "map_asset_id",
              "map_version_id", "map_name", "mode", "mode_category", "playlist_id",
              "playlist_name", "lifecycle", "is_ranked", "season_id", "variant_name")
TEAM_COLS = ("match_id", "team_id", "outcome", "rank", "score")
PLAYER_COLS = ("match_id", "xuid", "start_time", "team_id", "outcome", "rank", "kills",
               "deaths", "assists", "damage_dealt", "damage_taken", "shots_fired", "shots_hit",
               "accuracy", "score", "personal_score", "headshot_kills", "melee_kills",
               "grenade_kills", "power_weapon_kills", "callout_assists", "max_killing_spree",
               "driver_assists", "vehicle_destroys", "hijacks", "time_played_s",
               "joined_in_progress", "present_at_completion", "mode_stats", "medals")
UUID_COLS = {"match_id", "map_asset_id", "map_version_id", "playlist_id"}
JSON_COLS = {"mode_stats", "medals"}


def _values(cols, row):
    out = []
    for c in cols:
        v = row.get(c)
        if c in UUID_COLS:
            v = _uuid(v)
        elif c in JSON_COLS:
            v = _jsonb(v)
        elif c == "xuid":
            v = int(v)
        out.append(v)
    return out


def _insert_sql(table, cols):
    return (f"INSERT INTO {table} ({', '.join(cols)}) "
            f"VALUES ({', '.join(['%s'] * len(cols))}) ON CONFLICT DO NOTHING")


RIVAL_COLS = ("match_id", "xuid", "start_time", "team_id", "outcome", "rank", "kills", "deaths",
              "assists", "damage_dealt", "damage_taken", "accuracy", "score", "personal_score",
              "time_played_s", "present_at_completion", "left_in_progress")


def save_match(match, teams, players, rivals=None):
    """Stores one match atomically (all or nothing). Already stored rows are skipped
    (ON CONFLICT DO NOTHING), so calling it twice is harmless.
    rivals: the non-member rows (ingest.rival_rows); when given, the match is marked
    rivals_saved. Returns (match_was_new, player_rows_added)."""
    with connection() as conn, conn.transaction():
        new = conn.execute(_insert_sql("matches", MATCH_COLS),
                           _values(MATCH_COLS, match)).rowcount == 1
        for t in teams:
            conn.execute(_insert_sql("match_teams", TEAM_COLS), _values(TEAM_COLS, t))
        added = 0
        for p in players:
            added += conn.execute(_insert_sql("match_players", PLAYER_COLS),
                                  _values(PLAYER_COLS, p)).rowcount
        if rivals is not None:
            with conn.cursor() as cur:
                if rivals:
                    cur.executemany("INSERT INTO rivals (xuid) VALUES (%s) ON CONFLICT DO NOTHING",
                                    [(int(r["xuid"]),) for r in rivals])
                    cur.executemany(_insert_sql("match_rivals", RIVAL_COLS),
                                    [_values(RIVAL_COLS, r) for r in rivals])
                cur.execute("UPDATE matches SET rivals_saved = true WHERE match_id = %s",
                            (_uuid(match["match_id"]),))
    return new, added


def save_matches(items, done_ids=()):
    """Stores several matches in ONE transaction (history.py fill): all or nothing.
    items: [(match, teams, players, rivals)] as for save_match (rivals None = not kept).
    Every item's match id, plus done_ids, is marked done in history_queue in the same
    transaction, so a match is never marked done without its rows. Rows go in sorted by key so
    two writers (a block and the nightly ingestion) always lock them in the same order.
    Returns (new matches, member rows added)."""
    items = sorted(items, key=lambda it: str(it[0]["match_id"]))
    if not items and not done_ids:
        return 0, 0
    teams = sorted((t for it in items for t in it[1]),
                   key=lambda t: (str(t["match_id"]), t["team_id"]))
    players = sorted((p for it in items for p in it[2]),
                     key=lambda p: (str(p["match_id"]), int(p["xuid"])))
    with_rivals = [it for it in items if it[3] is not None]
    rivals = sorted((r for it in with_rivals for r in it[3]),
                    key=lambda r: (str(r["match_id"]), int(r["xuid"])))
    done = sorted({_uuid(it[0]["match_id"]) for it in items} | {_uuid(m) for m in done_ids},
                  key=str)
    new = added = 0
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        if items:
            cur.executemany(_insert_sql("matches", MATCH_COLS),
                            [_values(MATCH_COLS, it[0]) for it in items])
            new = max(cur.rowcount, 0)
        if teams:
            cur.executemany(_insert_sql("match_teams", TEAM_COLS),
                            [_values(TEAM_COLS, t) for t in teams])
        if players:
            cur.executemany(_insert_sql("match_players", PLAYER_COLS),
                            [_values(PLAYER_COLS, p) for p in players])
            added = max(cur.rowcount, 0)
        if rivals:
            cur.executemany("INSERT INTO rivals (xuid) VALUES (%s) ON CONFLICT DO NOTHING",
                            [(x,) for x in sorted({int(r["xuid"]) for r in rivals})])
            cur.executemany(_insert_sql("match_rivals", RIVAL_COLS),
                            [_values(RIVAL_COLS, r) for r in rivals])
        if with_rivals:
            cur.execute("UPDATE matches SET rivals_saved = true WHERE match_id = ANY(%s)",
                        (sorted({_uuid(it[0]["match_id"]) for it in with_rivals}, key=str),))
        if done:
            cur.execute("UPDATE history_queue SET status = 'done', done_at = now(), "
                        "last_error = NULL WHERE match_id = ANY(%s)", (done,))
    return new, added


def rivals_saved(match_ids):
    """The match ids (str), among the given ones, whose rivals are already stored."""
    ids = [_uuid(m) for m in match_ids]
    if not ids:
        return set()
    with connection() as conn:
        rows = conn.execute("SELECT match_id FROM matches WHERE match_id = ANY(%s) "
                            "AND rivals_saved", (ids,)).fetchall()
    return {str(r[0]) for r in rows}


# ==============================
# Rivals (Most Wanted, Phase 4)
# ==============================
def rival_rows(match_ids):
    """Non-member rows of these matches: [{match_id, xuid, team_id, kills, deaths, assists,
    damage_dealt, personal_score}] (xuid and match_id as str)."""
    ids = [_uuid(m) for m in match_ids]
    if not ids:
        return []
    # One row per match with its rivals as compact arrays: the match id travels once instead
    # of once per rival (a year of group games is ~35k rival rows; Neon network transfer).
    with connection() as conn:
        rows = conn.execute(
            "SELECT match_id, json_agg(json_build_array(xuid::text, team_id, kills, deaths, "
            "assists, damage_dealt, personal_score)) FROM match_rivals "
            "WHERE match_id = ANY(%s) GROUP BY match_id", (ids,)).fetchall()
    keys = ("xuid", "team_id", "kills", "deaths", "assists", "damage_dealt", "personal_score")
    return [{"match_id": str(mid), **dict(zip(keys, r))} for mid, rivals in rows for r in rivals]


def rival_profiles(xuids):
    """{xuid str: {gamertag, gamerpic, profile_at}} for the given rivals."""
    ids = [int(x) for x in xuids]
    if not ids:
        return {}
    with connection() as conn:
        rows = conn.execute("SELECT xuid, gamertag, gamerpic, profile_at FROM rivals "
                            "WHERE xuid = ANY(%s)", (ids,)).fetchall()
    return {str(x): {"gamertag": gt, "gamerpic": pic, "profile_at": at}
            for x, gt, pic, at in rows}


def save_rival_profiles(profiles):
    """profiles: {xuid: (gamertag, gamerpic URL or None)}. Creates missing rivals (a declared
    nemesis may not have played us yet) and stamps profile_at. Returns rows written."""
    if not profiles:
        return 0
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO rivals (xuid, gamertag, gamerpic, profile_at) VALUES (%s, %s, %s, now()) "
            "ON CONFLICT (xuid) DO UPDATE SET gamertag = EXCLUDED.gamertag, "
            "gamerpic = COALESCE(EXCLUDED.gamerpic, rivals.gamerpic), profile_at = now()",
            [(int(x), gt, pic) for x, (gt, pic) in profiles.items()])
    return len(profiles)


def find_rival(gamertag):
    """xuid str of a stored rival with that gamertag (ignoring case and spaces), or None."""
    key = "".join((gamertag or "").lower().split())
    if not key:
        return None
    with connection() as conn:
        row = conn.execute("SELECT xuid FROM rivals WHERE lower(replace(gamertag, ' ', '')) = %s "
                           "ORDER BY profile_at DESC NULLS LAST LIMIT 1", (key,)).fetchone()
    return None if row is None else str(row[0])


NEMESIS_COLS = ("gamertag", "xuid", "alias", "notes", "declared_by", "declared_on", "position")


def sync_nemeses(rows):
    """Replaces the declared nemeses with the sheet's rows ([{gamertag, xuid, alias, notes,
    declared_by, declared_on, position}]). Returns how many are stored."""
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM nemeses")
        if rows:
            cur.executemany(
                f"INSERT INTO nemeses ({', '.join(NEMESIS_COLS)}) "
                f"VALUES ({', '.join(['%s'] * len(NEMESIS_COLS))}) ON CONFLICT DO NOTHING",
                [tuple(int(r[c]) if c == "xuid" and r.get(c) else r.get(c)
                       for c in NEMESIS_COLS) for r in rows])
    return len(rows)


HONORARY_COLS = ("gamertag", "xuid", "alias", "notes", "nominated_by", "nominated_on",
                 "position")


def sync_honoraries(rows):
    """Replaces the Honorary Trees with the sheet's rows ([{gamertag, xuid, alias, notes,
    nominated_by, nominated_on, position}]). Returns how many are stored."""
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM honoraries")
        if rows:
            cur.executemany(
                f"INSERT INTO honoraries ({', '.join(HONORARY_COLS)}) "
                f"VALUES ({', '.join(['%s'] * len(HONORARY_COLS))}) ON CONFLICT DO NOTHING",
                [tuple(int(r[c]) if c == "xuid" and r.get(c) else r.get(c)
                       for c in HONORARY_COLS) for r in rows])
    return len(rows)


def honoraries():
    """Honorary Trees in sheet order: [{gamertag, xuid (str|None), alias, notes, nominated_by,
    nominated_on}]."""
    with connection() as conn:
        rows = conn.execute(f"SELECT {', '.join(HONORARY_COLS)} FROM honoraries "
                            "ORDER BY position, lower(gamertag)").fetchall()
    out = []
    for r in rows:
        d = dict(zip(HONORARY_COLS, r))
        d["xuid"] = str(d["xuid"]) if d["xuid"] is not None else None
        d["nominated_on"] = d["nominated_on"].isoformat() if d["nominated_on"] else None
        out.append(d)
    return out


def save_snapshot(key, payload):
    """Stores a precomputed page (site_snapshots, migration 009)."""
    with connection() as conn, conn.transaction():
        conn.execute("INSERT INTO site_snapshots (key, payload, built_at) VALUES (%s, %s, now()) "
                     "ON CONFLICT (key) DO UPDATE SET payload = EXCLUDED.payload, "
                     "built_at = now()", (key, _jsonb(payload)))


def snapshot_age_hours(key):
    """Hours since that snapshot was built, or None without one."""
    with connection() as conn:
        row = conn.execute("SELECT extract(epoch FROM now() - built_at) / 3600 "
                           "FROM site_snapshots WHERE key = %s", (key,)).fetchone()
    return float(row[0]) if row else None


def get_snapshot(key):
    """The stored payload of that page, or None."""
    with connection() as conn:
        row = conn.execute("SELECT payload FROM site_snapshots WHERE key = %s",
                           (key,)).fetchone()
    return row[0] if row else None


def nemeses():
    """Declared nemeses in sheet order: [{gamertag, xuid (str|None), alias, notes, declared_by,
    declared_on}]."""
    with connection() as conn:
        rows = conn.execute(f"SELECT {', '.join(NEMESIS_COLS)} FROM nemeses "
                            "ORDER BY position, lower(gamertag)").fetchall()
    out = []
    for r in rows:
        d = dict(zip(NEMESIS_COLS, r))
        d["xuid"] = str(d["xuid"]) if d["xuid"] is not None else None
        d["declared_on"] = d["declared_on"].isoformat() if d["declared_on"] else None
        d.pop("position")
        out.append(d)
    return out


def matches_since(since, xuids, until=None, with_mode_stats=False, min_squad=None):
    """Matches in [since, until) with the given members' rows, oldest first.
    [{match_id, start_time, map, mode, ranked, teams: [...], players: [...]}]
    with_mode_stats: each player row also carries its mode_stats (flag caps, zone time...),
    for the objective leaders and the Objective MVP (objective.py). Off by default: the long
    queries (Most Wanted, Wingmen) do not need it.
    min_squad: only matches where at least that many of the given members played on one team
    (the group games of nights.group_games), filtered in Postgres so a year of solo games never
    leaves Neon.
    Neon network transfer: rows travel as compact JSON arrays (no repeated key names) and the
    gamertags are read once, then turned back into the same dicts as before."""
    ids = [int(x) for x in xuids]
    until = until or dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
    group = ""
    params = [since, until, ids]
    if min_squad:
        group = """
          AND m.match_id IN (
              SELECT gp.match_id FROM match_players gp
              JOIN matches gm ON gm.match_id = gp.match_id
              WHERE gm.start_time >= %s AND gm.start_time < %s AND gp.xuid = ANY(%s)
              GROUP BY gp.match_id, gp.team_id HAVING count(*) >= %s)"""
        params += [since, until, ids, int(min_squad)]
    sql = """
        SELECT m.match_id, m.start_time, m.map_name, m.mode, m.is_ranked,
               COALESCE((SELECT json_agg(json_build_array(t.team_id, t.outcome, t.score)
                                         ORDER BY t.team_id)
                         FROM match_teams t WHERE t.match_id = m.match_id), '[]'::json),
               json_agg(json_build_array(
                   mp.xuid::text, mp.team_id, mp.outcome, mp.kills, mp.deaths, mp.assists,
                   mp.damage_dealt, mp.personal_score{extra})
                   ORDER BY mp.team_id, mp.xuid)
        FROM matches m
        JOIN match_players mp ON mp.match_id = m.match_id
        WHERE m.start_time >= %s AND m.start_time < %s AND mp.xuid = ANY(%s){group}
        GROUP BY m.match_id
        ORDER BY m.start_time
    """.replace("{extra}", ", mp.mode_stats" if with_mode_stats else "").replace("{group}", group)
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
        names = dict(conn.execute("SELECT xuid::text, gamertag FROM players WHERE xuid = ANY(%s)",
                                  (ids,)).fetchall()) if rows else {}
    return [{"match_id": str(r[0]), "start_time": r[1], "map": r[2], "mode": r[3],
             "ranked": r[4],
             "teams": [{"team_id": t[0], "outcome": t[1], "score": t[2]} for t in r[5]],
             "players": [_match_player(p, names, with_mode_stats) for p in r[6]]}
            for r in rows]


def _match_player(p, names, with_mode_stats):
    out = {"xuid": p[0], "gamertag": names.get(p[0]), "team_id": p[1], "outcome": p[2],
           "kills": p[3], "deaths": p[4], "assists": p[5], "damage_dealt": p[6],
           "personal_score": p[7]}
    if with_mode_stats:
        out["mode_stats"] = p[8]
    return out


# ==============================
# Full history backfill (history.py)
# ==============================
def history_scan_targets(xuids):
    """{xuid str: next_start} of the given members whose history is not fully scanned yet.
    Members seen for the first time get a row (they start at offset 0)."""
    ids = [int(x) for x in xuids]
    if not ids:
        return {}
    with connection() as conn, conn.transaction():
        conn.execute("INSERT INTO history_scan (xuid) SELECT unnest(%s::bigint[]) "
                     "ON CONFLICT DO NOTHING", (ids,))
        rows = conn.execute("SELECT xuid, next_start FROM history_scan "
                            "WHERE xuid = ANY(%s) AND done_at IS NULL ORDER BY xuid",
                            (ids,)).fetchall()
    return {str(x): n for x, n in rows}


def history_save_page(xuid, entries, next_start, done, oldest=None):
    """One history page, atomically: queue `entries` [(match_id, start_time)] for this member
    (a match already queued by another member just gains this xuid) and move the cursor."""
    x = int(xuid)
    with connection() as conn, conn.transaction():
        if entries:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO history_queue (match_id, start_time, xuids) "
                    "VALUES (%s, %s, ARRAY[%s]::bigint[]) "
                    "ON CONFLICT (match_id) DO UPDATE SET xuids = "
                    "(SELECT array_agg(DISTINCT v) FROM unnest(history_queue.xuids || EXCLUDED.xuids) v)",
                    # sorted: two scan workers sharing a match lock its row in the same order
                    sorted(((_uuid(m), t, x) for m, t in entries), key=lambda r: str(r[0])))
        conn.execute(
            "UPDATE history_scan SET next_start = %s, pages = pages + 1, queued = queued + %s, "
            "oldest = LEAST(COALESCE(oldest, %s), %s), "
            "done_at = CASE WHEN %s THEN now() ELSE NULL END, updated_at = now() WHERE xuid = %s",
            (next_start, len(entries), oldest, oldest, done, x))


def history_next(limit, exclude=()):
    """Pending queue rows, newest first: [(match_id str, start_time, [xuid str])]."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT match_id, start_time, xuids FROM history_queue WHERE status = 'pending' "
            "AND NOT (match_id = ANY(%s)) ORDER BY start_time DESC LIMIT %s",
            ([_uuid(m) for m in exclude], limit)).fetchall()
    return [(str(m), t, [str(x) for x in xs]) for m, t, xs in rows]


def history_done(match_ids):
    ids = [_uuid(m) for m in match_ids]
    if ids:
        with connection() as conn:
            conn.execute("UPDATE history_queue SET status = 'done', done_at = now(), "
                         "last_error = NULL WHERE match_id = ANY(%s)", (ids,))


def history_error(match_id, error, max_tries=3):
    """Counts a failed fetch; after max_tries the match is left as 'failed' (not retried)."""
    with connection() as conn:
        conn.execute("UPDATE history_queue SET tries = tries + 1, last_error = %s, "
                     "status = CASE WHEN tries + 1 >= %s THEN 'failed' ELSE 'pending' END "
                     "WHERE match_id = %s", (str(error)[:200], max_tries, _uuid(match_id)))


def history_status():
    """Progress numbers for the logs and the workflow summary."""
    with connection() as conn:
        scan = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE s.done_at IS NOT NULL), "
            "COALESCE(sum(s.pages), 0), min(s.oldest) "
            "FROM players p LEFT JOIN history_scan s USING (xuid) WHERE p.active").fetchone()
        queue = dict(conn.execute("SELECT status, count(*) FROM history_queue "
                                  "GROUP BY status").fetchall())
        span = conn.execute(
            "SELECT min(start_time) FILTER (WHERE status = 'done'), "
            "max(start_time) FILTER (WHERE status = 'pending') FROM history_queue").fetchone()
    return {"members": scan[0], "scanned": scan[1], "pages": int(scan[2]), "oldest_seen": scan[3],
            "pending": queue.get("pending", 0), "done": queue.get("done", 0),
            "failed": queue.get("failed", 0), "filled_back_to": span[0],
            "next_pending": span[1]}


# ==============================
# Ingestion log
# ==============================
def start_run(source):
    with connection() as conn:
        return conn.execute("INSERT INTO ingest_runs (source) VALUES (%s) RETURNING id",
                            (source,)).fetchone()[0]


def finish_run(run_id, status, new_matches=0, new_rows=0, errors=0):
    with connection() as conn:
        conn.execute("UPDATE ingest_runs SET finished_at = now(), status = %s, new_matches = %s, "
                     "new_rows = %s, errors = %s WHERE id = %s",
                     (status, new_matches, new_rows, errors, run_id))


# ==============================
# Stats snapshots
# ==============================
SNAPSHOT_COLS = ("xuid", "snapshot_date", "season", "matches", "wins", "losses", "kills",
                 "deaths", "assists", "damage_dealt", "damage_taken", "accuracy",
                 "time_played_s", "row", "record")


def today_cdmx():
    return dt.datetime.now(CDMX).date()


def save_snapshots(snapshots, overwrite=True):
    """snapshots: dicts with SNAPSHOT_COLS. Same player + day + season: the newest run wins
    (overwrite=True) or the existing row is kept (overwrite=False, used by the Sheets import)."""
    cols = ", ".join(SNAPSHOT_COLS)
    marks = ", ".join(["%s"] * len(SNAPSHOT_COLS))
    if overwrite:
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in SNAPSHOT_COLS[3:])
        conflict = f"DO UPDATE SET {updates}, taken_at = now()"
    else:
        conflict = "DO NOTHING"
    sql = (f"INSERT INTO stats_snapshots ({cols}) VALUES ({marks}) "
           f"ON CONFLICT (xuid, snapshot_date, season) {conflict}")
    n = 0
    with connection() as conn, conn.transaction():
        for s in snapshots:
            vals = [s.get(c) for c in SNAPSHOT_COLS]
            vals[0] = int(vals[0])
            vals[2] = vals[2] or ""
            vals[13] = _jsonb(vals[13])
            vals[14] = _jsonb(vals[14])
            n += conn.execute(sql, vals).rowcount
    return n


# ==============================
# Night awards (Phase 3)
# ==============================
def active_members():
    """{xuid str: gamertag} of the active members, as last synced from Sheets."""
    with connection() as conn:
        rows = conn.execute("SELECT xuid, gamertag FROM players WHERE active").fetchall()
    return {str(x): gt for x, gt in rows}


def player_totals(xuids, since, until):
    """Sum of every match (any playlist, solo or with the group) per member in [since, until).
    {xuid str: {"games", "kills", "deaths", "assists"}}"""
    ids = [int(x) for x in xuids]
    if not ids:
        return {}
    sql = """
        SELECT xuid, count(*), sum(kills), sum(deaths), sum(assists)
        FROM match_players
        WHERE xuid = ANY(%s) AND start_time >= %s AND start_time < %s AND kills IS NOT NULL
        GROUP BY xuid
    """
    with connection() as conn:
        rows = conn.execute(sql, (ids, since, until)).fetchall()
    return {str(r[0]): {"games": r[1], "kills": r[2] or 0, "deaths": r[3] or 0,
                        "assists": r[4] or 0} for r in rows}


def claim_awards(night_date, games, payload, message):
    """Reserves the night. True only for the first caller: that one posts."""
    with connection() as conn:
        cur = conn.execute(
            "INSERT INTO night_awards (night_date, games, payload, message) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
            (night_date, games, _jsonb(payload), message))
        return cur.rowcount == 1


def save_awards(night_date, games, payload, message):
    """Stores (or refreshes) the awards of a night without posting them. Since the awards
    travel inside the ggs / 6 am recap, a later run simply replaces an earlier one."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO night_awards (night_date, games, payload, message) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (night_date) DO UPDATE SET "
            "games = EXCLUDED.games, payload = EXCLUDED.payload, message = EXCLUDED.message, "
            "posted_at = now()",
            (night_date, games, _jsonb(payload), message))


def release_awards(night_date):
    """Undo claim_awards() when posting to GroupMe failed, so the next run retries."""
    with connection() as conn:
        conn.execute("DELETE FROM night_awards WHERE night_date = %s", (night_date,))


def awards_for(night_date):
    with connection() as conn:
        row = conn.execute("SELECT games, payload, message, posted_at FROM night_awards "
                           "WHERE night_date = %s", (night_date,)).fetchone()
    return None if row is None else {"games": row[0], "payload": row[1], "message": row[2],
                                     "posted_at": row[3]}


# ==============================
# Game nights (Phase 3.5)
# ==============================
# Mexico City evening a match belongs to: shift the local time back 16 h, so 16:00 becomes
# midnight of the same date. nights.py then filters by the exact 16:00-10:00 window.
_NIGHT_OF = "((start_time AT TIME ZONE 'America/Mexico_City') - interval '16 hours')::date"


def all_player_xuids():
    """Every member ever stored (active or not), so old nights keep who came."""
    with connection() as conn:
        return [str(r[0]) for r in conn.execute("SELECT xuid FROM players").fetchall()]


def night_dates_with_matches(first, last):
    """Night dates in [first, last] that have at least one stored match."""
    with connection() as conn:
        rows = conn.execute(
            f"SELECT DISTINCT {_NIGHT_OF} AS d FROM matches "
            "WHERE start_time >= %s AND start_time < %s ORDER BY d",
            (dt.datetime.combine(first, dt.time(16), CDMX),
             dt.datetime.combine(last + dt.timedelta(days=1), dt.time(10), CDMX))).fetchall()
    return [r[0] for r in rows if first <= r[0] <= last]


def night_dates_saved(first, last):
    with connection() as conn:
        rows = conn.execute("SELECT night_date FROM game_nights WHERE night_date BETWEEN %s AND %s",
                            (first, last)).fetchall()
    return [r[0] for r in rows]


NIGHT_LOCK = 7_302_021   # advisory-lock namespace for game_nights (second key: the date)


@contextmanager
def nights_lock(night_dates):
    """Holds a Postgres advisory lock per night while those nights are recomputed (read +
    write), so a history block, "Ingest matches" and ggs never rebuild the same night at the
    same time. Without it a slower writer could read a night before a new match was committed
    and save its stale numbers after the other writer's correct ones.
    Locks are taken in date order (no deadlocks between two ranges) inside one transaction on
    its own pooled connection: transaction-level, so safe behind Neon's pooler."""
    with connection() as conn, conn.transaction():
        keys = sorted({d.toordinal() for d in night_dates})
        conn.execute("SELECT count(pg_advisory_xact_lock(%s, k)) FROM unnest(%s::int[]) "
                     "WITH ORDINALITY AS u(k, i)", (NIGHT_LOCK, keys))   # one round trip
        yield


def night_lock(night_date):
    return nights_lock([night_date])


def save_night(night_date, summary, games=None):
    """Writes the recap and the attendance of one night (nights.summarize() output, or None).
    games: nights.game_rows() of that night, for night_games (None = leave them as they are).
    Keeps ggs_requested_at and auto_posted_at. A night without group games only keeps a row
    if it already had one (e.g. somebody said ggs), with games = 0."""
    save_nights([(night_date, summary, games)])


def save_nights(rows):
    """save_night for many nights in ONE transaction and a handful of statements.
    rows: [(night_date, summary or None, games or None)]."""
    empty = [d for d, summary, _ in rows if summary is None]
    full = [(d, summary, games) for d, summary, games in rows if summary is not None]
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        if empty:
            cur.execute("DELETE FROM night_attendance WHERE night_date = ANY(%s)", (empty,))
            cur.execute("DELETE FROM night_games WHERE night_date = ANY(%s)", (empty,))
            cur.execute("UPDATE game_nights SET games = 0, wins = 0, losses = 0, ties = 0, "
                        "first_game_at = NULL, last_game_at = NULL, summary = NULL, "
                        "updated_at = now() WHERE night_date = ANY(%s)", (empty,))
        if not full:
            return
        cur.executemany(
            "INSERT INTO game_nights (night_date, games, wins, losses, ties, first_game_at, "
            "last_game_at, summary, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now()) "
            "ON CONFLICT (night_date) DO UPDATE SET games = EXCLUDED.games, "
            "wins = EXCLUDED.wins, losses = EXCLUDED.losses, ties = EXCLUDED.ties, "
            "first_game_at = EXCLUDED.first_game_at, last_game_at = EXCLUDED.last_game_at, "
            "summary = EXCLUDED.summary, updated_at = now()",
            [(d, s["games"], s["wins"], s["losses"], s["ties"], s["first_game_at"],
              s["last_game_at"], _jsonb(s)) for d, s, _ in full])
        dates = [d for d, _, _ in full]
        cur.execute("DELETE FROM night_attendance WHERE night_date = ANY(%s)", (dates,))
        attendance = [(d, int(p["xuid"]), p["games"]) for d, s, _ in full for p in s["players"]]
        if attendance:
            cur.executemany("INSERT INTO night_attendance (night_date, xuid, games) "
                            "VALUES (%s, %s, %s)", attendance)
        with_games = [(d, games) for d, _, games in full if games is not None]
        if with_games:
            cur.execute("DELETE FROM night_games WHERE night_date = ANY(%s)",
                        ([d for d, _ in with_games],))
            games = [(d, _uuid(g["match_id"]), g["start_time"], g["team_id"], g["map"],
                      g["mode"], g["outcome"]) for d, gs in with_games for g in gs]
            if games:
                cur.executemany(
                    "INSERT INTO night_games (night_date, match_id, start_time, team_id, map, "
                    "mode, outcome) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    games)


def record_ggs(night_date, at):
    """Remembers the first ggs of the night (the 6 am recap is skipped when there was one).
    Returns True if this was the first one."""
    with connection() as conn:
        row = conn.execute(
            "INSERT INTO game_nights (night_date, ggs_requested_at) VALUES (%s, %s) "
            "ON CONFLICT (night_date) DO UPDATE "
            "SET ggs_requested_at = COALESCE(game_nights.ggs_requested_at, EXCLUDED.ggs_requested_at) "
            "RETURNING ggs_requested_at", (night_date, at)).fetchone()
    return row[0] == at


def claim_morning_post(night_date):
    """Reserves the 6 am recap: only for a night with group games, nobody said ggs, and not
    posted yet. True only for the first caller: that one posts."""
    with connection() as conn:
        cur = conn.execute(
            "UPDATE game_nights SET auto_posted_at = now() WHERE night_date = %s AND games > 0 "
            "AND ggs_requested_at IS NULL AND auto_posted_at IS NULL", (night_date,))
        return cur.rowcount == 1


def release_morning_post(night_date):
    """Undo claim_morning_post() when GroupMe failed, so the next run retries."""
    with connection() as conn:
        conn.execute("UPDATE game_nights SET auto_posted_at = NULL WHERE night_date = %s",
                     (night_date,))


_NIGHT_COLS = ("night_date", "games", "wins", "losses", "ties", "first_game_at", "last_game_at",
               "summary", "ggs_requested_at", "auto_posted_at", "updated_at")


def _night(row):
    return None if row is None else dict(zip(_NIGHT_COLS, row))


def get_night(night_date):
    with connection() as conn:
        return _night(conn.execute(f"SELECT {', '.join(_NIGHT_COLS)} FROM game_nights "
                                   "WHERE night_date = %s", (night_date,)).fetchone())


def latest_night(on_or_before):
    """Most recent night with group games on or before that date."""
    with connection() as conn:
        return _night(conn.execute(
            f"SELECT {', '.join(_NIGHT_COLS)} FROM game_nights WHERE games > 0 "
            "AND night_date <= %s ORDER BY night_date DESC LIMIT 1", (on_or_before,)).fetchone())


def next_night(on_or_after):
    """Oldest night with group games on or after that date."""
    with connection() as conn:
        return _night(conn.execute(
            f"SELECT {', '.join(_NIGHT_COLS)} FROM game_nights WHERE games > 0 "
            "AND night_date >= %s ORDER BY night_date LIMIT 1", (on_or_after,)).fetchone())


def night_attendance(night_date):
    """[{xuid, gamertag, gamerpic, games}] of who came, most games first."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT a.xuid, p.gamertag, p.gamerpic, a.games FROM night_attendance a "
            "JOIN players p ON p.xuid = a.xuid WHERE a.night_date = %s "
            "ORDER BY a.games DESC, lower(p.gamertag)", (night_date,)).fetchall()
    return [{"xuid": str(r[0]), "gamertag": r[1], "gamerpic": r[2] or "", "games": r[3]}
            for r in rows]


def calendar_month(first, last):
    """[{date, games, wins, losses, ties, players}] for the nights with group games."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT g.night_date, g.games, g.wins, g.losses, g.ties, "
            "(SELECT count(*) FROM night_attendance a WHERE a.night_date = g.night_date) "
            "FROM game_nights g WHERE g.games > 0 AND g.night_date BETWEEN %s AND %s "
            "ORDER BY g.night_date", (first, last)).fetchall()
    return [{"date": r[0].isoformat(), "games": r[1], "wins": r[2], "losses": r[3],
             "ties": r[4], "players": r[5]} for r in rows]


def night_range():
    """(first, last) night dates with group games, or (None, None)."""
    with connection() as conn:
        return tuple(conn.execute("SELECT min(night_date), max(night_date) FROM game_nights "
                                  "WHERE games > 0").fetchone())


def members_activity(recent_since):
    """{gamertag key (lowercase, no spaces): (nights since recent_since, last night date or None)}
    of the active members, for the members page."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT p.gamertag, count(a.night_date) FILTER (WHERE a.night_date >= %s), "
            "max(a.night_date) FROM players p LEFT JOIN night_attendance a ON a.xuid = p.xuid "
            "WHERE p.active GROUP BY p.xuid, p.gamertag", (recent_since,)).fetchall()
    return {"".join(gt.lower().split()): (n, last) for gt, n, last in rows}


def home_overview(recent_since):
    """For the home page: {"members": [{gamertag, gamerpic, recent_nights}], "nights", "games",
    "wins", "losses", "ties", "first_night"}. Active members, most nights since `recent_since`
    first."""
    with connection() as conn:
        members = conn.execute(
            "SELECT p.gamertag, p.gamerpic, count(a.night_date) FILTER (WHERE a.night_date >= %s) "
            "FROM players p LEFT JOIN night_attendance a ON a.xuid = p.xuid WHERE p.active "
            "GROUP BY p.xuid, p.gamertag, p.gamerpic ORDER BY 3 DESC, lower(p.gamertag)",
            (recent_since,)).fetchall()
        n, games, wins, losses, ties, first = conn.execute(
            "SELECT count(*), coalesce(sum(games), 0), coalesce(sum(wins), 0), "
            "coalesce(sum(losses), 0), coalesce(sum(ties), 0), min(night_date) "
            "FROM game_nights WHERE games > 0").fetchone()
    return {"members": [{"gamertag": gt, "gamerpic": pic or "", "recent_nights": r}
                        for gt, pic, r in members],
            "nights": n, "games": int(games), "wins": int(wins), "losses": int(losses),
            "ties": int(ties), "first_night": first}


def nights_played(xuid, since_date):
    with connection() as conn:
        return conn.execute("SELECT count(*) FROM night_attendance WHERE xuid = %s "
                            "AND night_date >= %s", (int(xuid), since_date)).fetchone()[0]


# ==============================
# Player page (Phase 3)
# ==============================
TZ_NAME = "America/Mexico_City"


def find_player(gamertag):
    """(xuid str, gamertag, active) matching ignoring case and spaces, or None.
    An active member wins over an ex-member with the same name."""
    key = "".join((gamertag or "").lower().split())
    if not key:
        return None
    with connection() as conn:
        row = conn.execute(
            "SELECT xuid, gamertag, active FROM players "
            "WHERE lower(replace(gamertag, ' ', '')) = %s ORDER BY active DESC LIMIT 1",
            (key,)).fetchone()
    return None if row is None else (str(row[0]), row[1], row[2])


_SUMS = """count(*) AS games,
           count(*) FILTER (WHERE mp.outcome = 'win') AS wins,
           coalesce(sum(mp.kills), 0), coalesce(sum(mp.deaths), 0), coalesce(sum(mp.assists), 0),
           coalesce(sum(mp.damage_dealt), 0), coalesce(sum(mp.damage_taken), 0),
           coalesce(sum(mp.shots_hit), 0), coalesce(sum(mp.shots_fired), 0),
           coalesce(sum(mp.personal_score), 0)"""
_SUM_KEYS = ("games", "wins", "kills", "deaths", "assists", "damage_dealt", "damage_taken",
             "shots_hit", "shots_fired", "score")


def _sums(row, offset=0):
    return dict(zip(_SUM_KEYS, (int(v or 0) for v in row[offset:offset + len(_SUM_KEYS)])))


def player_data(xuid, since, trend_since):
    """Everything the player page needs, as raw sums (player_page.py does the math).
    since: start of the long window (maps, modes, duos); trend_since: start of the trend."""
    x = int(xuid)
    out = {}
    with connection() as conn:
        out["daily"] = [
            {"day": r[0].isoformat(), **_sums(r, 1)} for r in conn.execute(
                f"SELECT (mp.start_time AT TIME ZONE '{TZ_NAME}')::date AS day, {_SUMS} "
                "FROM match_players mp WHERE mp.xuid = %s AND mp.start_time >= %s "
                "GROUP BY day ORDER BY day", (x, trend_since)).fetchall()]
        out["trend_totals"] = _sums(conn.execute(
            f"SELECT {_SUMS} FROM match_players mp WHERE mp.xuid = %s AND mp.start_time >= %s",
            (x, trend_since)).fetchone())
        out["totals"] = _sums(conn.execute(
            f"SELECT {_SUMS} FROM match_players mp WHERE mp.xuid = %s AND mp.start_time >= %s",
            (x, since)).fetchone())
        # Group average over the trend window (active members), for context
        out["group_totals"] = _sums(conn.execute(
            f"SELECT {_SUMS} FROM match_players mp JOIN players p ON p.xuid = mp.xuid "
            "WHERE p.active AND mp.start_time >= %s", (trend_since,)).fetchone())
        out["maps"] = [
            {"map": r[0], **_sums(r, 1)} for r in conn.execute(
                f"SELECT coalesce(m.map_name, '?'), {_SUMS} FROM match_players mp "
                "JOIN matches m ON m.match_id = mp.match_id "
                "WHERE mp.xuid = %s AND mp.start_time >= %s GROUP BY 1", (x, since)).fetchall()]
        out["modes"] = [
            {"mode": r[0], **_sums(r, 1)} for r in conn.execute(
                f"SELECT coalesce(m.mode, '?'), {_SUMS} FROM match_players mp "
                "JOIN matches m ON m.match_id = mp.match_id "
                "WHERE mp.xuid = %s AND mp.start_time >= %s GROUP BY 1", (x, since)).fetchall()]
        # Duos: other members on the same team in the same match
        out["duos"] = [
            {"gamertag": r[0], "active": r[1], "games": r[2], "wins": r[3], "kills": r[4],
             "deaths": r[5], "assists": r[6]} for r in conn.execute(
                "SELECT p.gamertag, p.active, count(*), "
                "count(*) FILTER (WHERE mp.outcome = 'win'), coalesce(sum(mp.kills), 0), "
                "coalesce(sum(mp.deaths), 0), coalesce(sum(mp.assists), 0) "
                "FROM match_players mp "
                "JOIN match_players o ON o.match_id = mp.match_id AND o.team_id = mp.team_id "
                "     AND o.xuid <> mp.xuid "
                "JOIN players p ON p.xuid = o.xuid "
                "WHERE mp.xuid = %s AND mp.start_time >= %s "
                "GROUP BY p.gamertag, p.active", (x, since)).fetchall()]
        out["recent"] = [
            {"start_time": r[0].isoformat(), "map": r[1], "mode": r[2], "outcome": r[3],
             "kills": r[4], "deaths": r[5], "assists": r[6], "damage_dealt": r[7],
             "team_score": r[8], "other_score": r[9], "match_id": str(r[10])}
            for r in conn.execute(
                "SELECT mp.start_time, m.map_name, m.mode, mp.outcome, mp.kills, mp.deaths, "
                "mp.assists, mp.damage_dealt, "
                "(SELECT t.score FROM match_teams t WHERE t.match_id = mp.match_id "
                " AND t.team_id = mp.team_id), "
                "(SELECT max(t.score) FROM match_teams t WHERE t.match_id = mp.match_id "
                " AND t.team_id IS DISTINCT FROM mp.team_id), mp.match_id "
                "FROM match_players mp JOIN matches m ON m.match_id = mp.match_id "
                "WHERE mp.xuid = %s ORDER BY mp.start_time DESC LIMIT 10", (x,)).fetchall()]
        last = conn.execute("SELECT max(start_time) FROM match_players WHERE xuid = %s",
                            (x,)).fetchone()[0]
        out["last_played"] = last.isoformat() if last else None
    return out


# ==============================
# Search, calendar filters, streaks and monthly recap (migration 006)
# ==============================
# Names are compared lowercase and without spaces ("Live Fire" = "livefire"), the same key the
# trigram index on rivals is built on.
def _key_sql(col):
    return f"lower(replace({col}, ' ', ''))"


def _like(key):
    """'%key%' with LIKE's wildcards escaped."""
    return "%" + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search(text, threshold=0.3, limit=8, rival_min=5):
    """Fuzzy matches for the search box. text: the query, lowercase with single spaces.
    {"players": [...], "rivals": [...], "nemeses": [...], "maps": [...], "modes": [...]}.
    Similarity = the best of
      - similarity() of the names without spaces ("alphawolf" vs "Alpha Wolf"), and
      - word_similarity() of the query inside the name with its spaces (a half-typed or
        misspelled word of a longer name: "towr" in "Tower Camper").
    Exact and prefix matches (without spaces) always come first."""
    key = "".join(text.split())
    like = _like(key)
    p = {"q": text, "k": key, "like": like, "prefix": like[1:], "t": threshold, "n": limit,
         "hits": limit * 8, "min": rival_min}
    out = {}
    with connection() as conn, conn.transaction():
        # SET LOCAL lasts until the end of this transaction (safe with Neon's pooler)
        conn.execute(f"SET LOCAL pg_trgm.similarity_threshold = {float(threshold)}")
        conn.execute(f"SET LOCAL pg_trgm.word_similarity_threshold = {float(threshold)}")
        sim, order = _sim("k", "w"), _order("k", "w")
        out["players"] = [
            {"gamertag": r[0], "active": r[1], "nights": r[2], "sim": float(r[3])}
            for r in conn.execute(
                f"SELECT gamertag, active, (SELECT count(*) FROM night_attendance a "
                f"WHERE a.xuid = p.xuid), {sim} FROM (SELECT xuid, gamertag, active, "
                f"{_key_sql('gamertag')} AS k, lower(gamertag) AS w FROM players) p "
                f"WHERE k LIKE %(like)s OR {sim} >= %(t)s "
                f"ORDER BY {order}, active DESC, lower(gamertag) LIMIT %(n)s", p).fetchall()]
        # rivals: the trigram indexes find the candidates (LIKE, %% and <%% use them), then only
        # those with rival_min+ encounters in group games (or declared) are kept. The planner
        # thinks a trigram comparison costs as little as "=", so on a big table it would still
        # pick a full scan (measured: ~370 ms at 50k named rivals vs ~5 ms with the indexes);
        # seq scans are turned off for this one query only.
        conn.execute("SET LOCAL enable_seqscan = off")
        k, w = _key_sql("gamertag"), "lower(gamertag)"
        out["rivals"] = [
            {"xuid": str(r[0]), "gamertag": r[1], "sim": float(r[2]), "encounters": r[3],
             "declared": r[4]}
            for r in conn.execute(
                f"WITH cand AS (SELECT xuid, gamertag, {k} AS k, {w} AS w FROM rivals "
                f"  WHERE gamertag IS NOT NULL AND ({k} LIKE %(like)s OR {k} %% %(k)s "
                f"  OR %(q)s <%% {w})), "
                f"hits AS (SELECT * FROM cand ORDER BY {order} LIMIT %(hits)s), "
                f"counted AS (SELECT h.*, {sim} AS sim, "
                "  (SELECT count(*) FROM match_rivals r JOIN night_games ng "
                "   ON ng.match_id = r.match_id AND r.team_id IS DISTINCT FROM ng.team_id "
                "   WHERE r.xuid = h.xuid) AS enc, "
                "  EXISTS (SELECT 1 FROM nemeses n WHERE n.xuid = h.xuid) AS declared FROM hits h) "
                "SELECT xuid, gamertag, sim, enc, declared FROM counted "
                "WHERE enc >= %(min)s OR declared "
                f"ORDER BY {order}, enc DESC LIMIT %(n)s", p).fetchall()]
        conn.execute("SET LOCAL enable_seqscan = on")
        # declared nemeses, also by nickname (a handful of rows: no index)
        best = f"greatest({_sim('kg', 'wg')}, {_sim('ka', 'wa')})"
        out["nemeses"] = [
            {"gamertag": r[0], "xuid": str(r[1]) if r[1] is not None else None, "alias": r[2],
             "sim": float(r[3])}
            for r in conn.execute(
                f"SELECT gamertag, xuid, alias, {best} FROM (SELECT gamertag, xuid, alias, "
                f"{_key_sql('gamertag')} AS kg, lower(gamertag) AS wg, "
                f"coalesce({_key_sql('alias')}, '') AS ka, coalesce(lower(alias), '') AS wa "
                f"FROM nemeses) n WHERE kg LIKE %(like)s OR ka LIKE %(like)s OR {best} >= %(t)s "
                f"ORDER BY (kg = %(k)s OR ka = %(k)s) DESC, 4 DESC, lower(gamertag) "
                f"LIMIT %(n)s", p).fetchall()]
        for col, name in (("map", "maps"), ("mode", "modes")):
            out[name] = [
                {"name": r[0], "games": r[1], "sim": float(r[2])}
                for r in conn.execute(
                    f"SELECT name, games, {sim} FROM (SELECT {col} AS name, count(*) AS games, "
                    f"{_key_sql(col)} AS k, lower({col}) AS w FROM night_games "
                    f"WHERE {col} IS NOT NULL GROUP BY {col}) x "
                    f"WHERE k LIKE %(like)s OR {sim} >= %(t)s "
                    f"ORDER BY {order}, games DESC LIMIT %(n)s", p).fetchall()]
    return out


def _sim(k, w):
    """SQL: best of similarity (names without spaces) and word similarity (with spaces)."""
    return f"greatest(similarity({k}, %(k)s), word_similarity(%(q)s, {w}))"


def _order(k, w):
    return f"({k} = %(k)s) DESC, ({k} LIKE %(prefix)s) DESC, {_sim(k, w)} DESC"


def nights_on(dates):
    """{date: games} of the given dates that had group games."""
    if not dates:
        return {}
    with connection() as conn:
        rows = conn.execute("SELECT night_date, games FROM game_nights WHERE games > 0 "
                            "AND night_date = ANY(%s)", (list(dates),)).fetchall()
    return {r[0]: r[1] for r in rows}


def find_rival_xuid(name):
    """xuid str of a rival by gamertag, declared gamertag or nickname (ignoring case and
    spaces), or by its xuid. None if unknown."""
    text = (name or "").strip()
    if text.isdigit() and len(text) >= 10:
        return text
    key = "".join(text.lower().split())
    if not key:
        return None
    with connection() as conn:
        row = conn.execute(
            f"SELECT xuid FROM nemeses WHERE xuid IS NOT NULL AND ({_key_sql('gamertag')} = %s "
            f"OR {_key_sql('alias')} = %s) ORDER BY position LIMIT 1", (key, key)).fetchone()
    return str(row[0]) if row else find_rival(text)


def rival_name(xuid):
    """Display name of a rival: declared gamertag, then the looked-up one. None if unknown."""
    with connection() as conn:
        row = conn.execute(
            "SELECT coalesce((SELECT n.gamertag FROM nemeses n WHERE n.xuid = %s LIMIT 1), "
            "(SELECT r.gamertag FROM rivals r WHERE r.xuid = %s))", (int(xuid), int(xuid))).fetchone()
    return row[0] if row else None


def _filter_where(f):
    """WHERE conditions on night_games ng for the calendar filters, and their params.
    f: {"players": [xuid], "rival": xuid, "map": name, "mode": name} (missing = no filter)."""
    where, params = [], []
    for col in ("map", "mode"):
        if f.get(col):
            where.append(f"{_key_sql('ng.' + col)} = %s")
            params.append("".join(f[col].lower().split()))
    for x in f.get("players") or []:          # every given member in the group's team
        where.append("EXISTS (SELECT 1 FROM match_players mp WHERE mp.match_id = ng.match_id "
                     "AND mp.team_id IS NOT DISTINCT FROM ng.team_id AND mp.xuid = %s)")
        params.append(int(x))
    if f.get("rival"):                       # an encounter: the rival on another team
        where.append("EXISTS (SELECT 1 FROM match_rivals r WHERE r.match_id = ng.match_id "
                     "AND r.xuid = %s AND r.team_id IS DISTINCT FROM ng.team_id)")
        params.append(int(f["rival"]))
    return where, params


def calendar_filtered(first, last, f):
    """[{date, games, wins, losses, ties}] counting only the group games that pass the filters,
    for the nights in [first, last] with at least one."""
    where, params = _filter_where(f)
    sql = ("SELECT ng.night_date, count(*), count(*) FILTER (WHERE ng.outcome = 'win'), "
           "count(*) FILTER (WHERE ng.outcome = 'loss'), count(*) FILTER (WHERE ng.outcome = 'tie') "
           "FROM night_games ng WHERE ng.night_date BETWEEN %s AND %s "
           + "".join(f" AND {w}" for w in where) + " GROUP BY ng.night_date ORDER BY 1")
    with connection() as conn:
        rows = conn.execute(sql, [first, last] + params).fetchall()
    return [{"date": r[0].isoformat(), "games": r[1], "wins": r[2], "losses": r[3], "ties": r[4]}
            for r in rows]


def filter_options(rival_min=5, rival_limit=300):
    """Choices for the calendar filter form: members who came at least once, maps and modes of
    group games (most played first), and the rivals worth filtering by (declared or rival_min+
    encounters, with a known gamertag)."""
    with connection() as conn:
        players = [r[0] for r in conn.execute(
            "SELECT p.gamertag FROM players p WHERE EXISTS (SELECT 1 FROM night_attendance a "
            "WHERE a.xuid = p.xuid) ORDER BY p.active DESC, lower(p.gamertag)").fetchall()]
        maps = [r[0] for r in conn.execute(
            "SELECT map FROM night_games WHERE map IS NOT NULL GROUP BY map "
            "ORDER BY count(*) DESC, map").fetchall()]
        modes = [r[0] for r in conn.execute(
            "SELECT mode FROM night_games WHERE mode IS NOT NULL GROUP BY mode "
            "ORDER BY count(*) DESC, mode").fetchall()]
        rivals = [r[0] for r in conn.execute(
            "SELECT coalesce(n.gamertag, rv.gamertag) AS gt FROM ("
            "  SELECT r.xuid, count(*) AS enc FROM match_rivals r JOIN night_games ng "
            "  ON ng.match_id = r.match_id AND r.team_id IS DISTINCT FROM ng.team_id "
            "  GROUP BY r.xuid) e "
            "LEFT JOIN rivals rv ON rv.xuid = e.xuid LEFT JOIN nemeses n ON n.xuid = e.xuid "
            "WHERE (e.enc >= %s OR n.xuid IS NOT NULL) "
            "AND coalesce(n.gamertag, rv.gamertag) IS NOT NULL "
            "ORDER BY (n.xuid IS NOT NULL) DESC, e.enc DESC LIMIT %s",
            (rival_min, rival_limit)).fetchall()]
    return {"players": players, "maps": maps, "modes": modes, "rivals": rivals}


def group_night_dates(until=None):
    """Every night with group games, oldest first (optionally up to `until`, inclusive)."""
    with connection() as conn:
        rows = conn.execute("SELECT night_date FROM game_nights WHERE games > 0 "
                            "AND (%s::date IS NULL OR night_date <= %s::date) ORDER BY 1",
                            (until, until)).fetchall()
    return [r[0] for r in rows]


def roots_nights():
    """Trees Roots: every night with group games, oldest first:
    [(night_date, games, wins, losses, ties)]."""
    with connection() as conn:
        return conn.execute("SELECT night_date, games, wins, losses, ties FROM game_nights "
                            "WHERE games > 0 ORDER BY night_date").fetchall()


def attendance_history(until=None, xuid=None, since=None):
    """[{night_date, xuid, gamertag, active, games}] oldest first, nights in [since, until]
    (either can be None), one member with xuid."""
    x = int(xuid) if xuid else None
    with connection() as conn:
        rows = conn.execute(
            "SELECT a.night_date, a.xuid, p.gamertag, p.active, a.games FROM night_attendance a "
            "JOIN players p ON p.xuid = a.xuid JOIN game_nights g ON g.night_date = a.night_date "
            "WHERE g.games > 0 AND (%s::date IS NULL OR a.night_date <= %s::date) "
            "AND (%s::date IS NULL OR a.night_date >= %s::date) "
            "AND (%s::bigint IS NULL OR a.xuid = %s::bigint) "
            "ORDER BY a.night_date, a.games DESC, lower(p.gamertag)",
            (until, until, since, since, x, x)).fetchall()
    return [{"night_date": r[0], "xuid": str(r[1]), "gamertag": r[2], "active": r[3],
             "games": r[4]} for r in rows]


def mvps_between(first, last):
    """[{night_date, gamertag}] of the Night awards MVPs posted for nights in [first, last]."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT night_date, payload->'mvp'->>'gamertag' FROM night_awards "
            "WHERE night_date BETWEEN %s AND %s AND payload->'mvp'->>'gamertag' IS NOT NULL "
            "ORDER BY night_date", (first, last)).fetchall()
    return [{"night_date": r[0], "gamertag": r[1]} for r in rows]


def top_rivals_between(first, last, limit=5):
    """Rivals met most in the group games of [first, last] (encounters = rival on another
    team), with the group's record against them. Only rivals with a known gamertag.
    [{xuid, gamertag, alias, declared, encounters, wins, losses, ties}]"""
    with connection() as conn:
        rows = conn.execute(
            "SELECT e.xuid, coalesce(n.gamertag, rv.gamertag), n.alias, n.xuid IS NOT NULL, "
            "e.enc, e.w, e.l, e.t FROM ("
            "  SELECT r.xuid, count(*) AS enc, count(*) FILTER (WHERE ng.outcome = 'win') AS w, "
            "  count(*) FILTER (WHERE ng.outcome = 'loss') AS l, "
            "  count(*) FILTER (WHERE ng.outcome = 'tie') AS t "
            "  FROM night_games ng JOIN match_rivals r ON r.match_id = ng.match_id "
            "  AND r.team_id IS DISTINCT FROM ng.team_id "
            "  WHERE ng.night_date BETWEEN %s AND %s "
            "  AND NOT EXISTS (SELECT 1 FROM players p WHERE p.xuid = r.xuid) GROUP BY r.xuid) e "
            "LEFT JOIN rivals rv ON rv.xuid = e.xuid LEFT JOIN nemeses n ON n.xuid = e.xuid "
            "WHERE coalesce(n.gamertag, rv.gamertag) IS NOT NULL "
            "ORDER BY e.enc DESC, e.w DESC, 2 LIMIT %s", (first, last, limit)).fetchall()
    return [{"xuid": str(r[0]), "gamertag": r[1], "alias": r[2], "declared": r[3],
             "encounters": r[4], "wins": r[5], "losses": r[6], "ties": r[7]} for r in rows]


def claim_monthly_recap(month, payload, message):
    """Reserves the month. True only for the first caller: that one posts."""
    with connection() as conn:
        cur = conn.execute("INSERT INTO monthly_recaps (month, payload, message) "
                           "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                           (month, _jsonb(payload), message))
        return cur.rowcount == 1


def release_monthly_recap(month):
    """Undo claim_monthly_recap() when GroupMe failed, so the next run retries."""
    with connection() as conn:
        conn.execute("DELETE FROM monthly_recaps WHERE month = %s", (month,))


def monthly_recap_for(month):
    with connection() as conn:
        row = conn.execute("SELECT payload, message, posted_at FROM monthly_recaps "
                           "WHERE month = %s", (month,)).fetchone()
    return None if row is None else {"payload": row[0], "message": row[1], "posted_at": row[2]}


def sixty_nine_wins():
    """Group wins where the other team finished on exactly 69, newest first, from the saved
    night recaps (game_nights.summary, so the "group game" rule is the same as ggs):
    [{night_date, match_id, start_time, map, mode, score, squad: [gamertags]}]."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT g.night_date, m->>'match_id', m->>'start_time', m->>'map', m->>'mode', "
            "m->>'score' FROM game_nights g, jsonb_array_elements(g.summary->'matches') m "
            "WHERE m->>'outcome' = 'win' AND split_part(m->>'score', '-', 2) = '69' "
            "ORDER BY m->>'start_time' DESC").fetchall()
        ids = [r[1] for r in rows]
        squads = {}
        if ids:
            for mid, team, gt in conn.execute(
                    "SELECT mp.match_id::text, mp.team_id, p.gamertag FROM match_players mp "
                    "JOIN players p ON p.xuid = mp.xuid WHERE mp.match_id::text = ANY(%s) "
                    "ORDER BY lower(p.gamertag)", (ids,)).fetchall():
                squads.setdefault(mid, {}).setdefault(team, []).append(gt)
    out = []
    for night, mid, start, mapa, mode, score in rows:
        teams = squads.get(mid, {})
        squad = max(teams.values(), key=len) if teams else []
        out.append({"night_date": night.isoformat(), "match_id": mid, "start_time": start,
                    "map": mapa, "mode": mode, "score": score, "squad": squad})
    return out


# ==============================
# Halo 5 archive (migration 010; halo5.py). Filled once by hand, read through a snapshot.
# ==============================
def h5_members():
    """Current Trees: [(xuid, gamertag)]."""
    with connection() as conn:
        return [(int(x), g) for x, g in conn.execute(
            "SELECT xuid, gamertag FROM players WHERE active ORDER BY lower(gamertag)").fetchall()]


def h5_save_player(xuid, gamertag, spartan_rank, arena, warzone, spartan_png=None, emblem_png=None):
    """Upserts one Tree's Halo 5 record. An image left as None keeps the stored one."""
    with connection() as conn, conn.transaction():
        conn.execute(
            "INSERT INTO h5_players (xuid, gamertag, spartan_rank, arena, warzone, spartan_png, "
            "emblem_png, synced_at) VALUES (%s, %s, %s, %s, %s, %s, %s, now()) "
            "ON CONFLICT (xuid) DO UPDATE SET gamertag = EXCLUDED.gamertag, "
            "spartan_rank = EXCLUDED.spartan_rank, arena = EXCLUDED.arena, "
            "warzone = EXCLUDED.warzone, "
            "spartan_png = COALESCE(EXCLUDED.spartan_png, h5_players.spartan_png), "
            "emblem_png = COALESCE(EXCLUDED.emblem_png, h5_players.emblem_png), synced_at = now()",
            (int(xuid), gamertag, spartan_rank, _jsonb(arena), _jsonb(warzone), spartan_png,
             emblem_png))


def h5_scan_state(xuids):
    """{xuid: (next_start, done)} for these Trees (missing rows start at 0)."""
    with connection() as conn, conn.transaction():
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO h5_scan (xuid) VALUES (%s) ON CONFLICT DO NOTHING",
                            [(int(x),) for x in xuids])
        rows = conn.execute("SELECT xuid, next_start, done_at IS NOT NULL FROM h5_scan "
                            "WHERE xuid = ANY(%s)", ([int(x) for x in xuids],)).fetchall()
    return {int(x): (n, d) for x, n, d in rows}


def h5_save_page(xuid, rows, next_start, done):
    """One history page, atomically. rows: [(match_id, day, map_id, map_variant_id, mode_id,
    result)]. A match another Tree already stored just gains this Tree."""
    x = int(xuid)
    with connection() as conn, conn.transaction():
        if rows:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO h5_matches (match_id, day, map_id, map_variant_id, mode_id) "
                    "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    [(_uuid(m), d, mp, mv, mo) for m, d, mp, mv, mo, _ in rows])
                cur.executemany(
                    "INSERT INTO h5_match_players (match_id, xuid, result) VALUES (%s, %s, %s) "
                    "ON CONFLICT DO NOTHING", [(_uuid(r[0]), x, r[5]) for r in rows])
        conn.execute(
            "UPDATE h5_scan SET next_start = %s, pages = pages + 1, matches = matches + %s, "
            "done_at = CASE WHEN %s THEN now() ELSE NULL END, updated_at = now() WHERE xuid = %s",
            (next_start, len(rows), done, x))


def h5_archive():
    """Everything the /halo5 snapshot needs, from the active Trees only."""
    group = ("SELECT mp.match_id FROM h5_match_players mp JOIN players p ON p.xuid = mp.xuid "
             "WHERE p.active GROUP BY mp.match_id HAVING count(*) >= 2")
    with connection() as conn:
        trees = conn.execute(
            "SELECT p.xuid, p.gamertag, h.gamertag, h.spartan_rank, h.arena, h.warzone, "
            "h.spartan_png IS NOT NULL, h.emblem_png IS NOT NULL FROM h5_players h "
            "JOIN players p ON p.xuid = h.xuid WHERE p.active").fetchall()
        span = conn.execute("SELECT min(day), max(day), count(*) FROM h5_matches").fetchone()
        gspan = conn.execute(f"SELECT min(m.day), max(m.day), count(*) FROM ({group}) g "
                             "JOIN h5_matches m USING (match_id)").fetchone()
        years = conn.execute(f"SELECT extract(year FROM m.day)::int, count(*) FROM ({group}) g "
                             "JOIN h5_matches m USING (match_id) GROUP BY 1 ORDER BY 1").fetchall()
        since = conn.execute(
            f"SELECT mp.xuid, min(m.day), count(*) FROM ({group}) g "
            "JOIN h5_match_players mp USING (match_id) JOIN h5_matches m USING (match_id) "
            "GROUP BY mp.xuid").fetchall()
        maps = conn.execute(
            f"SELECT m.map_variant_id, m.map_id, count(*) FROM ({group}) g "
            "JOIN h5_matches m USING (match_id) GROUP BY 1, 2").fetchall()
        modes = conn.execute(
            f"SELECT m.mode_id, count(*) FROM ({group}) g JOIN h5_matches m USING (match_id) "
            "GROUP BY 1").fetchall()
        scan = conn.execute(
            "SELECT count(*), count(s.done_at) FROM players p LEFT JOIN h5_scan s "
            "ON s.xuid = p.xuid WHERE p.active").fetchone()
        try:                                   # migration 014; before it, no "Tree since"
            with conn.transaction():
                tree = conn.execute("SELECT xuid, tree_since, tree_era, tree_since_source FROM players "
                                    "WHERE active AND tree_since IS NOT NULL").fetchall()
        except Exception:
            tree = []
    return {"trees": trees, "span": span, "group_span": gspan, "years": years, "since": since,
            "maps": maps, "modes": modes, "scan": scan, "tree": tree}


def save_tree_since(rows):
    """rows: tree_since.compute() -> {xuid: {...}}. Members not in rows are left as they are."""
    with connection() as conn, conn.transaction():
        for x, r in rows.items():
            conn.execute(
                "UPDATE players SET tree_since = %s, tree_era = %s, tree_since_source = %s, "
                "tree_since_calc = %s, first_h5_with_tree = %s, first_inf_with_tree = %s, "
                "tree_since_at = now() WHERE xuid = %s",
                (r["tree_since"], r["tree_era"], r["source"], r["calc"], r["first_h5"],
                 r["first_inf"], int(x)))


def tree_since_of(xuid):
    """{tree_since, tree_era, source, first_h5, first_inf} (dates as ISO strings or None)."""
    with connection() as conn:
        row = conn.execute(
            "SELECT tree_since, tree_era, tree_since_source, first_h5_with_tree, "
            "first_inf_with_tree FROM players WHERE xuid = %s", (int(xuid),)).fetchone()
    if not row:
        return None
    iso = lambda d: d.isoformat() if d else None
    return {"tree_since": iso(row[0]), "tree_era": row[1], "source": row[2],
            "first_h5": iso(row[3]), "first_inf": iso(row[4])}


def roots_trees():
    """Active members for Trees Roots: [{xuid, gamertag, tree_since, tree_era, source, first_h5}]
    (xuid as str). Before migration 014 the tree_* fields are None."""
    with connection() as conn:
        try:
            with conn.transaction():
                rows = conn.execute(
                    "SELECT xuid, gamertag, tree_since, tree_era, tree_since_source, "
                    "first_h5_with_tree FROM players WHERE active").fetchall()
        except Exception:
            rows = [(x, gt, None, None, None, None) for x, gt in conn.execute(
                "SELECT xuid, gamertag FROM players WHERE active").fetchall()]
    return [{"xuid": str(r[0]), "gamertag": r[1], "tree_since": r[2], "tree_era": r[3],
             "source": r[4], "first_h5": r[5]} for r in rows]


def roots_h5_games(day=None):
    """Halo 5 group games: 2+ active Trees of the Halo 5 era in the same match, oldest first
    (one day with `day`). [{match_id, day, variant, base, mode, players: [(xuid str, result)]}]"""
    with connection() as conn:
        rows = conn.execute(
            "SELECT m.match_id, m.day, m.map_variant_id, m.map_id, m.mode_id, "
            "array_agg(mp.xuid ORDER BY mp.xuid), array_agg(mp.result ORDER BY mp.xuid) "
            "FROM h5_match_players mp "
            "JOIN players p ON p.xuid = mp.xuid AND p.active AND p.tree_era = 'Halo 5' "
            "JOIN h5_matches m ON m.match_id = mp.match_id "
            "WHERE (%s::date IS NULL OR m.day = %s::date) "
            "GROUP BY m.match_id HAVING count(*) >= 2 ORDER BY m.day, m.match_id",
            (day, day)).fetchall()
    return [{"match_id": str(r[0]), "day": r[1], "variant": r[2], "base": r[3], "mode": r[4],
             "players": list(zip((str(x) for x in r[5]), r[6]))} for r in rows]


def h5_image(xuid, kind):
    """The stored PNG bytes ('spartan' or 'emblem') or None."""
    col = {"spartan": "spartan_png", "emblem": "emblem_png"}[kind]
    with connection() as conn:
        row = conn.execute(f"SELECT {col} FROM h5_players WHERE xuid = %s",
                           (int(xuid),)).fetchone()
    return bytes(row[0]) if row and row[0] is not None else None


# ==============================
# Shenanigans (/shenanigans; migration 011; shenanigans.py)
# ==============================
SLAYER_FAMILY = ("SLAYER", "FIESTA", "SWAT")

_SHENANIGANS_SQL = """
WITH squads AS (
    SELECT match_id, team_id, count(*) AS n FROM match_players
    GROUP BY match_id, team_id HAVING count(*) >= %(min)s
), grp AS (
    SELECT DISTINCT ON (match_id) match_id, team_id, n FROM squads
    ORDER BY match_id, n DESC, team_id
), games AS (
    SELECT m.match_id, m.start_time, m.duration_s, m.map_name, m.mode, m.mode_category,
           m.variant_name, m.lifecycle, g.team_id, t.outcome, t.score AS our_score,
           (SELECT max(o.score) FROM match_teams o
             WHERE o.match_id = m.match_id AND o.team_id <> g.team_id) AS their_score
    FROM matches m
    JOIN grp g ON g.match_id = m.match_id
    LEFT JOIN match_teams t ON t.match_id = m.match_id AND t.team_id = g.team_id
    WHERE m.start_time >= %(since)s AND m.start_time < %(until)s
), opp AS (
    SELECT g.match_id, count(r.xuid) AS rivals,
           count(r.xuid) FILTER (WHERE r.present_at_completion IS DISTINCT FROM false) AS stayed,
           max(r.time_played_s) AS last_left_s
    FROM games g JOIN match_rivals r ON r.match_id = g.match_id AND r.team_id <> g.team_id
    WHERE g.outcome = 'win' AND g.lifecycle = 'matchmade'
    GROUP BY g.match_id
)
SELECT g.match_id, g.start_time, g.duration_s, g.map_name, g.mode, g.mode_category,
       g.variant_name, g.team_id, g.outcome, g.our_score, g.their_score, o.last_left_s,
       (o.rivals > 0 AND o.stayed = 0) AS perfect,
       (g.lifecycle = 'matchmade' AND (
           (g.mode_category = 'CTF' AND g.duration_s >= %(ctf)s) OR
           (g.mode_category = 'STOCKPILE' AND g.duration_s >= %(stockpile)s))) AS hold,
       (g.their_score = 69 AND g.mode_category = ANY(%(slayer)s)) AS sixty_nine
FROM games g LEFT JOIN opp o ON o.match_id = g.match_id
WHERE (o.rivals > 0 AND o.stayed = 0)
   OR (g.lifecycle = 'matchmade' AND (
           (g.mode_category = 'CTF' AND g.duration_s >= %(ctf)s) OR
           (g.mode_category = 'STOCKPILE' AND g.duration_s >= %(stockpile)s)))
   OR (g.their_score = 69 AND g.mode_category = ANY(%(slayer)s))
ORDER BY g.start_time DESC
"""


def shenanigan_games(min_players, ctf_s, stockpile_s, since=None, until=None):
    """Group games that are a perfect game, a Hold the Flag or a 69 (see shenanigans.py), newest
    first. Each: {match_id, start_time, duration_s, map, mode, mode_category, variant_name,
    outcome, our_score, their_score, last_left_s, perfect, hold, sixty_nine,
    squad: [{xuid, gamertag, gamerpic, hold_s}]} (hold_s: seconds carrying the flag / seeds)."""
    params = {"min": min_players, "ctf": ctf_s, "stockpile": stockpile_s,
              "slayer": list(SLAYER_FAMILY),
              "since": since or dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc),
              "until": until or dt.datetime(2100, 1, 1, tzinfo=dt.timezone.utc)}
    keys = ("match_id", "start_time", "duration_s", "map", "mode", "mode_category",
            "variant_name", "team_id", "outcome", "our_score", "their_score", "last_left_s",
            "perfect", "hold", "sixty_nine")
    with connection() as conn:
        games = [dict(zip(keys, r)) for r in conn.execute(_SHENANIGANS_SQL, params).fetchall()]
        ids = [g["match_id"] for g in games]
        squads = {}
        if ids:
            for mid, team, xuid, gt, pic, stats in conn.execute(
                    "SELECT mp.match_id, mp.team_id, mp.xuid, p.gamertag, p.gamerpic, "
                    "mp.mode_stats FROM match_players mp JOIN players p ON p.xuid = mp.xuid "
                    "WHERE mp.match_id = ANY(%s) ORDER BY lower(p.gamertag)", (ids,)).fetchall():
                stats = stats or {}
                held = (stats.get("capture_the_flag") or {}).get("time_as_flag_carrier") \
                    or (stats.get("stockpile") or {}).get("time_as_power_seed_carrier")
                squads.setdefault((mid, team), []).append(
                    {"xuid": str(xuid), "gamertag": gt, "gamerpic": pic,
                     "hold_s": float(held) if held is not None else None})
    for g in games:
        g["squad"] = squads.get((g["match_id"], g.pop("team_id")), [])
        g["match_id"] = str(g["match_id"])
    return games


def shenanigans_backfill_targets(min_players, ctf_s, stockpile_s, limit):
    """Match ids (str) to fetch again from Halo for /shenanigans, newest first:
    matchmade group wins whose other team has no rival stored with present_at_completion yet
    (or no rivals stored at all), Hold the Flag games without variant_name, and Minigame wins
    without variant_name (which Assault mode they were decides the Assault records)."""
    sql = """
    WITH squads AS (
        SELECT match_id, team_id, count(*) AS n FROM match_players
        GROUP BY match_id, team_id HAVING count(*) >= %(min)s
    ), grp AS (
        SELECT DISTINCT ON (match_id) match_id, team_id FROM squads
        ORDER BY match_id, n DESC, team_id
    )
    SELECT m.match_id FROM matches m JOIN grp g ON g.match_id = m.match_id
    JOIN match_teams t ON t.match_id = m.match_id AND t.team_id = g.team_id
    WHERE m.lifecycle = 'matchmade' AND (
        (t.outcome = 'win' AND (NOT m.rivals_saved OR EXISTS (
            SELECT 1 FROM match_rivals r WHERE r.match_id = m.match_id
               AND r.team_id <> g.team_id AND r.present_at_completion IS NULL)))
        OR (m.variant_name IS NULL AND (
            (m.mode_category = 'CTF' AND m.duration_s >= %(ctf)s) OR
            (m.mode_category = 'STOCKPILE' AND m.duration_s >= %(stockpile)s) OR
            (m.mode_category = 'MINIGAME' AND t.outcome = 'win'))))
    ORDER BY m.start_time DESC LIMIT %(limit)s
    """
    with connection() as conn:
        rows = conn.execute(sql, {"min": min_players, "ctf": ctf_s, "stockpile": stockpile_s,
                                  "limit": limit}).fetchall()
    return [str(r[0]) for r in rows]


def update_shenanigans_fields(match, rivals):
    """Fills what migration 011 added on an already stored match: variant_name (if missing) and
    present_at_completion / left_in_progress of its stored rivals (missing rival rows are
    inserted, as save_match does)."""
    mid = _uuid(match["match_id"])
    with connection() as conn, conn.transaction(), conn.cursor() as cur:
        if match.get("variant_name"):
            cur.execute("UPDATE matches SET variant_name = %s WHERE match_id = %s "
                        "AND variant_name IS NULL", (match["variant_name"], mid))
            mode = match.get("mode")
            if match.get("mode_category") == "MINIGAME" and mode and mode != "Minigame":
                cur.execute("UPDATE matches SET mode = %s WHERE match_id = %s AND mode = 'Minigame'",
                            (mode, mid))
                cur.execute("UPDATE night_games SET mode = %s WHERE match_id = %s "
                            "AND mode = 'Minigame'", (mode, mid))
        if rivals:
            cur.executemany("INSERT INTO rivals (xuid) VALUES (%s) ON CONFLICT DO NOTHING",
                            [(int(r["xuid"]),) for r in rivals])
            cur.executemany(_insert_sql("match_rivals", RIVAL_COLS),
                            [_values(RIVAL_COLS, r) for r in rivals])
            cur.executemany("UPDATE match_rivals SET present_at_completion = %s, "
                            "left_in_progress = %s WHERE match_id = %s AND xuid = %s",
                            [(r.get("present_at_completion"), r.get("left_in_progress"), mid,
                              int(r["xuid"])) for r in rivals])
        cur.execute("UPDATE matches SET rivals_saved = true WHERE match_id = %s", (mid,))


# ==============================
# Gallery (/media; migration 013; clips.py, media.py). YouTube feed videos are rows of kind
# 'youtube' / source 'feed'; only status 'approved' is public.
# ==============================
CLIP_COLS = ("video_id", "title", "description", "published_at", "thumbnail_url")
_FEED = "kind = 'youtube' AND source = 'feed'"


def save_clips(rows):
    """Upserts the videos of the feed (dicts with CLIP_COLS). A video that is back in the feed is
    shown again (hidden -> approved). Returns the video ids that were not stored before."""
    if not rows:
        return []
    with connection() as conn, conn.transaction():
        known = {r[0] for r in conn.execute("SELECT video_id FROM media WHERE video_id = ANY(%s)",
                                            ([r["video_id"] for r in rows],)).fetchall()}
        for r in rows:
            conn.execute(
                "INSERT INTO media (kind, source, video_id, title, description, published_at, "
                "thumbnail_url) VALUES ('youtube', 'feed', %s, %s, %s, %s, %s) "
                "ON CONFLICT (video_id) DO UPDATE SET title = EXCLUDED.title, "
                "description = EXCLUDED.description, published_at = EXCLUDED.published_at, "
                "thumbnail_url = EXCLUDED.thumbnail_url, "
                "status = CASE WHEN media.status = 'hidden' THEN 'approved' ELSE media.status END, "
                "updated_at = now() "
                "WHERE (media.title, media.description, media.published_at, media.thumbnail_url, "
                "media.status = 'hidden') IS DISTINCT FROM (EXCLUDED.title, EXCLUDED.description, "
                "EXCLUDED.published_at, EXCLUDED.thumbnail_url, false)",
                tuple(r.get(c) for c in CLIP_COLS))
    return [r["video_id"] for r in rows if r["video_id"] not in known]


def hide_clips_missing(present_ids, newer_than):
    """Hides stored feed videos that are not in the feed although they are at least as new as its
    oldest entry (made private or deleted on YouTube). newer_than None = the feed is complete
    (fewer than 15 videos): every stored feed video missing from it is hidden. Returns how many."""
    sql = (f"UPDATE media SET status = 'hidden', updated_at = now() WHERE {_FEED} "
           "AND status = 'approved' AND NOT (video_id = ANY(%s))")
    params = [list(present_ids)]
    if newer_than is not None:
        sql += " AND published_at >= %s"
        params.append(newer_than)
    with connection() as conn, conn.transaction():
        return conn.execute(sql, params).rowcount


def clip_texts():
    """Feed videos for the relink: [(video_id, title, description, published_at, night_date,
    [xuid... from the text], night_locked, game, game_locked, [tag slugs from the text])]."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT m.video_id, m.title, m.description, m.published_at, m.night_date, "
            "COALESCE((SELECT array_agg(xuid) FROM media_players mp "
            "          WHERE mp.media_id = m.id AND mp.origin IN ('text', 'night')), '{}'), "
            "m.night_locked, m.game, m.game_locked, "
            "COALESCE((SELECT array_agg(t.slug ORDER BY t.slug) FROM media_tags mt "
            "          JOIN tags t ON t.id = mt.tag_id "
            "          WHERE mt.media_id = m.id AND mt.added_by IS NULL), '{}') "
            f"FROM media m WHERE {_FEED} ORDER BY m.published_at").fetchall()
    return [(r[0], r[1], r[2], r[3], r[4], sorted(int(x) for x in r[5]), r[6], r[7], r[8],
             list(r[9])) for r in rows]


def player_names():
    """[(xuid, gamertag)] of every stored player, active ones first (for the clip tags)."""
    with connection() as conn:
        return conn.execute("SELECT xuid, gamertag FROM players "
                            "ORDER BY active DESC, length(gamertag) DESC").fetchall()


def games():
    """[{slug, name, name_es, short, aliases}] in display order."""
    with connection() as conn:
        rows = conn.execute("SELECT slug, name, name_es, short, aliases FROM games "
                            "ORDER BY position").fetchall()
    return [{"slug": r[0], "name": r[1], "name_es": r[2], "short": r[3], "aliases": list(r[4])}
            for r in rows]


def _tag_ids(conn, tags):
    """{slug: id} for [(slug, name)], creating the missing tags."""
    out = {}
    for slug, name in tags:
        row = conn.execute("INSERT INTO tags (slug, name) VALUES (%s, %s) "
                           "ON CONFLICT (slug) DO UPDATE SET slug = EXCLUDED.slug RETURNING id",
                           (slug, name)).fetchone()
        out[slug] = row[0]
    return out


def save_media_links(links):
    """links: {video_id: {"night": date|None, "players": [xuid], "game": slug|None (optional),
    "tags": [(slug, name)] (optional)}} for feed videos; only what changed is passed. Never touches
    a locked night/game, people's @mentions/portal picks, or tags a person added."""
    if not links:
        return
    with connection() as conn, conn.transaction():
        for vid, ch in links.items():
            row = conn.execute("SELECT id FROM media WHERE video_id = %s", (vid,)).fetchone()
            if not row:
                continue
            mid = row[0]
            conn.execute("UPDATE media SET night_date = %s, updated_at = now() "
                         "WHERE id = %s AND NOT night_locked AND night_date IS DISTINCT FROM %s",
                         (ch.get("night"), mid, ch.get("night")))
            if "game" in ch:
                conn.execute("UPDATE media SET game = %s, updated_at = now() "
                             "WHERE id = %s AND NOT game_locked AND game IS DISTINCT FROM %s",
                             (ch["game"], mid, ch["game"]))
            conn.execute("DELETE FROM media_players WHERE media_id = %s AND origin IN ('text', 'night')",
                         (mid,))
            for x in ch.get("players", []):
                conn.execute("INSERT INTO media_players (media_id, xuid, origin) VALUES (%s, %s, 'text') "
                             "ON CONFLICT DO NOTHING", (mid, int(x)))
            if "tags" in ch:
                conn.execute("DELETE FROM media_tags WHERE media_id = %s AND added_by IS NULL", (mid,))
                for tid in _tag_ids(conn, ch["tags"]).values():
                    conn.execute("INSERT INTO media_tags (media_id, tag_id) VALUES (%s, %s) "
                                 "ON CONFLICT DO NOTHING", (mid, tid))


def save_clip_links(links):
    """links: {video_id: (night_date | None, [xuid...])} (kept for the older callers)."""
    save_media_links({vid: {"night": n, "players": x} for vid, (n, x) in (links or {}).items()})


_MEDIA_SELECT = """
    SELECT m.id, m.kind, m.source, m.video_id, m.title, m.description, m.published_at,
           m.captured_at, m.thumbnail_url, m.night_date, m.game, m.r2_key, m.thumb_key,
           m.source_url, m.preview_url, m.width, m.height, m.duration_s,
           CASE WHEN m.notes_public THEN m.notes ELSE '' END, m.moment_id, m.pov_xuid, m.is_primary,
           COALESCE((SELECT json_agg(json_build_object('gamertag', p.gamertag, 'gamerpic', p.gamerpic)
                                     ORDER BY lower(p.gamertag))
                     FROM media_players mp JOIN players p ON p.xuid = mp.xuid
                     WHERE mp.media_id = m.id), '[]'::json),
           COALESCE((SELECT json_agg(json_build_object('slug', t.slug, 'name', t.name)
                                     ORDER BY t.slug)
                     FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                     WHERE mt.media_id = m.id), '[]'::json),
           up.gamertag
    FROM media m
    LEFT JOIN players up ON up.xuid = m.uploaded_by
"""
_MEDIA_KEYS = ("id", "kind", "source", "video_id", "title", "description", "published_at",
               "captured_at", "thumbnail_url", "night_date", "game", "r2_key", "thumb_key",
               "source_url", "preview_url", "width", "height", "duration_s", "notes",
               "moment_id", "pov_xuid", "is_primary", "players", "tags", "uploaded_by")


def media_items(xuid=None, night_date=None, limit=None, kind=None):
    """Public gallery items, newest first (by when it happened, else when it was published),
    each with its players [{gamertag, gamerpic}] and tags [{slug, name}]."""
    where, params = ["m.status = 'approved'"], []
    if xuid is not None:
        where.append("m.id IN (SELECT media_id FROM media_players WHERE xuid = %s)")
        params.append(int(xuid))
    if night_date is not None:
        where.append("m.night_date = %s")
        params.append(night_date)
    if kind is not None:
        where.append("m.kind = %s")
        params.append(kind)
    sql = (_MEDIA_SELECT + " WHERE " + " AND ".join(where)
           + " ORDER BY coalesce(m.captured_at, m.published_at, m.added_at) DESC, m.id DESC")
    if limit:
        sql += " LIMIT %s"
        params.append(int(limit))
    with connection() as conn:
        return [dict(zip(_MEDIA_KEYS, r)) for r in conn.execute(sql, params).fetchall()]


def clips(xuid=None, night_date=None, limit=None):
    """Public gallery items (see media_items); the name stays for the older callers."""
    return media_items(xuid=xuid, night_date=night_date, limit=limit)


def clip_days(first, last):
    """{night_date: items} of the public items linked to a night in [first, last]."""
    with connection() as conn:
        rows = conn.execute("SELECT night_date, count(*) FROM media WHERE status = 'approved' "
                            "AND night_date BETWEEN %s AND %s GROUP BY night_date",
                            (first, last)).fetchall()
    return {r[0]: r[1] for r in rows}


def clips_pending():
    """Public items not yet mentioned in a recap: [(id, title, kind)] oldest first."""
    with connection() as conn:
        return conn.execute("SELECT id, title, kind FROM media WHERE status = 'approved' "
                            "AND announced_at IS NULL "
                            "ORDER BY coalesce(captured_at, published_at, added_at)").fetchall()


def mark_clips_announced(added_before):
    """Marks as announced the pending items the bot had seen by `added_before`. Returns the count."""
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE media SET announced_at = now() WHERE announced_at IS NULL "
                            "AND status = 'approved' AND added_at <= %s", (added_before,)).rowcount


# ==============================
# Uploads from GroupMe: upload! / subir! (uploads.py)
# A message's files share one confirm code; they wait as 'awaiting_confirm' until their author
# says confirm! (-> 'approved') or cancel! (-> 'cancelled'), or expire (-> 'expired').
# ==============================
_UPLOAD_COLS = ("id", "kind", "status", "uploaded_by", "lang", "title", "game", "night_date",
                "match_id", "source_url", "preview_url", "confirm_code", "confirm_prompt_id",
                "confirm_expires_at", "groupme_message_id", "groupme_attachment", "published_at",
                "r2_key")


def upload_codes_in_use():
    with connection() as conn:
        return {r[0] for r in conn.execute(
            "SELECT DISTINCT confirm_code FROM media WHERE status = 'awaiting_confirm' "
            "AND confirm_code IS NOT NULL").fetchall()}


def create_upload(items, common, players=(), tags=()):
    """items: [{kind, source_url, preview_url, attachment}] of one GroupMe message; common: the
    shared fields (title, game, night_date, match_id, captured_at, published_at, uploaded_by,
    lang, confirm_code, confirm_expires_at, groupme_message_id). players: [(xuid, origin)];
    tags: [(slug, name)] added by the uploader. Returns the new ids ([] if the message was
    already stored)."""
    ids = []
    with connection() as conn, conn.transaction():
        tag_ids = _tag_ids(conn, tags) if tags else {}
        for it in items:
            row = conn.execute(
                "INSERT INTO media (kind, source, source_url, preview_url, thumbnail_url, "
                "groupme_message_id, groupme_attachment, title, game, game_locked, night_date, "
                "match_id, captured_at, published_at, status, uploaded_by, lang, confirm_code, "
                "confirm_expires_at) VALUES (%s, 'groupme', %s, %s, %s, %s, %s, %s, %s, true, %s, "
                "%s, %s, %s, 'awaiting_confirm', %s, %s, %s, %s) "
                "ON CONFLICT (groupme_message_id, groupme_attachment) DO NOTHING RETURNING id",
                (it["kind"], it["source_url"], it.get("preview_url"), it.get("preview_url"),
                 str(common["groupme_message_id"]), it["attachment"], common["title"],
                 common["game"], common["night_date"], _uuid(common.get("match_id")),
                 common.get("captured_at"), common.get("published_at"), common["uploaded_by"],
                 common["lang"], common["confirm_code"], common["confirm_expires_at"])).fetchone()
            if not row:
                continue
            mid = row[0]
            ids.append(mid)
            for xuid, origin in players:
                conn.execute("INSERT INTO media_players (media_id, xuid, origin) VALUES (%s, %s, %s) "
                             "ON CONFLICT DO NOTHING", (mid, int(xuid), origin))
            for tid in tag_ids.values():
                conn.execute("INSERT INTO media_tags (media_id, tag_id, added_by) VALUES (%s, %s, %s) "
                             "ON CONFLICT DO NOTHING", (mid, tid, common["uploaded_by"]))
    return ids


def _upload_rows(conn, where, params):
    rows = conn.execute(f"SELECT {', '.join('m.' + c for c in _UPLOAD_COLS)} FROM media m "
                        f"WHERE m.source = 'groupme' AND {where} ORDER BY m.groupme_attachment",
                        params).fetchall()
    out = []
    for r in rows:
        d = dict(zip(_UPLOAD_COLS, r))
        d["players"] = [(x, o) for x, o in conn.execute(
            "SELECT xuid, origin FROM media_players WHERE media_id = %s ORDER BY xuid",
            (d["id"],)).fetchall()]
        d["tags"] = [s for (s,) in conn.execute(
            "SELECT t.slug FROM media_tags mt JOIN tags t ON t.id = mt.tag_id "
            "WHERE mt.media_id = %s ORDER BY t.slug", (d["id"],)).fetchall()]
        out.append(d)
    return out


def upload_group(code=None, message_id=None):
    """The files of one upload (a list of dicts, [] if none): by confirm code (the latest
    message that used it) or by the id of the bot's prompt / the original GroupMe message."""
    with connection() as conn:
        if message_id is not None:
            row = conn.execute("SELECT groupme_message_id FROM media WHERE source = 'groupme' AND "
                               "(confirm_prompt_id = %s OR groupme_message_id = %s) "
                               "ORDER BY added_at DESC LIMIT 1",
                               (str(message_id), str(message_id))).fetchone()
        else:
            row = conn.execute("SELECT groupme_message_id FROM media WHERE source = 'groupme' AND "
                               "confirm_code = %s ORDER BY (status = 'awaiting_confirm') DESC, "
                               "added_at DESC LIMIT 1", (code,)).fetchone()
        if not row:
            return []
        return _upload_rows(conn, "m.groupme_message_id = %s", (row[0],))


def pending_upload_codes(xuid):
    """Codes of the uploads still waiting for this member's confirm!, oldest first."""
    with connection() as conn:
        return [r[0] for r in conn.execute(
            "SELECT confirm_code FROM media WHERE status = 'awaiting_confirm' AND uploaded_by = %s "
            "GROUP BY confirm_code ORDER BY min(added_at)", (int(xuid),)).fetchall()]


def set_upload_prompt(code, message_id):
    """Remembers the id of the bot's confirmation message (so a reply to it finds the upload)."""
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE media SET confirm_prompt_id = %s WHERE confirm_code = %s "
                            "AND status = 'awaiting_confirm'", (str(message_id), code)).rowcount


def update_upload(message_id, title=None, game=None, night=None, match_id=False, players=None,
                  tags=None, by=None):
    """Applies corrections to every file of one upload (identified by its GroupMe message id).
    players replaces the people (as [(xuid, origin)]); tags adds tags."""
    with connection() as conn, conn.transaction():
        ids = [r[0] for r in conn.execute("SELECT id FROM media WHERE groupme_message_id = %s "
                                          "AND status = 'awaiting_confirm'",
                                          (str(message_id),)).fetchall()]
        for mid in ids:
            if title is not None:
                conn.execute("UPDATE media SET title = %s WHERE id = %s", (title, mid))
            if game is not None:
                conn.execute("UPDATE media SET game = %s WHERE id = %s", (game, mid))
            if night is not None:
                conn.execute("UPDATE media SET night_date = %s WHERE id = %s", (night, mid))
            if match_id is not False:
                conn.execute("UPDATE media SET match_id = %s WHERE id = %s", (_uuid(match_id), mid))
            if players is not None:
                conn.execute("DELETE FROM media_players WHERE media_id = %s", (mid,))
                for xuid, origin in players:
                    conn.execute("INSERT INTO media_players (media_id, xuid, origin) "
                                 "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (mid, int(xuid), origin))
            if tags:
                for tid in _tag_ids(conn, tags).values():
                    conn.execute("INSERT INTO media_tags (media_id, tag_id, added_by) "
                                 "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (mid, tid, by))
            conn.execute("UPDATE media SET updated_at = now(), updated_by = %s WHERE id = %s",
                         (by, mid))
        return len(ids)


def save_upload_image(media_id, r2_key, thumb_key, width, height):
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET r2_key = %s, thumb_key = %s, thumbnail_url = NULL, "
                     "width = %s, height = %s, updated_at = now() WHERE id = %s",
                     (r2_key, thumb_key, width, height, media_id))


def drop_pending_upload(message_id):
    """Deletes the files of one upload still waiting for confirm! (a newer upload! replaces it)."""
    with connection() as conn, conn.transaction():
        return conn.execute("DELETE FROM media WHERE groupme_message_id = %s AND source = 'groupme' "
                            "AND status = 'awaiting_confirm'", (str(message_id),)).rowcount


def finish_upload(message_id, status, by=None):
    """awaiting_confirm -> approved | cancelled for every file of one upload. Returns the count.
    Approving locks the night and the game (the relink never changes what a person chose)."""
    extra = ", night_locked = true, game_locked = true" if status == "approved" else ""
    with connection() as conn, conn.transaction():
        return conn.execute(f"UPDATE media SET status = %s, updated_at = now(), updated_by = %s"
                            f"{extra} WHERE groupme_message_id = %s AND status = 'awaiting_confirm'",
                            (status, by, str(message_id))).rowcount


def expire_uploads(now=None):
    """Uploads nobody confirmed in time -> 'expired'. Returns how many files."""
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE media SET status = 'expired', updated_at = now() "
                            "WHERE status = 'awaiting_confirm' AND confirm_expires_at < %s",
                            (now or dt.datetime.now(dt.timezone.utc),)).rowcount


def uploads_to_remind():
    """Codes of the uploads still waiting that no recap has mentioned yet."""
    with connection() as conn:
        return [r[0] for r in conn.execute(
            "SELECT confirm_code FROM media WHERE status = 'awaiting_confirm' "
            "AND source = 'groupme' AND reminded_at IS NULL AND confirm_expires_at > now() "
            "GROUP BY confirm_code ORDER BY min(added_at)").fetchall()]


def mark_uploads_reminded(codes):
    if not codes:
        return 0
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE media SET reminded_at = now() WHERE status = 'awaiting_confirm' "
                            "AND confirm_code = ANY(%s)", (list(codes),)).rowcount


def upload_match(at, xuid, before_s=60, after_s=300):
    """The Infinite match this member was playing when `at` happened (a clip is saved during the
    game or right after it): {match_id, map, mode, xuids, score} or None."""
    with connection() as conn:
        row = conn.execute(
            "SELECT m.match_id, m.map_name, m.mode, mp.team_id FROM matches m "
            "JOIN match_players mp ON mp.match_id = m.match_id AND mp.xuid = %s "
            "WHERE m.start_time - make_interval(secs => %s) <= %s "
            "AND coalesce(m.end_time, m.start_time + interval '15 minutes') "
            "    + make_interval(secs => %s) >= %s "
            "ORDER BY m.start_time DESC LIMIT 1",
            (int(xuid), before_s, at, after_s, at)).fetchone()
        if not row:
            return None
        match_id, map_name, mode, team = row
        xuids = [r[0] for r in conn.execute(
            "SELECT xuid FROM match_players WHERE match_id = %s AND team_id IS NOT DISTINCT FROM %s "
            "ORDER BY xuid", (match_id, team)).fetchall()]
        teams = conn.execute("SELECT team_id, score FROM match_teams WHERE match_id = %s",
                             (match_id,)).fetchall()
    ours = next((s for t, s in teams if t == team), None)
    theirs = max((s for t, s in teams if t != team and s is not None), default=None)
    score = f"{ours}–{theirs}" if ours is not None and theirs is not None else None
    return {"match_id": str(match_id), "map": map_name, "mode": mode, "xuids": xuids,
            "score": score}


# ==============================
# Members audit and one member's full history (members_audit.py, member_history.py)
# ==============================
def members_audit_stats():
    """One row per active member with what the database knows about them (never asks Halo):
    Infinite rows and group games (2+ active members on the same team), the history scan,
    Halo 5 rows and group games (2+ active members in the same match) and its scan.
    [{xuid, gamertag, inf_games, inf_group, inf_last, scan_pages, scan_done, h5_games,
      h5_group, h5_first_group, h5_scan_done, h5_scanned}]"""
    sql = """
    WITH act AS (SELECT xuid, gamertag FROM players WHERE active),
    inf AS (SELECT mp.xuid, count(*) AS games, max(mp.start_time) AS last
            FROM match_players mp JOIN act USING (xuid) GROUP BY mp.xuid),
    grp AS (SELECT a.xuid, count(DISTINCT a.match_id) AS games
            FROM match_players a JOIN act pa ON pa.xuid = a.xuid
            JOIN match_players b ON b.match_id = a.match_id AND b.team_id = a.team_id
                                AND b.xuid <> a.xuid
            JOIN act pb ON pb.xuid = b.xuid
            GROUP BY a.xuid),
    h5 AS (SELECT mp.xuid, count(*) AS games
           FROM h5_match_players mp JOIN act USING (xuid) GROUP BY mp.xuid),
    h5g AS (SELECT a.xuid, count(DISTINCT a.match_id) AS games, min(m.day) AS first_day
            FROM h5_match_players a JOIN act pa ON pa.xuid = a.xuid
            JOIN h5_match_players b ON b.match_id = a.match_id AND b.xuid <> a.xuid
            JOIN act pb ON pb.xuid = b.xuid
            JOIN h5_matches m ON m.match_id = a.match_id
            GROUP BY a.xuid)
    SELECT act.xuid, act.gamertag, COALESCE(inf.games, 0), COALESCE(grp.games, 0), inf.last,
           COALESCE(hs.pages, 0), hs.done_at IS NOT NULL,
           COALESCE(h5.games, 0), COALESCE(h5g.games, 0), h5g.first_day,
           h5s.done_at IS NOT NULL, h5s.xuid IS NOT NULL
    FROM act
    LEFT JOIN inf USING (xuid) LEFT JOIN grp USING (xuid)
    LEFT JOIN h5 USING (xuid) LEFT JOIN h5g USING (xuid)
    LEFT JOIN history_scan hs ON hs.xuid = act.xuid
    LEFT JOIN h5_scan h5s ON h5s.xuid = act.xuid
    ORDER BY lower(act.gamertag)"""
    keys = ("xuid", "gamertag", "inf_games", "inf_group", "inf_last", "scan_pages", "scan_done",
            "h5_games", "h5_group", "h5_first_group", "h5_scan_done", "h5_scanned")
    with connection() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(zip(keys, (str(r[0]),) + tuple(r[1:]))) for r in rows]


def member_history_state(xuid):
    """Where one member's full history stands: {scan_done, scan_pages, queued_pending,
    h5_done, h5_matches}. Missing scan rows read as not started."""
    x = int(xuid)
    with connection() as conn:
        scan = conn.execute("SELECT pages, done_at IS NOT NULL FROM history_scan WHERE xuid = %s",
                            (x,)).fetchone()
        pending = conn.execute("SELECT count(*) FROM history_queue WHERE status = 'pending' "
                               "AND %s = ANY(xuids)", (x,)).fetchone()[0]
        h5 = conn.execute("SELECT matches, done_at IS NOT NULL FROM h5_scan WHERE xuid = %s",
                          (x,)).fetchone()
    return {"scan_pages": scan[0] if scan else 0, "scan_done": bool(scan and scan[1]),
            "queued_pending": pending, "h5_matches": h5[0] if h5 else 0,
            "h5_done": bool(h5 and h5[1])}


# ==============================
# YouTube upload (migration 015; yt_upload.py): confirmed GroupMe videos -> the channel.
# ==============================
def yt_pending(max_attempts, limit):
    """Confirmed GroupMe videos not on YouTube yet, oldest first, with their players' gamertags."""
    with connection() as conn:
        cur = conn.execute(
            "SELECT m.id, m.source_url, m.title, m.description, m.notes, m.notes_public, "
            "m.night_date, m.game, m.yt_attempts, "
            "coalesce(array_agg(p.gamertag ORDER BY p.gamertag) "
            "FILTER (WHERE p.gamertag IS NOT NULL), '{}') AS gamertags, "
            "coalesce(array_agg(t.name ORDER BY t.name) FILTER (WHERE t.name IS NOT NULL), "
            "'{}') AS tags "
            "FROM media m "
            "LEFT JOIN media_players mp ON mp.media_id = m.id "
            "LEFT JOIN players p ON p.xuid = mp.xuid "
            "LEFT JOIN media_tags mt ON mt.media_id = m.id "
            "LEFT JOIN tags t ON t.id = mt.tag_id "
            "WHERE m.kind = 'video' AND m.status = 'approved' AND m.video_id IS NULL "
            "AND m.source_url IS NOT NULL AND m.yt_attempts < %s "
            "GROUP BY m.id ORDER BY m.id LIMIT %s", (max_attempts, limit))
        cols = [c.name for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in rows:  # the two joins multiply each other: keep each name once
        r["gamertags"] = sorted(set(r["gamertags"]))
        r["tags"] = sorted(set(r["tags"]))
    return rows


def yt_failed(media_id, error):
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET yt_attempts = yt_attempts + 1, yt_error = %s, "
                     "updated_at = now() WHERE id = %s", ((error or "")[:300], media_id))


def yt_done(media_id, video_id, thumbnail_url):
    """The video is on the channel: the row becomes a YouTube video (night and game locked, so
    the feed relink never moves it; the GroupMe link stays in source_url)."""
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET kind = 'youtube', video_id = %s, thumbnail_url = %s, "
                     "yt_attempts = yt_attempts + 1, yt_error = NULL, yt_uploaded_at = now(), "
                     "night_locked = true, game_locked = true, updated_at = now() WHERE id = %s",
                     (video_id, thumbnail_url, media_id))


# ==============================
# Gallery manager /manage (portal.py; migration 016): login by GroupMe code, editing with a
# history (media_log) that can be undone, portal uploads.
# ==============================
def player_gamertag(xuid):
    """The stored gamertag of a player, or None."""
    with connection() as conn:
        row = conn.execute("SELECT gamertag FROM players WHERE xuid = %s", (int(xuid),)).fetchone()
    return row[0] if row else None


def create_login(code, nonce_hash, expires_at):
    """Stores a login code (deleting old ones). False if the code is taken by a live login."""
    with connection() as conn, conn.transaction():
        conn.execute("DELETE FROM portal_logins WHERE expires_at < now() - interval '1 day'")
        conn.execute("DELETE FROM portal_logins WHERE code = %s AND expires_at < now()", (code,))
        row = conn.execute("INSERT INTO portal_logins (code, nonce_hash, expires_at) "
                           "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING code",
                           (code, nonce_hash, expires_at)).fetchone()
    return bool(row)


def approve_login(code, xuid, now=None):
    """login! <code> from the chat. 'ok' | 'unknown' | 'expired' | 'used'."""
    now = now or dt.datetime.now(dt.timezone.utc)
    with connection() as conn, conn.transaction():
        row = conn.execute("SELECT expires_at, used_at, xuid FROM portal_logins WHERE code = %s "
                           "FOR UPDATE", (code,)).fetchone()
        if not row:
            return "unknown"
        expires, used, who = row
        if used or (who is not None and int(who) != int(xuid)):
            return "used"
        if expires < now:
            return "expired"
        conn.execute("UPDATE portal_logins SET xuid = %s, approved_at = %s WHERE code = %s",
                     (int(xuid), now, code))
    return "ok"


def claim_login(code, nonce_hash, now=None):
    """The browser that asked for the code collects it: (status, xuid). status 'ok' (xuid set,
    the code is spent), 'waiting', 'expired' or 'unknown' (wrong code or another browser)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    with connection() as conn, conn.transaction():
        row = conn.execute("SELECT nonce_hash, expires_at, xuid, used_at FROM portal_logins "
                           "WHERE code = %s FOR UPDATE", (code,)).fetchone()
        if not row or row[0] != nonce_hash or row[3] is not None:
            return "unknown", None
        if row[2] is not None:
            conn.execute("UPDATE portal_logins SET used_at = %s WHERE code = %s", (now, code))
            return "ok", int(row[2])
        if row[1] < now:
            return "expired", None
        return "waiting", None


_SNAP_COLS = ("title", "description", "notes", "notes_public", "game", "night_date", "status",
              "match_id")


def _snapshot(conn, media_id):
    row = conn.execute(f"SELECT {', '.join(_SNAP_COLS)} FROM media WHERE id = %s",
                       (media_id,)).fetchone()
    if not row:
        return None
    snap = dict(zip(_SNAP_COLS, row))
    snap["night_date"] = snap["night_date"].isoformat() if snap["night_date"] else None
    snap["match_id"] = str(snap["match_id"]) if snap["match_id"] else None
    snap["players"] = [[int(x), o] for x, o in conn.execute(
        "SELECT xuid, origin FROM media_players WHERE media_id = %s ORDER BY xuid",
        (media_id,)).fetchall()]
    snap["tags"] = [[s, n] for s, n in conn.execute(
        "SELECT t.slug, t.name FROM media_tags mt JOIN tags t ON t.id = mt.tag_id "
        "WHERE mt.media_id = %s ORDER BY t.slug", (media_id,)).fetchall()]
    return snap


def media_snapshot(media_id):
    with connection() as conn:
        return _snapshot(conn, media_id)


def _log(conn, media_id, by, action, before, after):
    conn.execute("INSERT INTO media_log (media_id, xuid, action, before, after) "
                 "VALUES (%s, %s, %s, %s, %s)",
                 (media_id, by, action, _jsonb(before), _jsonb(after)))


def _apply_changes(conn, mid, ch, by):
    """One item, inside a transaction. ch keys: title, description, notes, notes_public, game,
    night (date|None), match_id, status, players_set / players_add / players_remove ([xuid]),
    players_restore ([[xuid, origin]]), tags_set / tags_add ([(slug, name)]), tags_remove ([slug])."""
    sets, params = [], []
    for col in ("title", "description", "notes", "notes_public", "status"):
        if col in ch:
            sets.append(f"{col} = %s")
            params.append(ch[col])
    if "game" in ch:
        sets.append("game = %s, game_locked = true")
        params.append(ch["game"])
    if "night" in ch:
        sets.append("night_date = %s, night_locked = true")
        params.append(ch["night"])
        if "match_id" not in ch:
            sets.append("match_id = CASE WHEN night_date IS NOT DISTINCT FROM %s "
                        "THEN match_id ELSE NULL END")
            params.append(ch["night"])
    if "match_id" in ch:
        sets.append("match_id = %s")
        params.append(_uuid(ch["match_id"]))
    sets.append("updated_at = now(), updated_by = %s")
    params.append(by)
    conn.execute(f"UPDATE media SET {', '.join(sets)} WHERE id = %s", params + [mid])
    if "players_restore" in ch:
        conn.execute("DELETE FROM media_players WHERE media_id = %s", (mid,))
        for x, origin in ch["players_restore"]:
            conn.execute("INSERT INTO media_players (media_id, xuid, origin) VALUES (%s, %s, %s) "
                         "ON CONFLICT DO NOTHING", (mid, int(x), origin))
    if "players_set" in ch:
        conn.execute("DELETE FROM media_players WHERE media_id = %s", (mid,))
    for x in ch.get("players_set", []) + ch.get("players_add", []):
        conn.execute("INSERT INTO media_players (media_id, xuid, origin) VALUES (%s, %s, 'portal') "
                     "ON CONFLICT (media_id, xuid) DO UPDATE SET origin = 'portal'", (mid, int(x)))
    for x in ch.get("players_remove", []):
        conn.execute("DELETE FROM media_players WHERE media_id = %s AND xuid = %s", (mid, int(x)))
    if "tags_set" in ch:
        conn.execute("DELETE FROM media_tags WHERE media_id = %s", (mid,))
    new_tags = list(ch.get("tags_set", [])) + list(ch.get("tags_add", []))
    for tid in _tag_ids(conn, new_tags).values():
        conn.execute("INSERT INTO media_tags (media_id, tag_id, added_by) VALUES (%s, %s, %s) "
                     "ON CONFLICT (media_id, tag_id) DO UPDATE SET added_by = EXCLUDED.added_by",
                     (mid, tid, by))
    if ch.get("tags_remove"):
        conn.execute("DELETE FROM media_tags mt USING tags t WHERE mt.tag_id = t.id "
                     "AND mt.media_id = %s AND t.slug = ANY(%s)", (mid, list(ch["tags_remove"])))


def media_edit(media_ids, changes, by, action="edit"):
    """Applies the same changes to each item and logs before/after. {id: after snapshot} of the
    items that exist (unchanged ones are not logged)."""
    out = {}
    with connection() as conn, conn.transaction():
        for mid in media_ids:
            before = _snapshot(conn, mid)
            if before is None:
                continue
            _apply_changes(conn, mid, changes, by)
            after = _snapshot(conn, mid)
            if after != before:
                _log(conn, mid, by, action, before, after)
            out[mid] = after
    return out


def media_manage_items(limit=3000):
    """Every gallery item for the manager (any status), newest first, with the private fields."""
    sql = """
    SELECT m.id, m.kind, m.source, m.status, m.video_id, m.title, m.description, m.notes,
           m.notes_public, m.game, m.night_date, m.night_locked, m.match_id, m.captured_at,
           m.published_at, m.added_at, m.updated_at, m.r2_key, m.thumb_key, m.thumbnail_url,
           m.source_url, m.preview_url, m.width, m.height, m.uploaded_by, up.gamertag,
           m.confirm_code, m.confirm_expires_at, m.yt_error,
           COALESCE((SELECT json_agg(json_build_object('xuid', mp.xuid::text, 'gamertag', p.gamertag,
                                                       'origin', mp.origin)
                                     ORDER BY lower(p.gamertag))
                     FROM media_players mp JOIN players p ON p.xuid = mp.xuid
                     WHERE mp.media_id = m.id), '[]'::json),
           COALESCE((SELECT json_agg(json_build_object('slug', t.slug, 'name', t.name)
                                     ORDER BY t.slug)
                     FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
                     WHERE mt.media_id = m.id), '[]'::json)
    FROM media m LEFT JOIN players up ON up.xuid = m.uploaded_by
    ORDER BY coalesce(m.captured_at, m.published_at, m.added_at) DESC, m.id DESC
    LIMIT %s"""
    keys = ("id", "kind", "source", "status", "video_id", "title", "description", "notes",
            "notes_public", "game", "night_date", "night_locked", "match_id", "captured_at",
            "published_at", "added_at", "updated_at", "r2_key", "thumb_key", "thumbnail_url",
            "source_url", "preview_url", "width", "height", "uploaded_by", "uploader",
            "confirm_code", "confirm_expires_at", "yt_error", "players", "tags")
    with connection() as conn:
        return [dict(zip(keys, r)) for r in conn.execute(sql, (int(limit),)).fetchall()]


def media_row(media_id):
    """One media row (all columns) as a dict, or None."""
    with connection() as conn:
        cur = conn.execute("SELECT * FROM media WHERE id = %s", (int(media_id),))
        row = cur.fetchone()
        return dict(zip([d.name for d in cur.description], row)) if row else None


def media_delete(media_id, by):
    """Deletes an item (logged). Returns the deleted row (for its R2 keys) or None."""
    with connection() as conn, conn.transaction():
        before = _snapshot(conn, media_id)
        cur = conn.execute("DELETE FROM media WHERE id = %s RETURNING *", (int(media_id),))
        row = cur.fetchone()
        if not row:
            return None
        _log(conn, media_id, by, "delete", before, None)
        return dict(zip([d.name for d in cur.description], row))


def tags_with_counts():
    """[{slug, name, count}] of every tag, most used first."""
    with connection() as conn:
        rows = conn.execute("SELECT t.slug, t.name, count(mt.media_id) FROM tags t "
                            "LEFT JOIN media_tags mt ON mt.tag_id = t.id "
                            "GROUP BY t.id ORDER BY count(mt.media_id) DESC, t.slug").fetchall()
    return [{"slug": s, "name": n, "count": c} for s, n, c in rows]


def tag_rename(slug, name, by):
    """Changes how a tag is written (its slug stays). Returns True if it exists."""
    with connection() as conn, conn.transaction():
        row = conn.execute("UPDATE tags SET name = %s WHERE slug = %s RETURNING id",
                           (name, slug)).fetchone()
        if row:
            _log(conn, 0, by, "tag-rename", {"slug": slug}, {"slug": slug, "name": name})
    return bool(row)


def tag_merge(src, dst, by):
    """Moves every item of tag `src` to tag `dst` and deletes `src`. Returns the items moved,
    or None if either tag is missing."""
    with connection() as conn, conn.transaction():
        a = conn.execute("SELECT id FROM tags WHERE slug = %s", (src,)).fetchone()
        b = conn.execute("SELECT id FROM tags WHERE slug = %s", (dst,)).fetchone()
        if not a or not b or a[0] == b[0]:
            return None
        moved = conn.execute("INSERT INTO media_tags (media_id, tag_id, added_by) "
                             "SELECT media_id, %s, added_by FROM media_tags WHERE tag_id = %s "
                             "ON CONFLICT DO NOTHING", (b[0], a[0])).rowcount
        conn.execute("DELETE FROM tags WHERE id = %s", (a[0],))
        _log(conn, 0, by, "tag-merge", {"slug": src}, {"slug": dst, "items": moved})
    return moved


def media_log_entries(media_id=None, limit=100):
    """[{id, media_id, gamertag, action, before, after, at, undone_at, title}] newest first."""
    where, params = "", []
    if media_id is not None:
        where = "WHERE l.media_id = %s"
        params.append(int(media_id))
    params.append(int(limit))
    with connection() as conn:
        rows = conn.execute(
            "SELECT l.id, l.media_id, p.gamertag, l.action, l.before, l.after, l.at, l.undone_at, "
            "m.title, l.xuid FROM media_log l LEFT JOIN players p ON p.xuid = l.xuid "
            f"LEFT JOIN media m ON m.id = l.media_id {where} ORDER BY l.id DESC LIMIT %s",
            params).fetchall()
    keys = ("id", "media_id", "gamertag", "action", "before", "after", "at", "undone_at", "title",
            "xuid")
    return [dict(zip(keys, r)) for r in rows]


def media_log_entry(log_id):
    with connection() as conn:
        row = conn.execute("SELECT id, media_id, xuid, action, before, after, undone_at "
                           "FROM media_log WHERE id = %s", (int(log_id),)).fetchone()
    keys = ("id", "media_id", "xuid", "action", "before", "after", "undone_at")
    return dict(zip(keys, row)) if row else None


def media_undo(log_id, by):
    """Puts an item back as it was before a logged change. The after snapshot of the item, or
    None when the entry cannot be undone (already undone, deleted item, tag operation)."""
    with connection() as conn, conn.transaction():
        row = conn.execute("SELECT media_id, action, before, undone_at FROM media_log "
                           "WHERE id = %s FOR UPDATE", (int(log_id),)).fetchone()
        if not row or row[3] is not None or row[1] not in ("edit", "bulk", "undo") or not row[2]:
            return None
        mid, _, snap, _ = row
        current = _snapshot(conn, mid)
        if current is None:
            return None
        ch = {k: snap[k] for k in ("title", "description", "notes", "notes_public", "status")}
        ch["game"] = snap["game"]
        ch["night"] = dt.date.fromisoformat(snap["night_date"]) if snap["night_date"] else None
        ch["match_id"] = snap["match_id"]
        ch["players_restore"] = snap["players"]
        ch["tags_set"] = [tuple(t) for t in snap["tags"]]
        _apply_changes(conn, mid, ch, by)
        after = _snapshot(conn, mid)
        conn.execute("UPDATE media_log SET undone_at = now() WHERE id = %s", (int(log_id),))
        _log(conn, mid, by, "undo", current, after)
        return after


def portal_uploads_today(xuid, since):
    """How many items this member added from the portal since `since`."""
    with connection() as conn:
        return conn.execute("SELECT count(*) FROM media WHERE uploaded_by = %s "
                            "AND source IN ('portal', 'link') AND added_at >= %s",
                            (int(xuid), since)).fetchone()[0]


def create_portal_media(fields, players=(), tags=(), by=None):
    """A new approved item from the portal (image in R2, video waiting in R2 for YouTube, or a
    YouTube link). fields: kind, source, video_id, r2_key, thumb_key, width, height,
    thumbnail_url, title, description, game, night_date, match_id, captured_at, published_at,
    source_url, preview_url. Returns the new id, or None when the
    YouTube video is already stored."""
    cols = ("kind", "source", "video_id", "r2_key", "thumb_key", "width", "height",
            "thumbnail_url", "title", "description", "game", "night_date", "match_id",
            "captured_at", "published_at", "source_url", "preview_url")
    vals = [fields.get(c) for c in cols]
    vals[cols.index("match_id")] = _uuid(fields.get("match_id"))
    with connection() as conn, conn.transaction():
        row = conn.execute(
            f"INSERT INTO media ({', '.join(cols)}, game_locked, night_locked, status, uploaded_by, "
            f"updated_by) VALUES ({', '.join(['%s'] * len(cols))}, true, true, 'approved', %s, %s) "
            "ON CONFLICT (video_id) DO NOTHING RETURNING id", vals + [by, by]).fetchone()
        if not row:
            return None
        mid = row[0]
        _apply_changes(conn, mid, {"players_add": list(players), "tags_add": list(tags)}, by)
        _log(conn, mid, by, "create", None, _snapshot(conn, mid))
    return mid


def media_id_for_video(video_id):
    with connection() as conn:
        row = conn.execute("SELECT id FROM media WHERE video_id = %s", (video_id,)).fetchone()
    return row[0] if row else None


def night_players(night_date):
    """[xuid] of the members who played group games that night (night_attendance)."""
    with connection() as conn:
        return [int(r[0]) for r in conn.execute(
            "SELECT xuid FROM night_attendance WHERE night_date = %s ORDER BY games DESC, xuid",
            (night_date,)).fetchall()]


def played_nights(limit=400):
    """[(night_date, games, wins, losses, ties)] of the nights with group games, newest first."""
    with connection() as conn:
        return conn.execute("SELECT night_date, games, wins, losses, ties FROM game_nights "
                            "WHERE games > 0 ORDER BY night_date DESC LIMIT %s",
                            (int(limit),)).fetchall()


def active_players():
    """[(xuid, gamertag)] of the active members, by name."""
    with connection() as conn:
        return conn.execute("SELECT xuid, gamertag FROM players WHERE active "
                            "ORDER BY lower(gamertag)").fetchall()


def recent_group_players(nights=3):
    """[(xuid, gamertag)] of the active members who played any of the last group nights."""
    with connection() as conn:
        return conn.execute(
            "SELECT DISTINCT p.xuid, p.gamertag FROM night_attendance a "
            "JOIN players p ON p.xuid = a.xuid WHERE p.active AND a.night_date IN ("
            "SELECT night_date FROM game_nights WHERE games > 0 ORDER BY night_date DESC LIMIT %s) "
            "ORDER BY p.gamertag", (int(nights),)).fetchall()


# ==============================
# Photos and videos seen in the chat (migration 017), for upload! sent as a reply
# ==============================
def remember_groupme_media(message_id, sender_id, sender_name, created_at, text, attachments,
                           keep_days=30):
    """Stores one chat message with photos/videos (once) and forgets the old ones."""
    with connection() as conn, conn.transaction():
        conn.execute("INSERT INTO groupme_media (message_id, sender_id, sender_name, created_at, "
                     "text, attachments) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                     (str(message_id), str(sender_id), sender_name or "", created_at, text or "",
                      _jsonb(attachments)))
        conn.execute("DELETE FROM groupme_media WHERE created_at < now() - make_interval(days => %s)",
                     (int(keep_days),))


def groupme_media(message_id):
    """{message_id, sender_id, sender_name, created_at, text, attachments} or None."""
    with connection() as conn:
        row = conn.execute("SELECT message_id, sender_id, sender_name, created_at, text, attachments "
                           "FROM groupme_media WHERE message_id = %s", (str(message_id),)).fetchone()
    keys = ("message_id", "sender_id", "sender_name", "created_at", "text", "attachments")
    return dict(zip(keys, row)) if row else None

# Xbox clips (migration 018; xbox_clips.py): the Trees' Halo clips straight from Xbox.
# Rows: kind 'video', source 'xbox', pov_xuid = uploaded_by = the owner, source_url NULL.
# ==============================
AUTOCLIPS_MODES = ("auto", "ask", "off")


def autoclips_modes():
    """{xuid: mode} of the active members."""
    with connection() as conn:
        return {int(x): m for x, m in conn.execute(
            "SELECT xuid, autoclips FROM players WHERE active").fetchall()}


def get_autoclips(xuid):
    with connection() as conn:
        row = conn.execute("SELECT autoclips FROM players WHERE xuid = %s", (int(xuid),)).fetchone()
    return row[0] if row else None


def set_autoclips(xuid, mode):
    if mode not in AUTOCLIPS_MODES:
        raise ValueError(mode)
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE players SET autoclips = %s WHERE xuid = %s",
                            (mode, int(xuid))).rowcount


_XBOX_COLS = ("id", "xbox_clip_id", "status", "xbox_flag", "captured_at", "duration_s", "game",
              "night_date", "match_id", "confirm_code", "pov_xuid", "video_id", "reminded_at",
              "lang", "added_at")


def _xbox_rows(conn, where, params):
    rows = conn.execute(f"SELECT {', '.join(_XBOX_COLS)} FROM media WHERE source = 'xbox' "
                        f"AND {where} ORDER BY captured_at, id", params).fetchall()
    return [dict(zip(_XBOX_COLS, r)) for r in rows]


def xbox_known(clip_ids):
    """{xbox_clip_id: row} of the clips already stored (any status)."""
    if not clip_ids:
        return {}
    with connection() as conn:
        return {r["xbox_clip_id"]: r
                for r in _xbox_rows(conn, "xbox_clip_id = ANY(%s)", (list(clip_ids),))}


def xbox_touch(clip_ids, when=None):
    """The Xbox listing still has these clips."""
    if not clip_ids:
        return 0
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE media SET xbox_seen_at = %s WHERE source = 'xbox' "
                            "AND xbox_clip_id = ANY(%s)",
                            (when or dt.datetime.now(dt.timezone.utc), list(clip_ids))).rowcount


def xbox_near(xuid, start, end, pad_s=15):
    """This Tree's stored clips whose recording overlaps [start - pad, end + pad] (not the
    cancelled / hidden / failed ones): the candidates for 'the same moment twice'."""
    with connection() as conn:
        return _xbox_rows(
            conn, "pov_xuid = %s AND status NOT IN ('cancelled', 'hidden', 'failed') "
                  "AND captured_at <= %s AND captured_at "
                  "    + make_interval(secs => coalesce(duration_s, 0)::float8) >= %s",
            (int(xuid), end + dt.timedelta(seconds=pad_s), start - dt.timedelta(seconds=pad_s)))


def xbox_shared_twin(xuid, at, before_h=36, after_s=300):
    """The one Xbox clip of this Tree that a video sent to GroupMe at `at` is probably a copy of:
    recorded in [at - before_h, at + after_s] and offered, going up or on the channel. None when
    there is none or more than one (then nobody can tell which)."""
    with connection() as conn:
        rows = _xbox_rows(
            conn, "pov_xuid = %s AND status IN ('awaiting_confirm', 'uploading', 'approved') "
                  "AND captured_at BETWEEN %s AND %s",
            (int(xuid), at - dt.timedelta(hours=before_h), at + dt.timedelta(seconds=after_s)))
    return rows[0] if len(rows) == 1 else None


def shared_twin_of_clip(xuid, start, after_h=36, before_s=300):
    """{id, source, status} of the one video this Tree sent through GroupMe or the portal in
    [start - before_s, start + after_h] (waiting, going up or published): an Xbox clip recorded
    at `start` is probably the same video. None when there is none or more than one."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, source, status FROM media WHERE source IN ('groupme', 'portal') "
            "AND kind IN ('video', 'youtube') AND uploaded_by = %s "
            "AND status IN ('awaiting_confirm', 'uploading', 'approved') "
            "AND coalesce(published_at, captured_at, added_at) BETWEEN %s AND %s",
            (int(xuid), start - dt.timedelta(seconds=before_s),
             start + dt.timedelta(hours=after_h))).fetchall()
    return dict(zip(("id", "source", "status"), rows[0])) if len(rows) == 1 else None


def xbox_owner_rows(xuid, statuses):
    with connection() as conn:
        return _xbox_rows(conn, "pov_xuid = %s AND status = ANY(%s)", (int(xuid), list(statuses)))


def create_xbox_clip(row, players):
    """Stores one clip (row: column -> value) and its players [(xuid, origin)].
    Returns the new id, or None if the clip was already stored."""
    cols = list(row)
    with connection() as conn, conn.transaction():
        got = conn.execute(
            f"INSERT INTO media (kind, source, {', '.join(cols)}) "
            f"VALUES ('video', 'xbox', {', '.join(['%s'] * len(cols))}) "
            "ON CONFLICT (xbox_clip_id) DO NOTHING RETURNING id",
            [_uuid(row[c]) if c == "match_id" else row[c] for c in cols]).fetchone()
        if not got:
            return None
        for xuid, origin in players:
            conn.execute("INSERT INTO media_players (media_id, xuid, origin) VALUES (%s, %s, %s) "
                         "ON CONFLICT DO NOTHING", (got[0], int(xuid), origin))
        return got[0]


def xbox_update(media_id, players=None, **cols):
    """Sets some columns of one Xbox row (and replaces its 'night' players if given)."""
    with connection() as conn, conn.transaction():
        if cols:
            sets = ", ".join(f"{c} = %s" for c in cols)
            conn.execute(f"UPDATE media SET {sets}, updated_at = now() WHERE id = %s "
                         "AND source = 'xbox'",
                         [_uuid(v) if c == "match_id" else v for c, v in cols.items()] + [media_id])
        if players is not None:
            conn.execute("DELETE FROM media_players WHERE media_id = %s AND origin = 'night'",
                         (media_id,))
            for xuid, origin in players:
                conn.execute("INSERT INTO media_players (media_id, xuid, origin) "
                             "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                             (media_id, int(xuid), origin))


def xbox_open_code(xuid, night_date):
    """The code of this Tree's clips of that night still being offered and not yet in a post."""
    with connection() as conn:
        row = conn.execute("SELECT confirm_code FROM media WHERE source = 'xbox' "
                           "AND status = 'awaiting_confirm' AND pov_xuid = %s "
                           "AND night_date IS NOT DISTINCT FROM %s AND reminded_at IS NULL "
                           "ORDER BY added_at DESC LIMIT 1", (int(xuid), night_date)).fetchone()
    return row[0] if row else None


def xbox_batch(code):
    """The Xbox clips still offered under this code (oldest first). If none is waiting any more,
    the newest clip that used the code (so the bot can say it was done or expired); [] if the
    code was never an Xbox one."""
    with connection() as conn:
        rows = _xbox_rows(conn, "confirm_code = %s AND status = 'awaiting_confirm'", (code,))
        if rows:
            return rows
        rows = _xbox_rows(conn, "confirm_code = %s", (code,))
        return rows[-1:]


def xbox_decide(media_ids, status, by=None):
    """awaiting_confirm -> uploading | cancelled. Approving locks the night and the game."""
    extra = ", night_locked = true, game_locked = true" if status == "uploading" else ""
    with connection() as conn, conn.transaction():
        return conn.execute(f"UPDATE media SET status = %s, updated_at = now(), updated_by = %s"
                            f"{extra} WHERE id = ANY(%s) AND source = 'xbox' "
                            "AND status = 'awaiting_confirm'",
                            (status, by, list(media_ids))).rowcount


def xbox_to_offer():
    """[(code, gamertag, clips)] offered and not yet in a recap, oldest first."""
    with connection() as conn:
        return conn.execute(
            "SELECT m.confirm_code, p.gamertag, count(*) FROM media m "
            "JOIN players p ON p.xuid = m.pov_xuid "
            "WHERE m.source = 'xbox' AND m.status = 'awaiting_confirm' AND m.reminded_at IS NULL "
            "AND m.confirm_expires_at > now() "
            "GROUP BY m.confirm_code, p.gamertag ORDER BY min(m.captured_at)").fetchall()


def xbox_mark_offered(codes):
    if not codes:
        return 0
    with connection() as conn, conn.transaction():
        return conn.execute("UPDATE media SET reminded_at = now() WHERE source = 'xbox' "
                            "AND status = 'awaiting_confirm' AND confirm_code = ANY(%s)",
                            (list(codes),)).rowcount


def xbox_to_upload(max_attempts, limit):
    """Approved Xbox clips waiting for the copy to YouTube (oldest first), shaped like
    yt_pending() plus xbox_clip_id, pov_xuid and the owner's gamertag."""
    with connection() as conn:
        cur = conn.execute(
            "SELECT m.id, m.xbox_clip_id, m.pov_xuid, own.gamertag AS owner, m.title, "
            "m.description, m.notes, m.notes_public, m.night_date, m.game, m.yt_attempts, "
            "coalesce(array_agg(p.gamertag ORDER BY p.gamertag) "
            "FILTER (WHERE p.gamertag IS NOT NULL), '{}') AS gamertags, "
            "coalesce(array_agg(t.name ORDER BY t.name) FILTER (WHERE t.name IS NOT NULL), "
            "'{}') AS tags "
            "FROM media m "
            "LEFT JOIN players own ON own.xuid = m.pov_xuid "
            "LEFT JOIN media_players mp ON mp.media_id = m.id "
            "LEFT JOIN players p ON p.xuid = mp.xuid "
            "LEFT JOIN media_tags mt ON mt.media_id = m.id "
            "LEFT JOIN tags t ON t.id = mt.tag_id "
            "WHERE m.source = 'xbox' AND m.status = 'uploading' AND m.video_id IS NULL "
            "AND m.yt_attempts < %s "
            "GROUP BY m.id, own.gamertag ORDER BY m.id LIMIT %s", (max_attempts, limit))
        cols = [c.name for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in rows:
        r["gamertags"] = sorted(set(r["gamertags"]))
        r["tags"] = sorted(set(r["tags"]))
    return rows


def xbox_uploading_owners():
    with connection() as conn:
        return {int(r[0]) for r in conn.execute(
            "SELECT DISTINCT pov_xuid FROM media WHERE source = 'xbox' AND status = 'uploading' "
            "AND pov_xuid IS NOT NULL").fetchall()}


def xbox_uploaded(media_id, video_id, thumbnail_url):
    """On the channel: public from now on, and announced in the next recap."""
    yt_done(media_id, video_id, thumbnail_url)
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET status = 'approved', announced_at = NULL, "
                     "added_at = now() WHERE id = %s", (media_id,))


def xbox_give_up(media_id, error):
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET status = 'failed', yt_error = %s, updated_at = now() "
                     "WHERE id = %s", ((error or "")[:300], media_id))


def xbox_link_moment(media_id):
    """Groups this clip with clips of OTHER Trees of the same match whose recording overlaps it
    (several POVs of one play): they share a moment; the longest view opens first.
    Returns the moment id or None."""
    with connection() as conn, conn.transaction():
        me = conn.execute("SELECT match_id, night_date, captured_at, "
                          "captured_at + make_interval(secs => coalesce(duration_s, 0)::float8), "
                          "pov_xuid, moment_id FROM media WHERE id = %s", (media_id,)).fetchone()
        if not me or not me[0] or not me[2]:
            return None
        match_id, night, start, end, pov, moment = me
        others = conn.execute(
            "SELECT id, moment_id FROM media WHERE match_id = %s AND id <> %s "
            "AND pov_xuid IS DISTINCT FROM %s AND captured_at IS NOT NULL "
            "AND status NOT IN ('cancelled', 'failed') "
            "AND captured_at <= %s "
            "AND captured_at + make_interval(secs => coalesce(duration_s, 0)::float8) >= %s",
            (match_id, media_id, pov, end, start)).fetchall()
        if not others:
            return moment
        moment = moment or next((m for _, m in others if m), None)
        if not moment:
            moment = conn.execute("INSERT INTO moments (night_date, match_id, start_at, end_at) "
                                  "VALUES (%s, %s, %s, %s) RETURNING id",
                                  (night, match_id, start, end)).fetchone()[0]
        ids = [media_id] + [i for i, _ in others]
        conn.execute("UPDATE media SET moment_id = %s WHERE id = ANY(%s)", (moment, ids))
        conn.execute("UPDATE moments SET start_at = least(start_at, %s), "
                     "end_at = greatest(end_at, %s) WHERE id = %s", (start, end, moment))
        conn.execute("UPDATE media SET is_primary = (id = ("
                     "  SELECT id FROM media WHERE moment_id = %s "
                     "  ORDER BY coalesce(duration_s, 0) DESC, id LIMIT 1)) "
                     "WHERE moment_id = %s", (moment, moment))
        return moment


# ==============================
# Portal videos waiting in R2 (tmp-video/) until yt_upload.py copies them to YouTube
# ==============================
def portal_video_cleanup():
    """[(id, r2_key, thumb_key)] of portal videos already on YouTube whose temporary R2 copy is
    still there. The caller deletes the objects, then calls portal_video_forget(id)."""
    with connection() as conn:
        return conn.execute("SELECT id, r2_key, thumb_key FROM media WHERE kind = 'youtube' "
                            "AND r2_key LIKE 'tmp-video/%%'").fetchall()


def portal_video_forget(media_id):
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET r2_key = NULL, thumb_key = NULL, source_url = NULL, "
                     "preview_url = NULL WHERE id = %s", (media_id,))


def portal_videos_waiting(older_than):
    """[(id, r2_key)] of portal videos still waiting in R2 whose signed link was made before
    `older_than` (it lives 7 days: refresh it before it dies)."""
    with connection() as conn:
        return conn.execute("SELECT id, r2_key FROM media WHERE kind = 'video' "
                            "AND r2_key LIKE 'tmp-video/%%' AND video_id IS NULL "
                            "AND coalesce(updated_at, added_at) < %s", (older_than,)).fetchall()


def portal_video_relink(media_id, source_url):
    with connection() as conn, conn.transaction():
        conn.execute("UPDATE media SET source_url = %s, updated_at = now() WHERE id = %s",
                     (source_url, media_id))


# ==============================
# Status page (status.py)
# ==============================
def status_overview(max_attempts=None):
    """Numbers for /status: last ingestion runs, gallery counts, YouTube queue, full history."""
    max_attempts = max_attempts or int(os.getenv("YT_MAX_ATTEMPTS", "3"))
    with connection() as conn:
        runs = [{"source": r[0], "started_at": r[1], "finished_at": r[2], "new_matches": r[3],
                 "status": r[4]}
                for r in conn.execute(
                    "SELECT source, started_at, finished_at, new_matches, status "
                    "FROM ingest_runs ORDER BY id DESC LIMIT 20").fetchall()]
        row = conn.execute(
            "SELECT count(*) FILTER (WHERE status = 'approved' AND kind IN ('youtube', 'video')), "
            "count(*) FILTER (WHERE status = 'approved' AND kind = 'image'), "
            "count(*) FILTER (WHERE status = 'hidden'), "
            "count(*) FILTER (WHERE status = 'awaiting_confirm'), "
            "count(*) FILTER (WHERE kind = 'video' AND status = 'approved' AND video_id IS NULL "
            "                 AND source_url IS NOT NULL AND yt_attempts < %s), "
            "count(*) FILTER (WHERE kind = 'video' AND status = 'approved' AND video_id IS NULL "
            "                 AND yt_attempts >= %s), "
            "min(added_at) FILTER (WHERE kind = 'video' AND status = 'approved' AND video_id IS NULL "
            "                 AND source_url IS NOT NULL AND yt_attempts < %s) "
            "FROM media", (max_attempts, max_attempts, max_attempts)).fetchone()
        lock = conn.execute("SELECT payload FROM site_snapshots WHERE key = 'youtube_lock'").fetchone()
    media = {"videos": row[0], "images": row[1], "hidden": row[2], "awaiting": row[3],
             "yt_waiting": row[4], "yt_failed": row[5], "yt_oldest": row[6],
             "yt_lock": (lock[0] or None) if lock else None}
    try:
        history = history_status()
    except Exception:
        history = None
    return {"ingest_runs": runs, "media": media, "history": history}


# ==============================
# Trees Wrapped (wrapped.py)
# ==============================
def wrapped_rows(first, last):
    """Every member row on the group's team in the group games of nights [first, last]:
    [{night_date, match_id, start_time, duration_s, map, mode, outcome, xuid, gamertag,
      kills, deaths, assists, damage_dealt, accuracy, personal_score, max_killing_spree, active}]
    oldest first (active = still a member; ex-members count for the games, not as Trees). Same "group game" as ggs (night_games)."""
    with connection() as conn:
        cur = conn.execute(
            "SELECT ng.night_date, ng.match_id::text, ng.start_time, m.duration_s, ng.map, ng.mode, "
            "ng.outcome, mp.xuid::text, p.gamertag, mp.kills, mp.deaths, mp.assists, "
            "mp.damage_dealt, mp.accuracy, mp.personal_score, mp.max_killing_spree, p.active "
            "FROM night_games ng JOIN matches m ON m.match_id = ng.match_id "
            "JOIN match_players mp ON mp.match_id = ng.match_id AND mp.team_id IS NOT DISTINCT FROM ng.team_id "
            "JOIN players p ON p.xuid = mp.xuid "
            "WHERE ng.night_date BETWEEN %s AND %s "
            "ORDER BY ng.start_time, lower(p.gamertag)", (first, last))
        cols = [c.name for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in rows:
        if r["accuracy"] is not None:
            r["accuracy"] = float(r["accuracy"])
    return rows


def wrapped_media(first, last):
    """Gallery items of nights [first, last]: ({kind: count}, {xuid: count of items they are in})."""
    with connection() as conn:
        kinds = dict(conn.execute(
            "SELECT CASE WHEN kind = 'image' THEN 'captures' ELSE 'clips' END, count(*) FROM media "
            "WHERE status = 'approved' AND night_date BETWEEN %s AND %s GROUP BY 1",
            (first, last)).fetchall())
        per = dict(conn.execute(
            "SELECT mp.xuid::text, count(DISTINCT m.id) FROM media m "
            "JOIN media_players mp ON mp.media_id = m.id "
            "WHERE m.status = 'approved' AND m.night_date BETWEEN %s AND %s GROUP BY 1",
            (first, last)).fetchall())
    return kinds, per


def first_nights():
    """{xuid: when they became a Tree} to spot the Trees new this year: "Tree since"
    (tree_since.py, counts Halo 5 too, or the sheet override); without it, their first
    group night stored."""
    with connection() as conn:
        return {str(x): d for x, d in conn.execute(
            "SELECT p.xuid, COALESCE(p.tree_since, min(a.night_date)) FROM players p "
            "LEFT JOIN night_attendance a ON a.xuid = p.xuid "
            "GROUP BY p.xuid, p.tree_since").fetchall() if d}


# ==============================
# Maps & Modes catalog (/maps, /modes; migration 019; maps.py)
# ==============================
_MAP_KEY = "lower(replace({}, ' ', ''))"


def map_art_targets(limit=60, max_tries=3, retry_days=7):
    """Maps of group games still without a picture: [{key, name, asset_id, version_id}], the
    most played version of each map, most played maps first. A map that failed max_tries times
    (or had no picture) is tried again after retry_days."""
    key = _MAP_KEY.format("ng.map")
    sql = f"""
        WITH plays AS (
            SELECT {key} AS map_key, ng.map AS name, m.map_asset_id, m.map_version_id,
                   count(*) AS n, max(ng.start_time) AS last
            FROM night_games ng JOIN matches m ON m.match_id = ng.match_id
            WHERE ng.map IS NOT NULL AND m.map_asset_id IS NOT NULL
            GROUP BY 1, 2, 3, 4
        ), best AS (
            SELECT DISTINCT ON (map_key) map_key, name, map_asset_id, map_version_id,
                   sum(n) OVER (PARTITION BY map_key) AS total
            FROM plays ORDER BY map_key, n DESC, last DESC
        )
        SELECT b.map_key, b.name, b.map_asset_id, b.map_version_id FROM best b
        LEFT JOIN map_art a ON a.map_key = b.map_key
        WHERE a.map_key IS NULL
           OR (a.image IS NULL AND (a.tries < %s
                                    OR a.updated_at < now() - make_interval(days => %s)))
        ORDER BY b.total DESC, b.map_key LIMIT %s"""
    with connection() as conn:
        rows = conn.execute(sql, (max_tries, retry_days, limit)).fetchall()
    return [{"key": r[0], "name": r[1], "asset_id": str(r[2]), "version_id": str(r[3])}
            for r in rows]


def save_map_art(key, name, asset_id=None, version_id=None, public_name=None, description=None,
                 image=None, thumb=None, width=None, height=None, source_url=None, error=None,
                 give_up=False):
    """Stores what was found for a map. Without an image the try is counted (give_up=True
    counts it as the last one: the map has no picture to download)."""
    failed = image is None
    with connection() as conn:
        conn.execute(
            "INSERT INTO map_art AS a (map_key, name, asset_id, version_id, public_name, "
            "description, image, thumb, width, height, source_url, tries, error, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()) "
            "ON CONFLICT (map_key) DO UPDATE SET name = EXCLUDED.name, "
            "asset_id = EXCLUDED.asset_id, version_id = EXCLUDED.version_id, "
            "public_name = coalesce(EXCLUDED.public_name, a.public_name), "
            "description = coalesce(EXCLUDED.description, a.description), "
            "image = coalesce(EXCLUDED.image, a.image), thumb = coalesce(EXCLUDED.thumb, a.thumb), "
            "width = coalesce(EXCLUDED.width, a.width), height = coalesce(EXCLUDED.height, a.height), "
            "source_url = coalesce(EXCLUDED.source_url, a.source_url), "
            "tries = CASE WHEN EXCLUDED.image IS NOT NULL THEN 0 "
            "             WHEN %s THEN greatest(a.tries + 1, 3) ELSE a.tries + 1 END, "
            "error = EXCLUDED.error, updated_at = now()",
            (key, name, _uuid(asset_id), _uuid(version_id), public_name, description, image,
             thumb, width, height, source_url, (3 if give_up else 1) if failed else 0, error,
             give_up))


def map_art_index():
    """{map_key: {"public_name", "description", "has_image", "version"}} for the catalog."""
    with connection() as conn:
        rows = conn.execute("SELECT map_key, public_name, description, image IS NOT NULL, "
                            "extract(epoch FROM updated_at)::bigint FROM map_art").fetchall()
    return {r[0]: {"public_name": r[1], "description": r[2], "has_image": r[3], "version": r[4]}
            for r in rows}


def map_art_image(key, kind="image"):
    """The stored WebP bytes ('image' 1280 px or 'thumb' 480 px) or None."""
    col = {"image": "image", "thumb": "thumb"}[kind]
    with connection() as conn:
        row = conn.execute(f"SELECT {col} FROM map_art WHERE map_key = %s", (key,)).fetchone()
    return bytes(row[0]) if row and row[0] is not None else None


def catalog_rows():
    """Everything the catalog counts, from the group games (night_games). Each game carries what
    tells its size (12v12 / 8v8 / 4v4, maps.team_size): playlist, game variant, the biggest
    team of its roster (members + match_rivals) and how many teams it had.
      games:  [(map, mode, mode_category, playlist, variant, biggest, teams, rivals_saved,
                games, wins, losses, ties, nights, first, last, seconds)]
      trees:  [(map, mode, mode_category, playlist, variant, biggest, teams, rivals_saved,
                gamertag, gamerpic, games, wins, kills, deaths, assists)] the members on the
                group's team;
      media:  [(map, media id)] public gallery items linked to a match, newest first."""
    shape = (
        "WITH roster AS (SELECT r.match_id, r.team_id, count(*) AS n FROM ("
        "  SELECT match_id, team_id FROM match_players UNION ALL "
        "  SELECT match_id, team_id FROM match_rivals) r "
        "  WHERE r.match_id IN (SELECT match_id FROM night_games) GROUP BY 1, 2), "
        "shape AS (SELECT match_id, max(n) AS biggest, count(*) AS teams FROM roster GROUP BY 1) ")
    kind = ("ng.map, ng.mode, m.mode_category, m.playlist_name, m.variant_name, s.biggest, "
            "s.teams, m.rivals_saved")
    with connection() as conn:
        games = conn.execute(
            shape + f"SELECT {kind}, count(*), "
            "count(*) FILTER (WHERE ng.outcome = 'win'), count(*) FILTER (WHERE ng.outcome = 'loss'), "
            "count(*) FILTER (WHERE ng.outcome = 'tie'), count(DISTINCT ng.night_date), "
            "min(ng.night_date), max(ng.night_date), coalesce(sum(m.duration_s), 0) "
            "FROM night_games ng JOIN matches m ON m.match_id = ng.match_id "
            "LEFT JOIN shape s ON s.match_id = ng.match_id "
            f"WHERE ng.map IS NOT NULL AND ng.mode IS NOT NULL GROUP BY {kind}").fetchall()
        trees = conn.execute(
            shape + f"SELECT {kind}, p.gamertag, p.gamerpic, count(*), "
            "count(*) FILTER (WHERE ng.outcome = 'win'), coalesce(sum(mp.kills), 0), "
            "coalesce(sum(mp.deaths), 0), coalesce(sum(mp.assists), 0) "
            "FROM night_games ng JOIN matches m ON m.match_id = ng.match_id "
            "LEFT JOIN shape s ON s.match_id = ng.match_id "
            "JOIN match_players mp ON mp.match_id = ng.match_id "
            "AND mp.team_id IS NOT DISTINCT FROM ng.team_id JOIN players p ON p.xuid = mp.xuid "
            "WHERE ng.map IS NOT NULL AND ng.mode IS NOT NULL "
            f"GROUP BY {kind}, p.xuid, p.gamertag, p.gamerpic").fetchall()
        media = conn.execute(
            "SELECT mt.map_name, m.id FROM media m JOIN matches mt ON mt.match_id = m.match_id "
            "WHERE m.status = 'approved' AND mt.map_name IS NOT NULL "
            "ORDER BY coalesce(m.captured_at, m.published_at, m.added_at) DESC, m.id DESC"
            ).fetchall()
    return {"games": [tuple(r) for r in games], "trees": [tuple(r) for r in trees],
            "media": [tuple(r) for r in media]}


def media_by_ids(ids):
    """Public gallery items (same dicts as media_items) with these ids, in no special order."""
    if not ids:
        return []
    with connection() as conn:
        rows = conn.execute(_MEDIA_SELECT + " WHERE m.status = 'approved' AND m.id = ANY(%s)",
                            (list(ids),)).fetchall()
    return [dict(zip(_MEDIA_KEYS, r)) for r in rows]


# ==============================
# Halo: MCC (migration 020, mcc.py)
# ==============================
MCC_COLS = ("played_at", "title", "map_id", "category_id", "duration_s", "won", "standing",
            "score", "kills", "deaths", "assists", "headshots", "medals")


def mcc_played_times(xuid):
    """Set of played_at already stored for a member."""
    with connection() as conn:
        return {r[0] for r in conn.execute(
            "SELECT played_at FROM mcc_matches WHERE xuid = %s", (int(xuid),)).fetchall()}


def save_mcc_matches(xuid, rows):
    """Inserts parsed matches (mcc.parse_match); existing ones are left alone. Returns how many."""
    if not rows:
        return 0
    cols = ("xuid",) + MCC_COLS + ("data",)
    sql = (f"INSERT INTO mcc_matches ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           "ON CONFLICT (xuid, played_at) DO NOTHING")
    saved = 0
    with connection() as conn:
        with conn.cursor() as cur:
            for r in rows:
                cur.execute(sql, (int(xuid),) + tuple(r[c] for c in MCC_COLS) + (_jsonb(r["data"]),))
                saved += cur.rowcount
    return saved


def mcc_service_record_age_hours(xuid, now=None):
    """Hours since the member's MCC service record was saved (infinite if never)."""
    with connection() as conn:
        row = conn.execute("SELECT fetched_at FROM mcc_service_records WHERE xuid = %s",
                           (int(xuid),)).fetchone()
    if not row:
        return float("inf")
    now = now or dt.datetime.now(dt.timezone.utc)
    return (now - row[0]).total_seconds() / 3600


def save_mcc_service_record(xuid, data):
    with connection() as conn:
        conn.execute("INSERT INTO mcc_service_records (xuid, data, fetched_at) VALUES (%s, %s, now()) "
                     "ON CONFLICT (xuid) DO UPDATE SET data = EXCLUDED.data, fetched_at = now()",
                     (int(xuid), _jsonb(data)))


def mcc_counts():
    """{gamertag: (matches, newest, oldest)} for the status task."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT p.gamertag, count(*), max(m.played_at), min(m.played_at) FROM mcc_matches m "
            "JOIN players p USING (xuid) GROUP BY p.gamertag ORDER BY lower(p.gamertag)").fetchall()
    return {g: (n, new, old) for g, n, new, old in rows}


MCC_SITE_COLS = ("xuid", "gamertag", "active", "gamerpic") + MCC_COLS


def mcc_rows():
    """Every stored MCC match row with its member (mcc_site.py builds the pages from this),
    oldest first."""
    cols = ", ".join(["p.xuid", "p.gamertag", "p.active", "p.gamerpic"] + [f"m.{c}" for c in MCC_COLS])
    with connection() as conn:
        rows = conn.execute(f"SELECT {cols} FROM mcc_matches m JOIN players p USING (xuid) "
                            "ORDER BY m.played_at, p.xuid").fetchall()
    return [dict(zip(MCC_SITE_COLS, r)) for r in rows]


# ==============================
# Job health (consecutive failures)
# ==============================
def job_failed(job, error):
    """Counts one more consecutive failure of `job`. Returns the new count."""
    with connection() as conn, conn.transaction():
        return conn.execute(
            "INSERT INTO job_health (job, fails, last_error) VALUES (%s, 1, %s) "
            "ON CONFLICT (job) DO UPDATE SET fails = job_health.fails + 1, "
            "last_error = EXCLUDED.last_error, updated_at = now() RETURNING fails",
            (job, (error or "")[:500])).fetchone()[0]


def job_ok(job):
    """Resets the failures of `job` after a good run."""
    with connection() as conn, conn.transaction():
        conn.execute(
            "INSERT INTO job_health (job, fails, last_ok) VALUES (%s, 0, now()) "
            "ON CONFLICT (job) DO UPDATE SET fails = 0, last_ok = now(), last_error = NULL, "
            "updated_at = now()", (job,))
