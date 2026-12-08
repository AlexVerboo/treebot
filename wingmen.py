"""
Wingmen (TreeBot v2.0, Phase 4): the opposite of Most Wanted. Non-members who keep playing on
the group's side, and how the group does with them.

A game together is a group game (nights.group_games: 2+ members on the same team) with the
player on THAT team. Data: match_rivals (migration 005) already stores every non-member of a
fetched match with its team_id, so nothing new is asked from Halo for the games.

Three lists, one page (/wingmen, a tab next to Most Wanted and Black List):
  - honorary: the gamertags written by hand in the Google Sheet "Honorary Trees" (sheet order),
    with the full comparison: our record with them vs. the group's record overall, their K/D
    vs. the Trees' K/D in those games, maps, modes, who they play with most, last games;
  - frequent: anyone with WINGMEN_MIN_GAMES (default 10) games together in the last
    WANTED_DAYS (default 365) days who is not honorary (the bot's suggestions);
  - graduated: honoraries who became members (their xuid is in players). They leave the other
    lists on their own and link to their player page.

refresh() runs after Most Wanted's (night ingestion and backfills): syncs the sheet into the
honoraries table and looks up the gamertag and gamerpic of the wingmen that matter.

    python wingmen.py --preview          # prints the lists (does not post anything)
"""

import argparse
import datetime as dt
import sys
from collections import Counter

import db
import most_wanted as mw

CARDS = 12                   # frequent wingmen shown as cards; the rest go in a compact list
_EPOCH = mw._EPOCH
log = mw.log


def config():
    return {"days": mw._num("WANTED_DAYS", 365),
            "min_games": int(mw._num("WINGMEN_MIN_GAMES", 10)),
            "profile_min": int(mw._num("WANTED_PROFILE_MIN", 5)),
            "profile_max_age_days": mw._num("WANTED_PROFILE_MAX_AGE_DAYS", 7),
            "profile_max_per_run": int(mw._num("WANTED_PROFILE_MAX_PER_RUN", 600))}


# ==============================
# Pure helpers (tested without a database)
# ==============================
def _empty(xuid, when=None):
    return {"xuid": xuid, "games": 0, "wins": 0, "losses": 0, "ties": 0,
            "first_seen": when, "last_seen": when,
            "recent": {"games": 0, "wins": 0, "losses": 0, "ties": 0},
            "them": {"games": 0, "kills": 0, "deaths": 0, "assists": 0, "damage": 0,
                     "score": 0},
            "us": {"player_games": 0, "kills": 0, "deaths": 0},
            "with": Counter(), "modes": {}, "maps": {}, "matches": []}


def together(games, rival_rows, members=(), recent_since=None):
    """games: nights.group_games() output; rival_rows: db.rival_rows() of those matches;
    members: xuids that are never wingmen. Returns {xuid: aggregate} with
    {games, wins, losses, ties (the group's results with them), first_seen, last_seen,
     recent: {...}, them: {games, kills, deaths, assists, damage, score},
     us: {player_games, kills, deaths} (the Trees in those games),
     with: {member gamertag: games}, modes/maps: {name: [w, l, t]},
     matches: [{match_id, start_time, map, mode, outcome, kills, deaths}] oldest first}."""
    members = {str(x) for x in members}
    by_match = {}
    for r in rival_rows:
        by_match.setdefault(str(r["match_id"]), []).append(r)
    out = {}
    for m, squad, outcome, _mine, _theirs in games:
        team = squad[0]["team_id"]
        res = mw._outcome(outcome)
        idx = {"win": 0, "loss": 1, "tie": 2}[res]
        key = ("wins", "losses", "ties")[idx]
        when = m.get("start_time")
        for r in by_match.get(str(m["match_id"]), []):
            x = str(r["xuid"])
            if x in members or r.get("team_id") != team:
                continue
            a = out.get(x)
            if a is None:
                a = out[x] = _empty(x, when)
            a["games"] += 1
            a[key] += 1
            if when is not None:
                a["first_seen"] = min(a["first_seen"] or when, when)
                a["last_seen"] = max(a["last_seen"] or when, when)
                if recent_since is not None and when >= recent_since:
                    a["recent"]["games"] += 1
                    a["recent"][key] += 1
            if r.get("kills") is not None:
                t = a["them"]
                t["games"] += 1
                t["kills"] += r.get("kills") or 0
                t["deaths"] += r.get("deaths") or 0
                t["assists"] += r.get("assists") or 0
                t["damage"] += r.get("damage_dealt") or 0
                t["score"] += r.get("personal_score") or 0
            for p in squad:
                a["with"][p["gamertag"]] += 1
                if p.get("kills") is not None:
                    a["us"]["player_games"] += 1
                    a["us"]["kills"] += p.get("kills") or 0
                    a["us"]["deaths"] += p.get("deaths") or 0
            a["modes"].setdefault(m.get("mode") or "?", [0, 0, 0])[idx] += 1
            a["maps"].setdefault(m.get("map") or "?", [0, 0, 0])[idx] += 1
            a["matches"].append({"match_id": str(m["match_id"]), "start_time": when,
                                 "map": m.get("map") or "?", "mode": m.get("mode") or "?",
                                 "outcome": res, "kills": r.get("kills"),
                                 "deaths": r.get("deaths")})
    for a in out.values():
        a["matches"].sort(key=lambda e: e["start_time"] or _EPOCH)
        a["with"] = dict(a["with"].most_common())
    return out


