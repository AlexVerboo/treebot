"""
Objective play: shout-outs for the Trees who played the objective (flag caps, steals, zone
time, ball time, seeds...), not only for the ones who killed the most.

Two things, both pure (tested without a database) and both read match_players.mode_stats, which
ingest.py stores for every member in every match since day 1 (so old nights work too):

  leaders(games)   the "🎯 Objective" block of the ggs / 6 am recap and the night page
                   (nights.summarize() saves it in game_nights.summary["objective"]).
                   One line per stat, only for the modes the group played that night.
                   Average per game OF THAT MODE (3 CTFs out of 12 games are judged on those 3),
                   among the squad members who played at least half of that mode's group games,
                   and only when the best value is above 0.

  mvp(games, ...)  the 🛡️ Objective MVP of the Night awards (awards.py): most objective points
                   per objective game. Points (POINTS below) are a simple, public scale; the
                   personal score of the 👑 MVP already counts objectives, but it is dominated by
                   kills, so this one is for the flag runners and zone sitters.

`games` is nights.group_games() output: [(match, squad, outcome, our score, their score)], where
every squad player may carry "mode_stats" (db.matches_since(..., with_mode_stats=True)).
"""

# Keys of match_players.mode_stats (ingest.MODE_STAT_FIELDS without "_stats") and the
# per-match field names of SPNKr 0.9.4. Times are stored as seconds.
CTF, BALL, ZONES, SEEDS, EXTRACTION = "capture_the_flag", "oddball", "zones", "stockpile", "extraction"

# (block, fields (first one found wins), key, emoji, label, kind)
SPECS = [
    (CTF, ("flag_captures",), "flag_caps", "🚩", "Most flag caps", "count"),
    (CTF, ("flag_steals",), "flag_steals", "🏴", "Most flag steals", "count"),
    (CTF, ("flag_returns",), "flag_returns", "↩️", "Most flag returns", "count"),
    (BALL, ("time_as_skull_carrier",), "ball_time", "☠️", "Most skull time", "time"),
    (ZONES, ("stronghold_captures", "zone_captures"), "zone_caps", "🏰", "Most zone caps", "count"),
    (ZONES, ("stronghold_occupation_time", "total_zone_occupation_time", "zone_occupation_time"),
     "zone_time", "⏱️", "Most zone time", "time"),
    (SEEDS, ("power_seeds_deposited",), "seeds", "🌱", "Most seeds scored", "count"),
    (SEEDS, ("power_seeds_stolen",), "seed_steals", "🥷", "Most seeds stolen", "count"),
    (EXTRACTION, ("successful_extractions",), "extractions", "📡", "Most extractions", "count"),
]

# Objective MVP points: (block, fields, points per unit, unit in seconds for times or None,
# name shown in the highlight, kind)
POINTS = [
    (CTF, ("flag_captures",), 3, None, "caps", "count"),
    (CTF, ("flag_capture_assists",), 1, None, "cap assists", "count"),
    (CTF, ("flag_steals",), 1, None, "steals", "count"),
    (CTF, ("flag_returns",), 1, None, "returns", "count"),
    (CTF, ("flag_carriers_killed",), 1, None, "carrier kills", "count"),
    (CTF, ("time_as_flag_carrier",), 1, 30, "flag time", "time"),
    (BALL, ("time_as_skull_carrier",), 1, 30, "skull time", "time"),
    (BALL, ("skull_carriers_killed",), 1, None, "carrier kills", "count"),
    (ZONES, ("stronghold_captures", "zone_captures"), 2, None, "zone caps", "count"),
    (ZONES, ("stronghold_defensive_kills", "zone_defensive_kills"), 1, None, "zone defenses",
     "count"),
    (ZONES, ("stronghold_occupation_time", "total_zone_occupation_time", "zone_occupation_time"),
     1, 30, "zone time", "time"),
    (SEEDS, ("power_seeds_deposited",), 2, None, "seeds", "count"),
    (SEEDS, ("power_seeds_stolen",), 1, None, "seed steals", "count"),
    (SEEDS, ("power_seed_carriers_killed",), 1, None, "carrier kills", "count"),
    (EXTRACTION, ("successful_extractions",), 3, None, "extractions", "count"),
    (EXTRACTION, ("extraction_initiations_completed",), 1, None, "initiations", "count"),
    (EXTRACTION, ("extraction_conversions_completed",), 1, None, "conversions", "count"),
]
BLOCKS = (CTF, BALL, ZONES, SEEDS, EXTRACTION)


