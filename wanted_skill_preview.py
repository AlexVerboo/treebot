"""
Most Wanted skill preview (read only, posts nothing, changes nothing).

Question: the board fills up with average players who just run into us a lot. Which rivals are
actually the ones who kill us? The stats API does not say who killed whom, so per encounter we
use proxies from match_rivals:

  - kills_pg      their kills per encounter
  - kd            their K/D in encounters
  - carry         their kills / the average kills of their own team in that game
                  (1.0 = average for their team, 2.0 = twice what a teammate did). Works the same
                  in 4v4 and in 12v12, unlike a raw "share of the team's kills".
  - share         their kills / all kills of their team (most of those kills are on us)
  - lobby         their kills / the average kills of the whole lobby

Proposed filter (env, to try values): WANTED_SKILL_MIN_KD (1.2) or WANTED_SKILL_MIN_CARRY (1.3).
Proposed bounty: current bounty x carry (capped 0.5 .. 2.0).

    python wanted_skill_preview.py --top 30
"""

import argparse
import datetime as dt
import os
import sys

import db
import most_wanted as mw


def _f(name, default):
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return float(default)


def skill(games, rival_rows, members):
    """{xuid: {games, kills, deaths, carry_sum, share_sum, lobby_sum}} over encounters."""
    members = {str(x) for x in members}
    by_match = {}
    for r in rival_rows:
        by_match.setdefault(str(r["match_id"]), []).append(r)
    out = {}
    for m, squad, _outcome, _mine, _theirs in games:
        our_team = squad[0]["team_id"]
        rows = by_match.get(str(m["match_id"]), [])
        everyone = [r for r in rows if r.get("kills") is not None] + \
                   [p for p in m["players"] if p.get("kills") is not None]
        if not everyone:
            continue
        lobby_avg = sum(p["kills"] or 0 for p in everyone) / len(everyone)
        teams = {}
        for p in everyone:
            teams.setdefault(p.get("team_id"), []).append(p["kills"] or 0)
        for r in rows:
            x = str(r["xuid"])
            if x in members or r.get("team_id") == our_team or r.get("kills") is None:
                continue
            mates = teams.get(r.get("team_id")) or [r["kills"] or 0]
            team_total = sum(mates)
            team_avg = team_total / len(mates)
            k = r["kills"] or 0
            s = out.setdefault(x, {"games": 0, "kills": 0, "deaths": 0, "carry_sum": 0.0,
                                   "share_sum": 0.0, "lobby_sum": 0.0, "team_size_sum": 0})
            s["games"] += 1
            s["kills"] += k
            s["deaths"] += r.get("deaths") or 0
            s["carry_sum"] += (k / team_avg) if team_avg else 1.0
            s["share_sum"] += (k / team_total) if team_total else 0.0
            s["lobby_sum"] += (k / lobby_avg) if lobby_avg else 1.0
            s["team_size_sum"] += len(mates)
    for s in out.values():
        g = s["games"] or 1
        s["kills_pg"] = round(s["kills"] / g, 1)
        s["kd"] = round(s["kills"] / max(s["deaths"], 1), 2)
        s["carry"] = round(s["carry_sum"] / g, 2)
        s["share"] = round(100 * s["share_sum"] / g)
        s["lobby"] = round(s["lobby_sum"] / g, 2)
        s["team_size"] = round(s["team_size_sum"] / g, 1)
    return out


def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--top", type=int, default=30)
    args = p.parse_args(argv)
    if not db.enabled():
        print("DATABASE_URL is not set: nothing to do.")
        return
    import nights
    cfg = mw.config()
    min_kd = _f("WANTED_SKILL_MIN_KD", 1.2)
    min_carry = _f("WANTED_SKILL_MIN_CARRY", 1.3)
    now = dt.datetime.now(dt.timezone.utc)
    members = db.all_player_xuids()
    games = nights.group_games(db.matches_since(now - dt.timedelta(days=cfg["days"]), members))
    rows = db.rival_rows([g[0]["match_id"] for g in games])
    aggs = mw.encounters(games, rows, members)
    sk = skill(games, rows, members)
    nem = db.nemeses()
    profiles = db.rival_profiles(mw._profiles_needed(aggs, nem, cfg))
    b = mw.build_board(aggs, profiles, nem, cfg)

    def enrich(c):
        s = sk.get(c["xuid"] or "", {})
        carry = s.get("carry") or 1.0
        passes = (s.get("kd") or 0) >= min_kd or carry >= min_carry
        return {**c, **{k: s.get(k) for k in ("kills_pg", "kd", "carry", "share", "lobby",
                                               "team_size")},
                "passes": passes,
                "new_bounty": int(round(c["bounty"] * min(2.0, max(0.5, carry)) / 50) * 50)}

    declared = [enrich(c) for c in b["declared"]]
    earned = [enrich(c) for c in b["earned"]]
    hdr = (f"{'#':>3} {'gamertag':<20} {'rec':>8} {'enc':>4} {'bounty':>7} {'kills/g':>7} "
           f"{'K/D':>5} {'carry':>5} {'share':>5} {'lobby':>5} {'team':>4} {'new cR':>7}  pass")

    def line(i, c):
        return (f"{i:>3} {(c['gamertag'] or '?')[:20]:<20} {c['record']:>8} {c['encounters']:>4} "
                f"{c['bounty']:>7,} {c['kills_pg'] if c['kills_pg'] is not None else '-':>7} "
                f"{c['kd'] if c['kd'] is not None else '-':>5} "
                f"{c['carry'] if c['carry'] is not None else '-':>5} "
                f"{(str(c['share']) + '%') if c['share'] is not None else '-':>5} "
                f"{c['lobby'] if c['lobby'] is not None else '-':>5} "
                f"{c['team_size'] if c['team_size'] is not None else '-':>4} "
                f"{c['new_bounty']:>7,}  {'YES' if c['passes'] else 'no'}")

    print(f"Rules: {cfg['min_encounters']}+ encounters in {int(cfg['days'])} days; "
          f"skill filter K/D >= {min_kd} or carry >= {min_carry}")
    print(f"Group games: {len(games)}  earned rivals: {len(earned)}  "
          f"pass skill filter: {sum(c['passes'] for c in earned)}\n")
    print("DECLARED")
    print(hdr)
    for i, c in enumerate(declared, 1):
        print(line(i, c))
    print(f"\nCURRENT ORDER (bounty), top {args.top}")
    print(hdr)
    for i, c in enumerate(earned[:args.top], 1):
        print(line(i, c))
    kept = sorted([c for c in earned if c["passes"]],
                  key=lambda c: (-c["new_bounty"], -c["encounters"]))
    print(f"\nPROPOSED ORDER (skill filter + bounty x carry), top {args.top}")
    print(hdr)
    for i, c in enumerate(kept[:args.top], 1):
        print(line(i, c))
    dropped = [c for c in earned[:12] if not c["passes"]]
    print("\nCurrent posters that the filter would drop: "
          + (", ".join(c["gamertag"] for c in dropped) or "none"))
    by_carry = sorted([c for c in earned if c["carry"] is not None],
                      key=lambda c: -c["carry"])[:10]
    print("\nTop 10 by carry: " + ", ".join(f"{c['gamertag']} ({c['carry']})" for c in by_carry))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    finally:
        if db.enabled():
            db.close()
