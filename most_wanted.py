"""
Most Wanted (TreeBot v2.0, Phase 4): the rivals the group keeps running into.

Two kinds:
  - declared: the gamertags written by hand in the Google Sheet "Most Wanted" (they go on the
    Black List, with more detail);
  - earned: anyone with WANTED_MIN_ENCOUNTERS (default 10) encounters in the last WANTED_DAYS
    (default 365) days. These are the bot's suggestions; to declare one, add it to the sheet.

An encounter is a group game (nights.group_games: 2+ members on the same team) with the rival
on another team. The score is the group's record against them (the stats API does not say who
killed whom), plus their stats in those games.

Bounty: 100 cR per encounter + 250 for each game they won - 150 for each game we won, never
below 0 (WANTED_BOUNTY_ENCOUNTER / _THEIR_WIN / _OUR_WIN).

Skill (Dec 2026): average players kept earning posters just by running into us. Per encounter
"carry" = their kills / the average kills of their own team in that game (1.0 = an average
teammate, 2.0 = twice that). Earned rivals need carry >= WANTED_MIN_CARRY (1.3), and the bounty
above is multiplied by their carry, capped to 0.5 .. 2.0 (WANTED_CARRY_MIN_MULT / _MAX_MULT).
Carry >= WANTED_CARRY_TAG (1.75) shows a "Carry" tag. Rivals without kill data count as 1.0.

Label by our win rate against them: <= 35 % "Dominates us", >= 65 % "Our customer",
otherwise "Even rival".

Data: match_rivals (migration 005), filled by ingest.py. refresh() runs after the night
ingestion and the backfills: syncs the sheet into the nemeses table and looks up the gamertag
and gamerpic of the rivals that matter (a match only carries xuids).

    python most_wanted.py --preview          # prints the board (does not post anything)
"""

import argparse
import datetime as dt
import os
import sys
import threading
import time
from collections import Counter

import db

PROFILE_BATCH = 50
POSTERS = 12                 # earned rivals shown as posters; the rest go in a compact list
CACHE_TTL = 600              # the site and wanted! (the data only changes after an ingestion)
SIGHTINGS = 3                # Most Wanted names in the ggs / 6 am recap line
_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def log(msg):
    print(msg, flush=True)


def _num(name, default):
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return float(default)


def config():
    return {"days": _num("WANTED_DAYS", 365),
            "min_encounters": int(_num("WANTED_MIN_ENCOUNTERS", 10)),
            "profile_min": int(_num("WANTED_PROFILE_MIN", 5)),
            "profile_max_age_days": _num("WANTED_PROFILE_MAX_AGE_DAYS", 7),
            "profile_max_per_run": int(_num("WANTED_PROFILE_MAX_PER_RUN", 600)),
            "per_encounter": int(_num("WANTED_BOUNTY_ENCOUNTER", 100)),
            "their_win": int(_num("WANTED_BOUNTY_THEIR_WIN", 250)),
            "our_win": int(_num("WANTED_BOUNTY_OUR_WIN", 150)),
            "min_carry": _num("WANTED_MIN_CARRY", 1.3),
            "carry_min_mult": _num("WANTED_CARRY_MIN_MULT", 0.5),
            "carry_max_mult": _num("WANTED_CARRY_MAX_MULT", 2.0),
            "carry_tag": _num("WANTED_CARRY_TAG", 1.75)}


# ==============================
# Pure helpers (tested without a database)
# ==============================
def bounty(wins, losses, ties, cfg=None):
    """wins = games WE won against them; losses = games they won."""
    cfg = cfg or config()
    enc = wins + losses + ties
    return max(0, cfg["per_encounter"] * enc + cfg["their_win"] * losses - cfg["our_win"] * wins)


def carry_mult(carry, cfg=None):
    """Bounty multiplier from carry (None = no kill data = 1.0)."""
    cfg = cfg or config()
    if carry is None:
        return 1.0
    return min(cfg["carry_max_mult"], max(cfg["carry_min_mult"], carry))


