"""
Read-only probe for the Shenanigans page (plan: treebot-plan-shenanigans.md).

    python shenanigans_probe.py            # DATABASE_URL must be set

It only runs SELECTs on the stored matches and never asks Halo. It answers:
  1. Hold the Flag: how long are the group's CTF (One Flag included) and Stockpile games?
     Percentiles, a per-minute histogram and the longest games, to pick the threshold.
  2. Perfect games: group wins where every stored rival of the other team played clearly less
     than the whole game (match_rivals has no present_at_completion yet, so time_played_s is
     the proxy).
  3. 69 Club: group games where the other team finished on exactly 69, per mode category and
     result (to check which Slayer variants show up, losses included).

"Group game" here = a team with 2+ members (GGS_MIN_PLAYERS), the same rule as ggs.
Output: log lines, a Markdown summary (GITHUB_STEP_SUMMARY when set) and
shenanigans_probe.json.
"""

import json
import os
import sys

import db
from nights import min_players

TZ = "America/Mexico_City"
LEFT_RATIO = 0.9          # a rival "left" if he played less than 90 % of the game
TOP = 15

GROUP_CTE = f"""
WITH squads AS (
    SELECT match_id, team_id, count(*) AS n FROM match_players
    GROUP BY match_id, team_id HAVING count(*) >= %(min)s
), grp AS (
    SELECT DISTINCT ON (match_id) match_id, team_id, n FROM squads
    ORDER BY match_id, n DESC, team_id
), games AS (
    SELECT m.match_id, m.start_time, m.duration_s, m.map_name, m.mode, m.mode_category,
           m.rivals_saved, g.team_id, g.n AS trees,
           t.outcome, t.score AS our_score,
           (SELECT max(o.score) FROM match_teams o
             WHERE o.match_id = m.match_id AND o.team_id <> g.team_id) AS their_score,
           to_char(m.start_time AT TIME ZONE '{TZ}', 'YYYY-MM-DD HH24:MI') AS local_time
    FROM matches m
    JOIN grp g ON g.match_id = m.match_id
    LEFT JOIN match_teams t ON t.match_id = m.match_id AND t.team_id = g.team_id
)
"""