def baseline(games):
    """The group overall in the same period, to compare each wingman against:
    {games, wins, losses, ties, win_pct, kd} (kd = the Trees' K/D in every group game)."""
    w = l = t = kills = deaths = 0
    for _m, squad, outcome, _mine, _theirs in games:
        res = mw._outcome(outcome)
        w += res == "win"
        l += res == "loss"
        t += res == "tie"
        for p in squad:
            kills += p.get("kills") or 0
            deaths += p.get("deaths") or 0
    n = w + l + t
    return {"games": n, "wins": w, "losses": l, "ties": t,
            "win_pct": round(100 * w / n) if n else None,
            "kd": round(kills / max(deaths, 1), 2) if n else None}


def _pct(wins, games):
    return round(100 * wins / games) if games else None


def _card(a, profile, honorary=None, base=None):
    """One wingman: JSON-friendly."""
    profile = profile or {}
    honorary = honorary or {}
    a = a or _empty(honorary.get("xuid"))
    t, u = a["them"], a["us"]
    win_pct = _pct(a["wins"], a["games"])
    base_pct = (base or {}).get("win_pct")
    return {
        "xuid": a["xuid"],
        "gamertag": honorary.get("gamertag") or profile.get("gamertag") or None,
        "gamerpic": profile.get("gamerpic"),
        "honorary": bool(honorary), "alias": honorary.get("alias"),
        "notes": honorary.get("notes"), "nominated_by": honorary.get("nominated_by"),
        "nominated_on": honorary.get("nominated_on"),
        "games": a["games"], "wins": a["wins"], "losses": a["losses"], "ties": a["ties"],
        "record": f"{a['wins']}-{a['losses']}-{a['ties']}", "win_pct": win_pct,
        "lift": (win_pct - base_pct) if win_pct is not None and base_pct is not None else None,
        "first_seen": mw._iso(a["first_seen"]), "last_seen": mw._iso(a["last_seen"]),
        "recent": a["recent"],
        "them": {**t, "kd": round(t["kills"] / max(t["deaths"], 1), 2) if t["games"] else None,
                 "kills_pg": round(t["kills"] / t["games"], 1) if t["games"] else None,
                 "score_pg": round(t["score"] / t["games"]) if t["games"] else None},
        "us": {**u, "kd": round(u["kills"] / max(u["deaths"], 1), 2) if u["player_games"]
               else None},
        "with": a["with"], "modes": a["modes"], "maps": a["maps"], "matches": a["matches"],
    }


def build(aggs, profiles, honoraries, members, cfg=None, base=None):
    """{"honorary": [cards in sheet order], "frequent": [cards, most games first],
    "graduated": [{gamertag, member_gamertag, nominated_by, nominated_on, games}]}.
    members: {xuid: gamertag} of the active members. An honorary who is a member now goes to
    graduated only; one not found in Xbox (xuid None) stays honorary with 0 games."""
    cfg = cfg or config()
    honorary, graduated, taken = [], [], set()
    for h in honoraries:
        x = h.get("xuid")
        if x:
            taken.add(x)
        if x and x in members:
            graduated.append({"gamertag": h["gamertag"], "member_gamertag": members[x],
                              "alias": h.get("alias"), "nominated_by": h.get("nominated_by"),
                              "nominated_on": h.get("nominated_on")})
            continue
        honorary.append(_card(aggs.get(x) if x else None, profiles.get(x), h, base))
    frequent = []
    for x, a in aggs.items():
        if x in taken or x in members or a["games"] < cfg["min_games"]:
            continue
        p = profiles.get(x) or {}
        if not p.get("gamertag"):
            continue                       # profile not looked up yet: next refresh
        frequent.append(_card(a, p, None, base))
    frequent.sort(key=lambda c: (-c["games"], -(c["win_pct"] or 0), c["gamertag"].lower()))
    return {"honorary": honorary, "frequent": frequent, "graduated": graduated}