def skilled_bounty(wins, losses, ties, carry, cfg=None):
    """bounty() x carry, rounded to 50 cR."""
    cfg = cfg or config()
    return int(round(bounty(wins, losses, ties, cfg) * carry_mult(carry, cfg) / 50) * 50)


def _carry(t):
    return round(t["carry_sum"] / t["carry_games"], 2) if t.get("carry_games") else None


def label(wins, encounters):
    if not encounters:
        return None
    rate = wins / encounters
    if rate <= 0.35:
        return "dominates"
    if rate >= 0.65:
        return "customer"
    return "even"


LABELS = {"dominates": "Dominates us", "even": "Even rival", "customer": "Our customer"}


def _outcome(o):
    return o if o in ("win", "tie") else "loss"


def encounters(games, rival_rows, members=(), recent_since=None):
    """games: nights.group_games() output; rival_rows: db.rival_rows() of those matches;
    members: xuids that are never rivals. Returns {xuid: aggregate} with
    {encounters, wins, losses, ties, first_seen, last_seen, recent: {...same 4 + encounters},
     them: {games, kills, deaths, assists, damage, score}, us: {player_games, kills, deaths},
     faced: {member gamertag: games}, modes: {mode: [w, l, t]}, maps: {map: [w, l, t]},
     matches: [{match_id, start_time, map, mode, outcome, kills, deaths}] oldest first}."""
    members = {str(x) for x in members}
    by_match = {}
    for r in rival_rows:
        by_match.setdefault(str(r["match_id"]), []).append(r)
    out = {}
    for m, squad, outcome, _mine, _theirs in games:
        team = squad[0]["team_id"]
        res = _outcome(outcome)
        idx = {"win": 0, "loss": 1, "tie": 2}[res]
        when = m.get("start_time")
        team_kills = {}
        for p in list(by_match.get(str(m["match_id"]), [])) + list(m.get("players") or []):
            if p.get("kills") is not None:
                team_kills.setdefault(p.get("team_id"), []).append(p.get("kills") or 0)
        for r in by_match.get(str(m["match_id"]), []):
            x = str(r["xuid"])
            if x in members or r.get("team_id") == team:
                continue
            a = out.get(x)
            if a is None:
                a = out[x] = {"xuid": x, "encounters": 0, "wins": 0, "losses": 0, "ties": 0,
                              "first_seen": when, "last_seen": when,
                              "recent": {"encounters": 0, "wins": 0, "losses": 0, "ties": 0},
                              "them": {"games": 0, "kills": 0, "deaths": 0, "assists": 0,
                                       "damage": 0, "score": 0, "carry_sum": 0.0,
                                       "carry_games": 0},
                              "us": {"player_games": 0, "kills": 0, "deaths": 0},
                              "faced": Counter(), "modes": {}, "maps": {}, "matches": []}
            a["encounters"] += 1
            a[("wins", "losses", "ties")[idx]] += 1
            if when is not None:
                a["first_seen"] = min(a["first_seen"] or when, when)
                a["last_seen"] = max(a["last_seen"] or when, when)
                if recent_since is not None and when >= recent_since:
                    a["recent"]["encounters"] += 1
                    a["recent"][("wins", "losses", "ties")[idx]] += 1
            if r.get("kills") is not None:
                t = a["them"]
                t["games"] += 1
                t["kills"] += r.get("kills") or 0
                t["deaths"] += r.get("deaths") or 0
                t["assists"] += r.get("assists") or 0
                t["damage"] += r.get("damage_dealt") or 0
                t["score"] += r.get("personal_score") or 0
                mates = team_kills.get(r.get("team_id")) or []
                avg = sum(mates) / len(mates) if mates else 0
                if avg:
                    t["carry_sum"] += (r.get("kills") or 0) / avg
                    t["carry_games"] += 1
            for p in squad:
                a["faced"][p["gamertag"]] += 1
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
        a["faced"] = dict(a["faced"].most_common())
    return out