def mmss(seconds):
    if seconds is None:
        return "—"
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def rows_as_dicts(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def hold_the_flag(conn, params):
    out = {}
    for cat in ("CTF", "STOCKPILE"):
        p = dict(params, cat=cat)
        stats = rows_as_dicts(conn.execute(GROUP_CTE + """
            SELECT count(*) AS games,
                   percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_s) AS p50,
                   percentile_cont(0.75) WITHIN GROUP (ORDER BY duration_s) AS p75,
                   percentile_cont(0.9)  WITHIN GROUP (ORDER BY duration_s) AS p90,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_s) AS p95,
                   percentile_cont(0.99) WITHIN GROUP (ORDER BY duration_s) AS p99,
                   max(duration_s) AS max, min(start_time AT TIME ZONE 'UTC')::date AS first
            FROM games WHERE mode_category = %(cat)s AND duration_s IS NOT NULL""", p))[0]
        hist = rows_as_dicts(conn.execute(GROUP_CTE + """
            SELECT duration_s / 60 AS minute, count(*) AS games FROM games
            WHERE mode_category = %(cat)s AND duration_s IS NOT NULL
            GROUP BY 1 ORDER BY 1""", p))
        key = ("capture_the_flag", "time_as_flag_carrier") if cat == "CTF" \
            else ("stockpile", "time_as_power_seed_carrier")
        p.update(stat=key[0], field=key[1], top=TOP)
        longest = rows_as_dicts(conn.execute(GROUP_CTE + """
            SELECT g.local_time, g.map_name, g.mode, g.duration_s, g.outcome, g.our_score,
                   g.their_score, g.trees,
                   (SELECT max((mp.mode_stats->%(stat)s->>%(field)s)::numeric)
                      FROM match_players mp WHERE mp.match_id = g.match_id) AS max_hold_s,
                   (SELECT p.gamertag FROM match_players mp JOIN players p ON p.xuid = mp.xuid
                     WHERE mp.match_id = g.match_id
                     ORDER BY (mp.mode_stats->%(stat)s->>%(field)s)::numeric DESC NULLS LAST
                     LIMIT 1) AS held_by
            FROM games g WHERE g.mode_category = %(cat)s AND g.duration_s IS NOT NULL
            ORDER BY g.duration_s DESC LIMIT %(top)s""", p))
        out[cat] = {"stats": stats, "histogram": hist, "longest": longest}
    return out


def perfect_games(conn, params):
    p = dict(params, ratio=LEFT_RATIO)
    base = GROUP_CTE + """
        , opp AS (
            SELECT g.match_id, count(r.xuid) AS rivals,
                   count(r.xuid) FILTER (WHERE r.time_played_s < %(ratio)s * g.duration_s) AS left_early,
                   max(r.time_played_s) AS longest_rival_s
            FROM games g
            LEFT JOIN match_rivals r ON r.match_id = g.match_id AND r.team_id <> g.team_id
            WHERE g.outcome = 'win' AND g.rivals_saved
            GROUP BY g.match_id
        )
    """
    summary = rows_as_dicts(conn.execute(base + """
        SELECT count(*) AS group_wins_with_rivals,
               count(*) FILTER (WHERE o.rivals > 0 AND o.left_early = o.rivals) AS candidates,
               count(*) FILTER (WHERE o.rivals = 0) AS wins_without_stored_rivals
        FROM opp o""", p))[0]
    by_mode = rows_as_dicts(conn.execute(base + """
        SELECT g.mode, count(*) AS candidates FROM opp o JOIN games g USING (match_id)
        WHERE o.rivals > 0 AND o.left_early = o.rivals GROUP BY g.mode ORDER BY 2 DESC""", p))
    rows = rows_as_dicts(conn.execute(base + """
        SELECT g.local_time, g.map_name, g.mode, g.duration_s, g.our_score, g.their_score,
               g.trees, o.rivals, o.longest_rival_s
        FROM opp o JOIN games g USING (match_id)
        WHERE o.rivals > 0 AND o.left_early = o.rivals
        ORDER BY g.start_time DESC LIMIT 40""", p))
    return {"summary": summary, "by_mode": by_mode, "recent": rows}


def sixty_nine(conn, params):
    by_cat = rows_as_dicts(conn.execute(GROUP_CTE + """
        SELECT mode_category, mode, outcome, count(*) AS games FROM games
        WHERE their_score = 69 GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""", params))
    rows = rows_as_dicts(conn.execute(GROUP_CTE + """
        SELECT local_time, map_name, mode, mode_category, outcome, our_score, their_score, trees
        FROM games WHERE their_score = 69 ORDER BY start_time DESC LIMIT 40""", params))
    return {"by_category": by_cat, "recent": rows}


def coverage(conn):
    r = conn.execute("SELECT count(*), min(start_time), max(start_time) FROM matches").fetchone()
    return {"matches": r[0], "from": str(r[1]), "to": str(r[2])}


def markdown(rep):
    md = ["# Shenanigans probe (read only)", "",
          f"Stored matches: {rep['coverage']['matches']} ({rep['coverage']['from'][:10]} → "
          f"{rep['coverage']['to'][:10]}). Group game = 2+ Trees on one team.", ""]
    md += ["## Hold the Flag: game length", ""]
    for cat, d in rep["hold_the_flag"].items():
        s = d["stats"]
        md += [f"### {cat}: {s['games']} group games",
               "", "| p50 | p75 | p90 | p95 | p99 | max |", "|---|---|---|---|---|---|",
               "| " + " | ".join(mmss(s[k]) for k in ("p50", "p75", "p90", "p95", "p99", "max")) + " |",
               "", "Per minute: " + ", ".join(f"{h['minute']}′ {h['games']}" for h in d["histogram"]),
               "", f"Longest {TOP}:", "",
               "| When (CDMX) | Map | Length | Result | Score | Trees | Held longest |",
               "|---|---|---|---|---|---|---|"]
        for g in d["longest"]:
            md.append(f"| {g['local_time']} | {g['map_name']} | {mmss(g['duration_s'])} | "
                      f"{g['outcome']} | {g['our_score']}-{g['their_score']} | {g['trees']} | "
                      f"{g['held_by'] or '—'} {mmss(g['max_hold_s'])} |")
        md.append("")
    pg = rep["perfect_games"]
    s = pg["summary"]
    md += ["## Perfect games (candidates)", "",
           f"Group wins with rivals stored: {s['group_wins_with_rivals']} · candidates (every "
           f"rival of the other team played < {int(LEFT_RATIO * 100)} % of the game): "
           f"**{s['candidates']}** · wins with no rival of the other team stored: "
           f"{s['wins_without_stored_rivals']}", "",
           "By mode: " + (", ".join(f"{m['mode']} {m['candidates']}" for m in pg["by_mode"]) or "—"),
           "", "| When (CDMX) | Map | Mode | Length | Score | Trees | Rivals | Rival who stayed longest |",
           "|---|---|---|---|---|---|---|---|"]
    for g in pg["recent"]:
        md.append(f"| {g['local_time']} | {g['map_name']} | {g['mode']} | {mmss(g['duration_s'])} | "
                  f"{g['our_score']}-{g['their_score']} | {g['trees']} | {g['rivals']} | "
                  f"{mmss(g['longest_rival_s'])} |")
    sn = rep["sixty_nine"]
    md += ["", "## 69 Club (other team on exactly 69, any result)", "",
           "| Category | Mode | Result | Games |", "|---|---|---|---|"]
    md += [f"| {r['mode_category']} | {r['mode']} | {r['outcome']} | {r['games']} |"
           for r in sn["by_category"]]
    md += ["", "| When (CDMX) | Map | Mode | Result | Score | Trees |", "|---|---|---|---|---|---|"]
    md += [f"| {g['local_time']} | {g['map_name']} | {g['mode']} | {g['outcome']} | "
           f"{g['our_score']}-{g['their_score']} | {g['trees']} |" for g in sn["recent"]]
    return "\n".join(md) + "\n"


def main():
    if not db.enabled():
        print("DATABASE_URL is not set", file=sys.stderr)
        return 1
    params = {"min": min_players()}
    with db.connection() as conn:
        rep = {"coverage": coverage(conn),
               "hold_the_flag": hold_the_flag(conn, params),
               "perfect_games": perfect_games(conn, params),
               "sixty_nine": sixty_nine(conn, params)}
    text = markdown(rep)
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    with open("shenanigans_probe.json", "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