def clock(seconds):
    s = int(round(seconds or 0))
    return f"{s // 60}:{s % 60:02d}"


def _field(block, fields):
    for f in fields:
        v = block.get(f)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def _blocks(player):
    stats = player.get("mode_stats") or {}
    return {b: stats[b] for b in BLOCKS if isinstance(stats.get(b), dict)}


def _need(n):
    """Half of the games (rounded up), at least 1: same rule as the night leaders."""
    return max(1, (n + 1) // 2)


def leaders(games):
    """[{key, emoji, label, gamertag, xuid, value, text, games}] for the modes played that night.
    Never raises on odd data (a missing block just means that player did not play that mode)."""
    per_block = {}          # block -> {"games": n, "players": {xuid: {...}}}
    for _m, squad, _o, _a, _b in games:
        seen = set()
        for p in squad:
            for name, block in _blocks(p).items():
                seen.add(name)
                d = per_block.setdefault(name, {"games": 0, "players": {}})
                t = d["players"].setdefault(p["xuid"], {"gamertag": p["gamertag"],
                                                        "xuid": str(p["xuid"]), "games": 0,
                                                        "blocks": []})
                t["games"] += 1
                t["blocks"].append(block)
        for name in seen:
            per_block[name]["games"] += 1
    out = []
    for block, fields, key, emoji, label, kind in SPECS:
        d = per_block.get(block)
        if not d:
            continue
        need = _need(d["games"])
        best = None
        for t in d["players"].values():
            if t["games"] < need:
                continue
            value = sum(_field(b, fields) for b in t["blocks"]) / t["games"]
            if best is None or value > best[0]:
                best = (value, t)
        if not best or best[0] <= 0:
            continue
        value, t = best
        text = f"{clock(value)}/game" if kind == "time" else f"{value:.1f}/game"
        out.append({"key": key, "emoji": emoji, "label": label, "gamertag": t["gamertag"],
                    "xuid": t["xuid"], "value": round(value, 2), "text": text,
                    "games": t["games"]})
    return out


def points(block_name, block):
    """(objective points, {highlight name: (total, kind)}) of one player in one game."""
    pts, parts = 0.0, {}
    for b, fields, per, unit, name, kind in POINTS:
        if b != block_name:
            continue
        v = _field(block, fields)
        if v <= 0:
            continue
        pts += per * (v / unit if unit else v)
        total, _k = parts.get(name, (0.0, kind))
        parts[name] = (total + v, kind)
    return pts, parts


def mvp(games, min_games=2, exclude=None):
    """The 🛡️ Objective MVP: {gamertag, xuid, games, points_pg, highlights: [str]} or None.
    Needs max(min_games, half the night's objective games) objective games and points > 0.
    `exclude`: the 👑 MVP's xuid, skipped when someone else also qualifies (one award each)."""
    obj_games, totals = 0, {}
    for _m, squad, _o, _a, _b in games:
        counted = False
        for p in squad:
            blocks = _blocks(p)
            if not blocks:
                continue
            counted = True
            t = totals.setdefault(p["xuid"], {"gamertag": p["gamertag"], "games": 0,
                                              "points": 0.0, "parts": {}})
            t["games"] += 1
            for name, block in blocks.items():
                pts, parts = points(name, block)
                t["points"] += pts
                for k, (v, kind) in parts.items():
                    total, _k = t["parts"].get(k, (0.0, kind))
                    t["parts"][k] = (total + v, kind)
        obj_games += counted
    if not obj_games:
        return None
    need = max(min_games, _need(obj_games))
    ranked = sorted(((t["points"] / t["games"], x, t) for x, t in totals.items()
                     if t["games"] >= need and t["points"] > 0),
                    key=lambda c: c[0], reverse=True)
    if not ranked:
        return None
    pick = next((c for c in ranked if c[1] != exclude), None) or ranked[0]
    pg, x, t = pick
    return {"gamertag": t["gamertag"], "xuid": str(x), "games": t["games"],
            "points_pg": round(pg, 1), "highlights": highlights(t["parts"])}


def highlights(parts, top=3):
    """The 3 things that gave the most points, as text: ["7 caps", "4:10 zone time"]."""
    weight = {name: per / (unit or 1) for _b, _f, per, unit, name, _k in POINTS}
    best = sorted(parts.items(), key=lambda kv: kv[1][0] * weight.get(kv[0], 1), reverse=True)
    out = []
    for name, (v, kind) in best[:top]:
        out.append(f"{clock(v)} {name}" if kind == "time" else f"{int(round(v))} {name}")
    return out