def bounty_history(matches, cfg=None, points=40):
    """Bounty after each encounter, oldest first (at most `points` values, the last one is
    always the current bounty). Uses the same formula, never below 0 at the end."""
    cfg = cfg or config()
    w = l = t = 0
    values = []
    for e in matches:
        if e["outcome"] == "win":
            w += 1
        elif e["outcome"] == "tie":
            t += 1
        else:
            l += 1
        values.append(bounty(w, l, t, cfg))
    if len(values) > points:
        step = len(values) / points
        values = [values[int(i * step)] for i in range(points - 1)] + [values[-1]]
    return values


def _card(a, profile, cfg, nemesis=None):
    """One poster: JSON-friendly."""
    profile = profile or {}
    nemesis = nemesis or {}
    a = a or {"xuid": nemesis.get("xuid"), "encounters": 0, "wins": 0, "losses": 0, "ties": 0,
              "first_seen": None, "last_seen": None,
              "recent": {"encounters": 0, "wins": 0, "losses": 0, "ties": 0},
              "them": {"games": 0, "kills": 0, "deaths": 0, "assists": 0, "damage": 0,
                       "score": 0},
              "us": {"player_games": 0, "kills": 0, "deaths": 0}, "faced": {}, "modes": {},
              "maps": {}, "matches": []}
    t, u = a["them"], a["us"]
    lab = label(a["wins"], a["encounters"])
    carry = _carry(t)
    gamertag = nemesis.get("gamertag") or profile.get("gamertag") or None
    return {
        "xuid": a["xuid"], "gamertag": gamertag, "gamerpic": profile.get("gamerpic"),
        "declared": bool(nemesis), "alias": nemesis.get("alias"), "notes": nemesis.get("notes"),
        "declared_by": nemesis.get("declared_by"), "declared_on": nemesis.get("declared_on"),
        "encounters": a["encounters"], "wins": a["wins"], "losses": a["losses"],
        "ties": a["ties"], "record": f"{a['wins']}-{a['losses']}-{a['ties']}",
        "bounty": skilled_bounty(a["wins"], a["losses"], a["ties"], carry, cfg),
        "base_bounty": bounty(a["wins"], a["losses"], a["ties"], cfg),
        "carry": carry, "carrier": carry is not None and carry >= cfg["carry_tag"],
        "kills_pg": round(t["kills"] / t["games"], 1) if t["games"] else None,
        "label": lab, "label_text": LABELS.get(lab),
        "first_seen": _iso(a["first_seen"]), "last_seen": _iso(a["last_seen"]),
        "recent": a["recent"],
        "them": {**{k: v for k, v in t.items() if k not in ("carry_sum", "carry_games")},
                 "carry": carry,
                 "kd": round(t["kills"] / max(t["deaths"], 1), 2) if t["games"] else None,
                 "kills_pg": round(t["kills"] / t["games"], 1) if t["games"] else None},
        "us": {**u, "kd": round(u["kills"] / max(u["deaths"], 1), 2) if u["player_games"]
               else None},
        "faced": a["faced"], "modes": a["modes"], "maps": a["maps"],
        "history": [int(round(v * carry_mult(carry, cfg) / 50) * 50)
                    for v in bounty_history(a["matches"], cfg)],
        "encounters_list": [{**e, "start_time": _iso(e["start_time"]),
                             "night": _night(e["start_time"])}
                            for e in reversed(a["matches"][-10:])],
    }