def needs_profile(aggs, profiles, honorary_xuids, now, cfg=None):
    """Wingmen whose gamertag should be looked up now (same rules as Most Wanted)."""
    cfg = cfg or config()
    stale = now - dt.timedelta(days=cfg["profile_max_age_days"])
    wanted = {x for x, a in aggs.items() if a["games"] >= cfg["profile_min"]}
    wanted |= {x for x in honorary_xuids if x}
    out = [x for x in wanted
           if not (profiles.get(x) or {}).get("profile_at")
           or profiles[x]["profile_at"] < stale]
    out.sort(key=lambda x: -(aggs.get(x) or {}).get("games", 0))
    return out[:cfg["profile_max_per_run"]]


# ==============================
# Database
# ==============================
def compute(now=None, cfg=None):
    """(aggregates, profiles, honoraries, baseline) from the database (never asks Halo)."""
    import nights
    cfg = cfg or config()
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=cfg["days"])
    members = db.all_player_xuids()
    games = nights.group_games(db.matches_since(since, members))
    rows = db.rival_rows([g[0]["match_id"] for g in games])
    aggs = together(games, rows, members, recent_since=now - dt.timedelta(days=30))
    hon = db.honoraries()
    wanted = {x for x, a in aggs.items() if a["games"] >= min(cfg["min_games"],
                                                              cfg["profile_min"])}
    wanted |= {h["xuid"] for h in hon if h["xuid"]}
    return aggs, db.rival_profiles(wanted), hon, baseline(games)


def lists(now=None, cfg=None):
    cfg = cfg or config()
    aggs, profiles, hon, base = compute(now, cfg)
    out = build(aggs, profiles, hon, db.active_members(), cfg, base)
    out["baseline"] = base
    return out


async def sync_sheet(client):
    """Sheet "Honorary Trees" -> honoraries table. Each gamertag is resolved to its xuid:
    stored wingmen/rivals first, then members (so a graduated honorary is recognized), then
    the previous sync, then Xbox. Returns the rows, or None if the sheet could not be read."""
    import sheets
    try:
        rows = sheets.get_honorary_trees()
    except Exception as e:
        log(f"Wingmen: could not read the sheet ({type(e).__name__}); kept the last sync")
        return None
    before = {h["gamertag"].lower(): h["xuid"] for h in db.honoraries()}
    for r in rows:
        member = db.find_player(r["gamertag"])
        r["xuid"] = (db.find_rival(r["gamertag"]) or (member[0] if member else None)
                     or before.get(r["gamertag"].lower())
                     or await mw._lookup_gamertag(client, r["gamertag"]))
    db.sync_honoraries(rows)
    missing = [r["gamertag"] for r in rows if not r["xuid"]]
    log(f"Honorary Trees sheet: {len(rows)} named"
        + (f", not found: {', '.join(missing)}" if missing else ""))
    return rows


async def refresh(client, now=None):
    """After Most Wanted's refresh. Never raises: Wingmen must not break the ingestion."""
    try:
        cfg = config()
        now = now or dt.datetime.now(dt.timezone.utc)
        await sync_sheet(client)
        aggs, profiles, hon, base = compute(now, cfg)
        todo = needs_profile(aggs, profiles, [h["xuid"] for h in hon], now, cfg)
        saved = await mw.refresh_profiles(client, todo) if todo else 0
        if saved:                                   # new gamertags: read the profiles again
            profiles = db.rival_profiles(set(profiles) | set(todo))
        save_snapshot(aggs, profiles, hon, base, cfg)
        frequent = sum(1 for a in aggs.values() if a["games"] >= cfg["min_games"])
        log(f"Wingmen: {len(aggs)} non-members played on our side, {frequent} with "
            f"{cfg['min_games']}+ games, {saved} profiles looked up")
    except Exception as e:
        log(f"Wingmen refresh failed: {e!r}")
        try:
            import alerts
            alerts.send(f"Wingmen refresh failed: {type(e).__name__}: {str(e)[:200]}",
                        key="wingmen")
        except Exception:
            pass


# ==============================
# Site
# ==============================
_CARD_KEYS = ("xuid", "gamertag", "gamerpic", "games", "wins", "losses", "ties", "record",
              "win_pct", "lift", "last_seen")


