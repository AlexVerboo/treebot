"""
Read-only probe for the Assault records (Multibomb / Single Bomb).

    python assault_probe.py            # DATABASE_URL must be set

Only SELECTs on the stored matches; never asks Halo. Halo files the 12v12 Multibomb mode as
"Minigame"; this finds how both bomb modes are stored (category, variant, playlist), where they
are played, how many record-eligible games the group has (a win with RECORD_MIN Trees on the
team) and the fastest ones per variant + map.
Output: log lines, a Markdown summary (GITHUB_STEP_SUMMARY when set) and assault_probe.json.
"""

import json
import os
import sys

import db

TZ = "America/Mexico_City"
RECORD_MIN = int(os.getenv("MIN_GROUP_PLAYERS", "5"))
TOP = 5

WHERE = """(m.mode_category IN ('MINIGAME', 'ASSAULT')
            OR m.variant_name ILIKE ANY (ARRAY['%%bomb%%', '%%assault%%', '%%minigame%%'])
            OR m.playlist_name ILIKE ANY (ARRAY['%%bomb%%', '%%assault%%']))"""

BASE = f"""
WITH cand AS (
    SELECT m.* FROM matches m WHERE {WHERE}
), squads AS (
    SELECT mp.match_id, mp.team_id, count(*) AS n FROM match_players mp
    JOIN cand c ON c.match_id = mp.match_id
    GROUP BY mp.match_id, mp.team_id
), grp AS (
    SELECT DISTINCT ON (match_id) match_id, team_id, n FROM squads
    ORDER BY match_id, n DESC, team_id
), sizes AS (
    SELECT c.match_id,
           (SELECT max(k) FROM (
               SELECT count(*) AS k FROM (
                   SELECT team_id FROM match_players WHERE match_id = c.match_id
                   UNION ALL
                   SELECT team_id FROM match_rivals WHERE match_id = c.match_id) x
               GROUP BY team_id) y) AS biggest_team
    FROM cand c
), games AS (
    SELECT c.match_id, c.start_time, c.duration_s, c.map_name, c.mode, c.mode_category,
           c.variant_name, c.playlist_name, c.lifecycle, c.rivals_saved,
           g.team_id, g.n AS trees, t.outcome, t.score AS our_score,
           (SELECT max(o.score) FROM match_teams o
             WHERE o.match_id = c.match_id AND o.team_id <> g.team_id) AS their_score,
           s.biggest_team,
           to_char(c.start_time AT TIME ZONE '{TZ}', 'YYYY-MM-DD HH24:MI') AS local_time
    FROM cand c
    JOIN grp g ON g.match_id = c.match_id
    LEFT JOIN match_teams t ON t.match_id = c.match_id AND t.team_id = g.team_id
    LEFT JOIN sizes s ON s.match_id = c.match_id
)
"""


def rows_as_dicts(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def mmss(seconds):
    if seconds is None:
        return "—"
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


def probe(conn):
    p = {"min": RECORD_MIN, "top": TOP}
    variants = rows_as_dicts(conn.execute(BASE + """
        SELECT mode_category, mode, coalesce(variant_name, '(none)') AS variant,
               coalesce(playlist_name, '(custom)') AS playlist, lifecycle,
               count(*) AS games,
               count(*) FILTER (WHERE trees >= %(min)s) AS games_5plus,
               count(*) FILTER (WHERE trees >= %(min)s AND outcome = 'win') AS wins_5plus,
               max(biggest_team) AS biggest_team,
               min(start_time)::date AS first, max(start_time)::date AS last,
               string_agg(DISTINCT map_name, ', ') AS maps
        FROM games GROUP BY 1, 2, 3, 4, 5 ORDER BY games DESC""", p))
    fastest = rows_as_dicts(conn.execute(BASE + """
        SELECT * FROM (
            SELECT coalesce(variant_name, mode) AS variant, playlist_name, map_name, local_time,
                   duration_s, our_score, their_score, trees, biggest_team, match_id::text AS match_id,
                   row_number() OVER (PARTITION BY coalesce(variant_name, mode), map_name
                                      ORDER BY duration_s) AS rn
            FROM games
            WHERE trees >= %(min)s AND outcome = 'win' AND lifecycle = 'matchmade'
              AND duration_s IS NOT NULL) x
        WHERE rn <= %(top)s ORDER BY variant, map_name, rn""", p))
    nulls = conn.execute("""
        SELECT count(*) FILTER (WHERE variant_name IS NULL), count(*)
        FROM matches WHERE mode_category = 'MINIGAME'""").fetchone()
    cats = rows_as_dicts(conn.execute("""
        SELECT mode_category, count(*) AS games FROM matches GROUP BY 1 ORDER BY 2 DESC"""))
    return {"variants": variants, "fastest": fastest,
            "minigame_without_variant": {"null": nulls[0], "total": nulls[1]},
            "all_categories": cats}


def markdown(rep):
    md = ["# Assault probe (read only)", "",
          f"Record-eligible = win with {RECORD_MIN}+ Trees on the team.", "",
          "## Variants", "",
          "| Category | Mode | Variant | Playlist | Lifecycle | Games | 5+ Trees | Wins 5+ | Biggest team | First | Last | Maps |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in rep["variants"]:
        md.append(f"| {v['mode_category']} | {v['mode']} | {v['variant']} | {v['playlist']} | "
                  f"{v['lifecycle']} | {v['games']} | {v['games_5plus']} | {v['wins_5plus']} | "
                  f"{v['biggest_team']} | {v['first']} | {v['last']} | {v['maps']} |")
    n = rep["minigame_without_variant"]
    md += ["", f"MINIGAME matches without variant_name: {n['null']} of {n['total']}", "",
           f"## Fastest record-eligible wins (top {TOP} per variant + map, matchmade)", "",
           "| Variant | Playlist | Map | When (CDMX) | Time | Score | Trees | Biggest team | Match |",
           "|---|---|---|---|---|---|---|---|---|"]
    for g in rep["fastest"]:
        md.append(f"| {g['variant']} | {g['playlist_name']} | {g['map_name']} | {g['local_time']} | "
                  f"{mmss(g['duration_s'])} | {g['our_score']}-{g['their_score']} | {g['trees']} | "
                  f"{g['biggest_team']} | {g['match_id']} |")
    md += ["", "## All mode categories stored", "",
           ", ".join(f"{c['mode_category']} {c['games']}" for c in rep["all_categories"])]
    return "\n".join(md) + "\n"


def main():
    if not db.enabled():
        print("DATABASE_URL is not set", file=sys.stderr)
        return 1
    with db.connection() as conn:
        rep = probe(conn)
    text = markdown(rep)
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    with open("assault_probe.json", "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