def _night(when):
    if when is None:
        return None
    import nights
    return nights.night_of(when).isoformat()


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def build_board(aggs, profiles, nemeses, cfg=None):
    """{"declared": [cards in sheet order], "earned": [cards, highest bounty first]}.
    A declared rival never shows again under earned. An earned rival without a gamertag yet
    (profile not looked up) is left out until the next refresh."""
    cfg = cfg or config()
    declared, taken = [], set()
    for n in nemeses:
        x = n.get("xuid")
        declared.append(_card(aggs.get(x) if x else None, profiles.get(x), cfg, n))
        if x:
            taken.add(x)
    earned = []
    for x, a in aggs.items():
        if x in taken or a["encounters"] < cfg["min_encounters"]:
            continue
        carry = _carry(a["them"])
        if carry is not None and carry < cfg["min_carry"]:
            continue
        p = profiles.get(x) or {}
        if not p.get("gamertag"):
            continue
        earned.append(_card(a, p, cfg))
    earned.sort(key=lambda c: (-c["bounty"], -c["encounters"], c["gamertag"].lower()))
    return {"declared": declared, "earned": earned}


def needs_profile(aggs, profiles, nemesis_xuids, now, cfg=None):
    """Rivals whose gamertag should be looked up now: PROFILE_MIN+ encounters or declared, never
    looked up or older than PROFILE_MAX_AGE_DAYS. Most encounters first, capped per run."""
    cfg = cfg or config()
    stale = now - dt.timedelta(days=cfg["profile_max_age_days"])
    wanted = {x for x, a in aggs.items() if a["encounters"] >= cfg["profile_min"]}
    wanted |= {x for x in nemesis_xuids if x}
    out = [x for x in wanted
           if not (profiles.get(x) or {}).get("profile_at")
           or profiles[x]["profile_at"] < stale]
    out.sort(key=lambda x: -(aggs.get(x) or {}).get("encounters", 0))
    return out[:cfg["profile_max_per_run"]]


# ==============================
# Database
# ==============================
# Most Wanted and Wingmen both read the same year of group games and their rivals, one right
# after the other (ingest.py refreshes both). The read is kept for a couple of minutes so the
# second one reuses it instead of downloading it again from Neon (network transfer).
SHARED_TTL = 120
_shared = {}


def group_games_with_rivals(since, members, clock=time.time):
    """(nights.group_games rows, db.rival_rows of those games) for the games since `since`.
    Only group games leave Postgres (min_squad); a read of the same members from a moment ago
    that started at or before `since` is reused, filtered to `since`."""
    import nights
    key = tuple(sorted(str(x) for x in members))
    hit = _shared.get(key)
    if hit and clock() - hit["at"] < SHARED_TTL and hit["since"] <= since:
        games = [g for g in hit["games"] if g[0]["start_time"] >= since]
        keep = {str(g[0]["match_id"]) for g in games}
        return games, [r for r in hit["rows"] if r["match_id"] in keep]
    games = nights.group_games(db.matches_since(since, members,
                                                min_squad=nights.min_players()))
    rows = db.rival_rows([g[0]["match_id"] for g in games])
    _shared.clear()
    _shared[key] = {"at": clock(), "since": since, "games": games, "rows": rows}
    return games, rows


def compute(now=None, cfg=None):
    """(aggregates, profiles, nemeses) from the database (never asks Halo)."""
    import nights
    cfg = cfg or config()
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=cfg["days"])
    members = db.all_player_xuids()
    games, rows = group_games_with_rivals(since, members)
    aggs = encounters(games, rows, members, recent_since=now - dt.timedelta(days=30))
    nem = db.nemeses()
    return aggs, db.rival_profiles(_profiles_needed(aggs, nem, cfg)), nem


def _profiles_needed(aggs, nem, cfg):
    wanted = {x for x, a in aggs.items() if a["encounters"] >= min(cfg["min_encounters"],
                                                                   cfg["profile_min"])}
    return wanted | {n["xuid"] for n in nem if n["xuid"]}


def board(now=None, cfg=None):
    cfg = cfg or config()
    aggs, profiles, nem = compute(now, cfg)
    return build_board(aggs, profiles, nem, cfg)