def page_json(lst, cfg=None):
    """/wingmen: every honorary with the full comparison, the frequent ones (cards + compact
    list) and the graduated."""
    import time
    cfg = cfg or config()
    honorary = []
    for c in lst["honorary"]:
        c = dict(c)
        c["maps_list"] = mw._split(c.pop("maps"))
        c["modes_list"] = mw._split(c.pop("modes"))
        c["with_list"] = [{"gamertag": g, "games": n} for g, n in list(c.pop("with").items())[:6]]
        c["games_list"] = [{**e, "start_time": mw._iso(e["start_time"]),
                            "night": mw._night(e["start_time"])}
                           for e in reversed(c.pop("matches")[-10:])]
        honorary.append(c)
    slim = lambda c: {**{k: c.get(k) for k in _CARD_KEYS},
                      "kd": c["them"]["kd"],
                      "top_with": next(iter(c["with"]), None)}
    return {"honorary": honorary,
            "cards": [slim(c) for c in lst["frequent"][:CARDS]],
            "others": [slim(c) for c in lst["frequent"][CARDS:]],
            "frequent_total": len(lst["frequent"]),
            "graduated": lst["graduated"], "baseline": lst.get("baseline"),
            "rules": {"days": int(cfg["days"]), "min_games": cfg["min_games"]},
            "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}


# The page reads a snapshot that refresh() stores after every night ingestion (site_snapshots,
# like Most Wanted): building it live reads a year of group games and every rival in them from
# Neon, which on a visited page added up to a lot of network transfer. Without a snapshot
# (first deploy) the page is computed live, as before.
SNAPSHOT_KEY = "wingmen"


def save_snapshot(aggs, profiles, hon, base, cfg=None):
    """Stores the page JSON (never raises: the refresh must go on)."""
    import json
    try:
        out = build(aggs, profiles, hon, db.active_members(), cfg, base)
        out["baseline"] = base
        payload = json.loads(json.dumps(page_json(out, cfg), default=str))
        db.save_snapshot(SNAPSHOT_KEY, payload)
        mw.clear_cache()
    except Exception as e:
        log(f"Wingmen snapshot not saved: {e!r}")


def _load_snapshot():
    try:
        return db.get_snapshot(SNAPSHOT_KEY)
    except Exception as e:
        log(f"Wingmen snapshot unavailable ({type(e).__name__}); building it live")
        return None


def page_data():
    """(json, http status) for /wingmen and /api/wingmen."""
    if not db.enabled():
        return None, 503
    try:
        snap = mw._cached("wingmen-snapshot", _load_snapshot)
        if snap:
            return snap, 200
        return page_json(mw._cached("wingmen", lists)), 200
    except Exception as e:
        log(f"Wingmen page failed: {e!r}")
        return None, 503


def format_lists(lst, top=15):
    base = lst.get("baseline") or {}
    lines = [f"GROUP OVERALL: {base.get('wins', 0)}-{base.get('losses', 0)}-{base.get('ties', 0)}"
             f" ({base.get('win_pct')} % won), Trees K/D {base.get('kd')}", "",
             f"HONORARY ({len(lst['honorary'])})"]
    for c in lst["honorary"]:
        found = "" if c["xuid"] else "  [not found in Xbox]"
        lines.append(f"  {c['gamertag']}: {c['record']} in {c['games']} games "
                     f"({c['win_pct']} %), K/D {c['them']['kd']}{found}")
    lines += ["", f"GRADUATED ({len(lst['graduated'])})"]
    lines += [f"  {g['gamertag']} -> member {g['member_gamertag']}" for g in lst["graduated"]]
    lines += ["", f"FREQUENT ({len(lst['frequent'])}, showing {min(top, len(lst['frequent']))})"]
    for i, c in enumerate(lst["frequent"][:top], 1):
        lines.append(f"  {i:>2}. {c['gamertag']}: {c['record']} in {c['games']} games "
                     f"({c['win_pct']} %), K/D {c['them']['kd']}, last seen "
                     f"{(c['last_seen'] or '')[:10]}")
    return "\n".join(lines)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Wingmen lists from the database")
    p.add_argument("--preview", action="store_true", help="print the lists")
    p.add_argument("--top", type=int, default=15)
    args = p.parse_args(sys.argv[1:])
    if not db.enabled():
        log("DATABASE_URL is not set: nothing to do.")
        sys.exit(0)
    try:
        log(format_lists(lists(), args.top))
    finally:
        db.close()