async def _lookup_gamertag(client, gamertag):
    from records_updater import api
    try:
        user = await api(client.profile.get_user_by_gamertag, gamertag)
        return str(user.xuid)
    except Exception as e:
        if getattr(e, "status", None) == 404:
            log(f"- Most Wanted: '{gamertag}' was not found in Xbox (HTTP 404)")
        else:
            log(f"- Most Wanted: could not look up '{gamertag}' ({type(e).__name__})")
        return None


async def sync_sheet(client):
    """Sheet "Most Wanted" -> nemeses table, resolving each gamertag to its xuid (stored
    rivals first, then the previous sync, then Xbox). Returns the rows, or None if the sheet
    could not be read (the table is left as it was)."""
    import sheets
    try:
        rows = sheets.get_most_wanted()
    except Exception as e:
        log(f"Most Wanted: could not read the sheet ({type(e).__name__}); kept the last sync")
        return None
    before = {n["gamertag"].lower(): n["xuid"] for n in db.nemeses()}
    for r in rows:
        r["xuid"] = (db.find_rival(r["gamertag"]) or before.get(r["gamertag"].lower())
                     or await _lookup_gamertag(client, r["gamertag"]))
    db.sync_nemeses(rows)
    missing = [r["gamertag"] for r in rows if not r["xuid"]]
    log(f"Most Wanted sheet: {len(rows)} declared"
        + (f", not found: {', '.join(missing)}" if missing else ""))
    return rows


async def refresh_profiles(client, xuids):
    """Looks up gamertag + gamerpic (one request per 50). Returns how many were saved."""
    from records_updater import api
    saved = 0
    for i in range(0, len(xuids), PROFILE_BATCH):
        batch = xuids[i:i + PROFILE_BATCH]
        try:
            users = await api(client.profile.get_users_by_id, batch)
        except Exception as e:
            log(f"  (could not read rival profiles: {type(e).__name__})")
            continue
        found = {}
        for u in users:
            pic = getattr(getattr(u, "gamerpic", None), "medium", "") or ""
            found[str(u.xuid)] = (u.gamertag, pic if pic.startswith("https://") else None)
        saved += db.save_rival_profiles(found)
    return saved


async def refresh(client, members=None, now=None):
    """After the night ingestion and the backfills. Never raises: Most Wanted must not break
    the ingestion."""
    try:
        cfg = config()
        now = now or dt.datetime.now(dt.timezone.utc)
        await sync_sheet(client)
        aggs, profiles, nem = compute(now, cfg)
        todo = needs_profile(aggs, profiles, [n["xuid"] for n in nem], now, cfg)
        saved = await refresh_profiles(client, todo) if todo else 0
        if saved:                                   # new gamertags: read the profiles again
            profiles = db.rival_profiles(_profiles_needed(aggs, nem, cfg))
        save_snapshot(build_board(aggs, profiles, nem, cfg), cfg)
        earned = sum(1 for a in aggs.values() if a["encounters"] >= cfg["min_encounters"])
        log(f"Most Wanted: {len(aggs)} rivals met in group games, {earned} with "
            f"{cfg['min_encounters']}+ encounters, {saved} profiles looked up")
    except Exception as e:
        log(f"Most Wanted refresh failed: {e!r}")
        try:
            import alerts
            alerts.send(f"Most Wanted refresh failed: {type(e).__name__}: {str(e)[:200]}",
                        key="most-wanted")
        except Exception:
            pass


# ==============================
# Site, wanted! and the recap
# ==============================
# The pages read a snapshot that refresh() stores after every night ingestion / backfill
# (site_snapshots, migration 009): building the board means reading a year of group games
# and every rival in them, which took several seconds on Render. Without a snapshot (first
# deploy, migration not applied yet) the board is computed live, as before.
SNAPSHOT_KEY = "most_wanted"
_cache = {}
_lock = threading.Lock()


def _cached(key, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    value = fn()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def clear_cache():
    with _lock:
        _cache.clear()


def public_url():
    return (os.getenv("PUBLIC_URL") or "https://treesinspace.net").rstrip("/")


_POSTER_KEYS = ("xuid", "gamertag", "gamerpic", "declared", "alias", "declared_by",
                "declared_on", "encounters", "wins", "losses", "ties", "record", "bounty",
                "label", "label_text", "last_seen", "carry", "carrier", "kills_pg")


def page_json(b, cfg=None):
    """/most-wanted: posters only (the detail lives on /blacklist)."""
    cfg = cfg or config()
    slim = lambda c: {k: c.get(k) for k in _POSTER_KEYS}
    return {"declared": [slim(c) for c in b["declared"]],
            "posters": [slim(c) for c in b["earned"][:POSTERS]],
            "others": [slim(c) for c in b["earned"][POSTERS:]],
            "earned_total": len(b["earned"]),
            "rules": {"days": int(cfg["days"]), "min_encounters": cfg["min_encounters"],
                      "per_encounter": cfg["per_encounter"], "their_win": cfg["their_win"],
                      "our_win": cfg["our_win"], "min_carry": cfg["min_carry"],
                      "carry_tag": cfg["carry_tag"], "carry_min_mult": cfg["carry_min_mult"],
                      "carry_max_mult": cfg["carry_max_mult"]},
            "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}


def blacklist_json(b, cfg=None):
    """/blacklist: every declared nemesis with the full detail, highest bounty first."""
    cfg = cfg or config()
    cards = sorted(b["declared"], key=lambda c: -c["bounty"])
    for c in cards:
        c["maps_list"] = _split(c["maps"])
        c["modes_list"] = _split(c["modes"])
        c["faced_list"] = [{"gamertag": g, "games": n} for g, n in list(c["faced"].items())[:6]]
    return {"nemeses": cards, "rules": page_json({"declared": [], "earned": []}, cfg)["rules"],
            "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}


def _split(by_name, minimum=2):
    """{name: [w, l, t]} -> rows with at least `minimum` games, most games first."""
    rows = [{"name": k, "wins": v[0], "losses": v[1], "ties": v[2], "games": sum(v)}
            for k, v in by_name.items() if sum(v) >= minimum]
    return sorted(rows, key=lambda r: (-r["games"], r["name"]))[:8]


def snapshot(b, cfg=None):
    """What the site needs, JSON-ready: {"page": ..., "blacklist": ...}."""
    cfg = cfg or config()
    return {"page": page_json(b, cfg), "blacklist": blacklist_json(_copy(b), cfg)}


def save_snapshot(b, cfg=None):
    db.save_snapshot(SNAPSHOT_KEY, snapshot(b, cfg))
    clear_cache()


def _load_snapshot():
    try:
        return db.get_snapshot(SNAPSHOT_KEY)
    except Exception as e:                          # e.g. migration 009 not applied yet
        log(f"Most Wanted snapshot unavailable ({type(e).__name__}); building it live")
        return None


def _live():
    b = _cached("board", board)
    return {"page": page_json(b), "blacklist": blacklist_json(_copy(b))}


def site_data():
    """The stored snapshot, or the board computed live when there is none."""
    return _cached("snapshot", _load_snapshot) or _live()


def _data(kind):
    """(json, http status) for the site. kind: 'page' | 'blacklist'."""
    if not db.enabled():
        return None, 503
    try:
        return site_data()[kind], 200
    except Exception as e:
        log(f"Most Wanted page failed: {e!r}")
        return None, 503


def wanted_board():
    """For wanted!: {"declared", "earned"} with the poster fields (enough for the message)."""
    p = site_data()["page"]
    return {"declared": p["declared"], "earned": p["posters"] + p["others"]}


def _copy(b):
    import copy
    return copy.deepcopy(b)


def page_data():
    return _data("page")


def blacklist_data():
    return _data("blacklist")


def wanted_message(b, top=5):
    """The wanted! answer: top bounties among declared and earned."""
    everyone = sorted(b["declared"] + b["earned"], key=lambda c: (-c["bounty"], -c["encounters"]))
    everyone = [c for c in everyone if c["encounters"]][:top]
    if not everyone:
        return "No outlaws on the board yet 🤠🌴"
    days = int(config()["days"])
    out = [f"🤠 MOST WANTED (last {days} days)"]
    for i, c in enumerate(everyone, 1):
        star = " ⭐" if c["declared"] else ""
        out.append(f"{i}. {c['gamertag']}{star} — {c['bounty']:,} cR · {c['record']} "
                   f"· {c['label_text']}")
    out += ["", "⭐ = on our Black List", f"Full board: {public_url()}/most-wanted"]
    return "\n".join(out)


def sighting_lines(tonight, b, limit=SIGHTINGS):
    """tonight: encounters() of one night. ONE line for the tracked rivals (declared or
    earned) met that night: declared first, then highest bounty, at most `limit` names; the
    rest are counted and linked. [] when none was met."""
    tracked = {c["xuid"]: c for c in b["earned"] + b["declared"] if c.get("xuid")}
    seen = [(tracked[x], a) for x, a in tonight.items() if x in tracked]
    seen.sort(key=lambda ca: (not ca[0]["declared"], -ca[0]["bounty"]))
    if not seen:
        return []
    names = []
    for c, a in seen[:limit]:
        star = " ⭐" if c["declared"] else ""
        names.append(f"{c['gamertag']}{star} ({a['wins']}-{a['losses']}"
                     + (f"-{a['ties']}" if a["ties"] else "") + ")")
    line = "🎯 Most Wanted spotted: " + ", ".join(names)
    if len(seen) > limit:
        line += f" +{len(seen) - limit} more: {public_url()}/most-wanted"
    return [line]


def night_sightings(night_date):
    """The recap's Most Wanted lines for that night. Never raises (returns [])."""
    try:
        import nights
        start, end = nights.window(night_date)
        members = db.all_player_xuids()
        games = nights.group_games(db.matches_since(start, members, until=end))
        if not games:
            return []
        tonight = encounters(games, db.rival_rows([g[0]["match_id"] for g in games]), members)
        if not tonight:
            return []
        return sighting_lines(tonight, board())
    except Exception as e:
        log(f"Most Wanted sightings failed: {e!r}")
        return []


def format_board(b, top=15):
    lines = [f"DECLARED ({len(b['declared'])})"]
    for c in b["declared"]:
        name = c["gamertag"] + (f" \"{c['alias']}\"" if c["alias"] else "")
        found = "" if c["xuid"] else "  [not found in Xbox]"
        lines.append(f"  {name}: {c['record']} in {c['encounters']} encounters, "
                     f"{c['bounty']:,} cR, {c['label_text'] or '-'}{found}")
    lines += ["", f"EARNED ({len(b['earned'])}, showing {min(top, len(b['earned']))})"]
    for i, c in enumerate(b["earned"][:top], 1):
        lines.append(f"  {i:>2}. {c['gamertag']}: {c['record']} in {c['encounters']} "
                     f"encounters, {c['bounty']:,} cR, {c['label_text']}, last seen "
                     f"{(c['last_seen'] or '')[:10]}")
    return "\n".join(lines)


def parse_args(argv):
    p = argparse.ArgumentParser(description="Most Wanted board from the database")
    p.add_argument("--preview", action="store_true", help="print the board")
    p.add_argument("--top", type=int, default=15)
    return p.parse_args(argv)


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    if not db.enabled():
        log("DATABASE_URL is not set: nothing to do.")
        sys.exit(0)
    try:
        log(format_board(board(), args.top))
    finally:
        db.close()
