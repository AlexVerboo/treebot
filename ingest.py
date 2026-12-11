"""
Saves the members' new matches into Postgres (TreeBot v2.0).

    python ingest.py                          # last INGEST_HOURS hours for every member
    python ingest.py --source night           # same, labeled in ingest_runs
    python ingest.py --gamertag "X" --days 90 # backfill one member (Add member workflow)
    python ingest.py --days 60                # backfill everyone

How it avoids asking Halo twice for the same match:
  1. For each member, read the match history (cheap: 25 matches per call) back to the
     lookback limit. This gives "member X played match M".
  2. Ask the DB which (match, member) rows already exist.
  3. Only matches with a missing row are requested with get_match_stats (the expensive
     call). For an old member a stored match always has their row, so it is skipped.
     For a NEW member, matches that the group already stored are fetched once more to add
     only their row; every other row is left as it was (ON CONFLICT DO NOTHING).
  4. Each match (match + teams + member rows) is saved in one transaction.

New members are easy: anyone who appears in the Sheets members list for the first time (or
comes back) automatically gets INGEST_NEW_MEMBER_DAYS of history on the next run. The
"Add member" workflow also runs a backfill right away.

Rivals (Most Wanted, Phase 4): every fetched match also stores its other human players
(match_rivals) and is marked rivals_saved. Matches stored before that have no rivals yet:

    python ingest.py --rivals --days 365 --max-pages 200

only looks at the matches where 2+ members appear in the histories (group game candidates)
and fetches those that are missing or have no rivals yet. Solo matches are not fetched, so
past the normal 90 days only group games are stored. --limit N stops after N fetches; a
second run carries on where it stopped (idempotent). The night run and the backfills also
sync the "Most Wanted" sheet and look up the rivals' gamertags (most_wanted.refresh).

Every run also refreshes the members' Xbox gamerpics (players.gamerpic) for the Members
page: one profile request per 50 members. If it fails the ingestion carries on.

Environment: DATABASE_URL plus the same Halo / Google variables as records_updater.py.
  INGEST_HOURS            (optional, default 48) normal lookback
  INGEST_NEW_MEMBER_DAYS  (optional, default 30) lookback for new / returning members
  INGEST_MAX_PAGES        (optional, default 40) history pages per member, 25 matches each
Requires Python 3.11+ (SPNKr).
"""

import argparse
import asyncio
import datetime as dt
import os
import re
import sys

import db
from records_updater import MODE_NAMES, api, assault_mode, clean_map_name, log, short_err

HOURS = float(os.getenv("INGEST_HOURS", "48"))
NEW_MEMBER_DAYS = float(os.getenv("INGEST_NEW_MEMBER_DAYS", "30"))
MAX_PAGES = int(os.getenv("INGEST_MAX_PAGES", "40"))
PAGE = 25
GAMERPIC_BATCH = 50
RANKED = re.compile(r"\s*-\s*ranked\b.*$", re.I)


# ==============================
# Pure helpers (tested without Halo or a database)
# ==============================

def _key(gt):
    """Gamertag match like the sheet: no spaces, any case ("cam 608" == "cam608")."""
    return (gt or "").lower().replace(" ", "")

def xuid_of(player_id):
    return str(player_id).strip("xuid()")


def _name(enum_value):
    return enum_value.name.lower() if enum_value is not None else None


def _secs(td):
    return round(td.total_seconds()) if td is not None else None


def mode_name(category):
    """Same display name the GGs recap always used."""
    cat = category.name if hasattr(category, "name") else str(category)
    return (MODE_NAMES.get(cat) or MODE_NAMES.get("MULTIPLAYER_" + cat)
            or cat.replace("MULTIPLAYER_", "").replace("_", " ").title())


def stored_mode(category, variant="", playlist=""):
    """Display mode; Assault games (filed by Halo as "Minigame") get their real name."""
    cat = category.name if hasattr(category, "name") else str(category)
    if cat.endswith("MINIGAME"):
        return assault_mode(variant, playlist) or mode_name(category)
    return mode_name(category)


def _plain(value):
    """Pydantic model / dict -> JSON-friendly dict (timedeltas as seconds)."""
    if hasattr(value, "model_dump"):
        value = value.model_dump()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dt.timedelta):
        return round(value.total_seconds(), 1)
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if hasattr(value, "name") and hasattr(value, "value"):      # enums
        return value.name
    if hasattr(value, "hex") and not isinstance(value, (int, float, str)):  # UUID
        return str(value)
    return value


MODE_STAT_FIELDS = ("capture_the_flag_stats", "oddball_stats", "zones_stats", "stockpile_stats",
                    "elimination_stats", "extraction_stats", "infection_stats", "bomb_stats")


def match_row(stats, map_raw="", playlist_raw="", variant_raw=""):
    info = stats.match_info
    ranked = "ranked" in (map_raw or "").lower()   # same rule as the v1 GGs recap
    return {
        "match_id": str(stats.match_id),
        "start_time": info.start_time,
        "end_time": info.end_time,
        "duration_s": _secs(info.duration),
        "map_asset_id": info.map_variant.asset_id if info.map_variant else None,
        "map_version_id": info.map_variant.version_id if info.map_variant else None,
        "map_name": clean_map_name(RANKED.sub("", map_raw or "")) or None,
        "mode": stored_mode(info.game_variant_category, variant_raw, playlist_raw),
        "mode_category": getattr(info.game_variant_category, "name", None),
        "playlist_id": info.playlist.asset_id if info.playlist else None,
        "playlist_name": playlist_raw or None,
        "lifecycle": _name(info.lifecycle_mode),
        "is_ranked": ranked,
        "season_id": getattr(info, "season_id", None),
        "variant_name": (variant_raw or "").strip() or None,
    }


def team_rows(stats):
    return [{"match_id": str(stats.match_id), "team_id": t.team_id, "outcome": _name(t.outcome),
             "rank": t.rank, "score": t.stats.core_stats.score} for t in stats.teams]


def player_rows(stats, members):
    """Rows for the members (and only the members) who played this match."""
    rows = []
    for p in stats.players:
        x = xuid_of(p.player_id)
        if x not in members:
            continue
        team_stats = p.player_team_stats[0].stats if p.player_team_stats else None
        c = team_stats.core_stats if team_stats else None
        part = p.participation_info
        mode_stats = {}
        for field in MODE_STAT_FIELDS:
            value = getattr(team_stats, field, None) if team_stats else None
            if value is not None:
                mode_stats[field.replace("_stats", "")] = _plain(value)
        row = {
            "match_id": str(stats.match_id), "xuid": x,
            "start_time": stats.match_info.start_time,
            "team_id": p.last_team_id, "outcome": _name(p.outcome), "rank": p.rank,
            "time_played_s": _secs(part.time_played) if part else None,
            "joined_in_progress": part.joined_in_progress if part else None,
            "present_at_completion": part.present_at_completion if part else None,
            "mode_stats": mode_stats or None,
            "medals": {str(m.name_id): m.count for m in c.medals} if c else None,
        }
        if c:
            for k in ("kills", "deaths", "assists", "damage_dealt", "damage_taken", "shots_fired",
                      "shots_hit", "score", "personal_score", "headshot_kills", "melee_kills",
                      "grenade_kills", "power_weapon_kills", "callout_assists",
                      "max_killing_spree", "driver_assists", "vehicle_destroys", "hijacks"):
                row[k] = getattr(c, k, None)
            row["accuracy"] = round(c.accuracy, 2) if c.accuracy is not None else None
        rows.append(row)
    return rows


def rival_rows(stats, members):
    """Rows for every other human player of this match (bots and members left out)."""
    rows = []
    for p in stats.players:
        x = xuid_of(p.player_id)
        if x in members or not getattr(p, "is_human", True) or not x.isdigit():
            continue
        team_stats = p.player_team_stats[0].stats if p.player_team_stats else None
        c = team_stats.core_stats if team_stats else None
        part = p.participation_info
        row = {"match_id": str(stats.match_id), "xuid": x,
               "start_time": stats.match_info.start_time,
               "team_id": p.last_team_id, "outcome": _name(p.outcome), "rank": p.rank,
               "time_played_s": _secs(part.time_played) if part else None,
               "present_at_completion": part.present_at_completion if part else None,
               "left_in_progress": getattr(part, "left_in_progress", None) if part else None}
        if c:
            for k in ("kills", "deaths", "assists", "damage_dealt", "damage_taken", "score",
                      "personal_score"):
                row[k] = getattr(c, k, None)
            row["accuracy"] = round(c.accuracy, 2) if c.accuracy is not None else None
        rows.append(row)
    return rows


def group_candidates(seen, min_members=2):
    """Matches where at least `min_members` members appear in the histories. A superset of
    the group games (they could be on opposite teams); nights.group_games decides later."""
    return {m: xs for m, xs in seen.items() if len(xs) >= min_members}


def plan_rivals(seen, existing, saved, min_members=2):
    """--rivals: group candidates that miss a member row or have no rivals stored yet."""
    cands = group_candidates(seen, min_members)
    missing = set(plan_fetch(cands, existing))
    return [m for m in cands if m in missing or m not in saved]


def plan_fetch(seen, existing):
    """seen: {match_id: {member xuids whose history lists it}}; existing: {(match_id, xuid)}.
    Returns the match ids that still miss at least one member row."""
    return [m for m, xuids in seen.items() if any((m, x) not in existing for x in xuids)]


# ==============================
# Halo
# ==============================
async def member_history(client, xuid, since, max_pages=None):
    """{match_id: start_time} for this member since `since` (newest pages first)."""
    found, start = {}, 0
    for _ in range(max_pages or MAX_PAGES):
        page = await api(client.stats.get_match_history, xuid, start=start, count=PAGE,
                         match_type="all")
        recent = [m for m in page.results if m.match_info.start_time >= since]
        for m in recent:
            found[str(m.match_id)] = m.match_info.start_time
        if len(recent) < len(page.results) or len(page.results) < PAGE:
            break
        start += PAGE
    return found


class _Names:
    """Map / playlist / game variant names, cached for the run (few distinct ones)."""

    def __init__(self, client):
        self.client = client
        self.cache = {}

    async def get(self, kind, asset):
        if asset is None:
            return ""
        key = (kind, asset.asset_id, asset.version_id)
        if key not in self.cache:
            svc = self.client.discovery_ugc
            fn = {"map": svc.get_map, "playlist": svc.get_playlist,
                  "variant": svc.get_ugc_game_variant}[kind]
            try:
                self.cache[key] = (await api(fn, asset.asset_id, asset.version_id)).public_name
            except Exception as e:
                log(f"  (could not read a {kind} name: {short_err(e)})")
                self.cache[key] = ""
        return self.cache[key]


async def refresh_gamerpics(client, xuids):
    """Saves each member's gamerpic URL (208x208). Never raises: returns how many changed."""
    xuids = [str(x) for x in xuids]
    pics = {}
    for i in range(0, len(xuids), GAMERPIC_BATCH):
        batch = xuids[i:i + GAMERPIC_BATCH]
        try:
            users = await api(client.profile.get_users_by_id, batch)
        except Exception as e:
            log(f"  (could not read gamerpics: {short_err(e)})")
            continue
        for u in users:
            url = getattr(getattr(u, "gamerpic", None), "medium", "") or ""
            if url.startswith("https://"):
                pics[str(u.xuid)] = url
    try:
        changed = db.save_gamerpics(pics)
    except Exception as e:
        log(f"  (could not save gamerpics: {short_err(e)})")
        return 0
    log(f"Gamerpics: {len(pics)} read, {changed} changed")
    return changed


# A night ingestion that saved no match leaves Most Wanted and Wingmen as they were, apart from
# their 365-day window moving a few hours: rebuilding them reads a year of group games and rivals
# from Neon (network transfer). They are rebuilt anyway once the snapshots are this old.
WANTED_FRESH_HOURS = float(os.getenv("WANTED_FRESH_HOURS") or 12)


def wanted_fresh():
    """Were both snapshots rebuilt within WANTED_FRESH_HOURS? Never raises (False = rebuild)."""
    try:
        ages = [db.snapshot_age_hours(k) for k in ("most_wanted", "wingmen")]
    except Exception as e:
        log(f"Most Wanted / Wingmen: snapshot age unknown ({type(e).__name__}), rebuilding")
        return False
    return all(a is not None and a < WANTED_FRESH_HOURS for a in ages)


async def run(client, members, source="manual", hours=None, days=None, only=None,
              recompute_nights=True, rivals=False, max_pages=None, limit=None,
              refresh_wanted=None):
    """Ingests matches for `members` ({xuid: gamertag}). `only`: gamertag to backfill alone.
    rivals=True: group game candidates only, adding the rivals of stored matches (see the top).
    limit: stop after that many fetches. Then rebuilds the game nights its window touched
    (nights.py, from the DB only; a failure there only alerts) and, for the night run and the
    backfills (refresh_wanted), the Most Wanted sheet and rival profiles.
    Returns {"new_matches", "new_rows", "fetched", "errors", "pending"}."""
    now = dt.datetime.now(dt.timezone.utc)
    if only:
        target = {x: gt for x, gt in members.items() if _key(gt) == _key(only)}
        if not target:
            raise SystemExit(f"'{only}' is not in the members list (Sheets).")
    else:
        target = members

    newcomers = set(db.sync_players(members))
    if newcomers:
        log(f"New or returning members: {', '.join(members[x] for x in newcomers)}")
    await refresh_gamerpics(client, list(target))

    default_since = now - (dt.timedelta(days=days) if days else dt.timedelta(hours=hours or HOURS))
    newcomer_since = min(default_since, now - dt.timedelta(days=NEW_MEMBER_DAYS))

    run_id = db.start_run(source)
    result = {"new_matches": 0, "new_rows": 0, "fetched": 0, "errors": 0, "pending": 0}
    try:
        seen, start_times = {}, {}
        for xuid, gt in target.items():
            since = newcomer_since if xuid in newcomers else default_since
            try:
                found = await member_history(client, xuid, since, max_pages)
            except Exception as e:
                log(f"- {gt}: history unavailable ({short_err(e)}). Private?")
                result["errors"] += 1
                continue
            for mid, when in found.items():
                seen.setdefault(mid, set()).add(xuid)
                start_times[mid] = when
        existing = db.existing_rows(list(seen))
        if rivals:
            import nights
            need = nights.min_players()
            saved = db.rivals_saved(list(group_candidates(seen, need)))
            todo = plan_rivals(seen, existing, saved, need)
        else:
            todo = plan_fetch(seen, existing)
        todo = sorted(todo, key=start_times.get, reverse=bool(rivals))   # rivals: newest first
        if limit is not None and len(todo) > limit:
            result["pending"] = len(todo) - limit
            todo = todo[:limit]
        log(f"{len(seen)} matches in the members' history, {len(todo)} to fetch from Halo"
            + (f" ({result['pending']} left for the next run)" if result["pending"] else ""))

        names = _Names(client)
        for i, mid in enumerate(todo, 1):
            try:
                stats = await api(client.stats.get_match_stats, mid)
            except Exception as e:
                log(f"  (could not read match {mid}: {short_err(e)})")
                result["errors"] += 1
                continue
            result["fetched"] += 1
            info = stats.match_info
            match = match_row(stats, await names.get("map", info.map_variant),
                              await names.get("playlist", info.playlist),
                              await names.get("variant", info.ugc_game_variant))
            new, added = db.save_match(match, team_rows(stats), player_rows(stats, members),
                                       rival_rows(stats, members))
            result["new_matches"] += new
            result["new_rows"] += added
            if i % 250 == 0:
                log(f"  {i}/{len(todo)} fetched")
    except Exception:
        db.finish_run(run_id, "failed", result["new_matches"], result["new_rows"],
                      result["errors"] + 1)
        raise
    status = "ok" if not result["errors"] else "partial"
    db.finish_run(run_id, status, result["new_matches"], result["new_rows"], result["errors"])
    log(f"Ingest ({source}): {result['new_matches']} new matches, {result['new_rows']} new "
        f"player rows, {result['fetched']} fetched from Halo, {result['errors']} errors")
    if recompute_nights:
        import nights
        nights.recompute_after_ingest(newcomer_since if newcomers else default_since, now)
    if refresh_wanted is None:
        refresh_wanted = rivals or source in ("night", "backfill")
    if refresh_wanted and not rivals and not result["new_matches"] and wanted_fresh():
        log("Most Wanted / Wingmen: no new matches and both pages were rebuilt in the last "
            f"{WANTED_FRESH_HOURS:g} h, skipped (saves reading a year of games from Neon)")
        refresh_wanted = False
    if refresh_wanted:
        import most_wanted
        import wingmen
        await most_wanted.refresh(client, members)
        await wingmen.refresh(client)
    return result


async def main(args):
    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth
    from records_updater import resolve_members

    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        log(f"Halo session started as {player.gamertag}")
        client = HaloInfiniteClient(session=session,
                                    spartan_token=player.spartan_token.token,
                                    clearance_token=player.clearance_token.token,
                                    requests_per_second=4)
        members = await resolve_members(client)
        log(f"{len(members)} members")
        await run(client, members, source=args.source, hours=args.hours, days=args.days,
                  only=args.gamertag, rivals=args.rivals, max_pages=args.max_pages,
                  limit=args.limit)
        import maps                     # pictures of new maps for /maps (never raises)
        await maps.fetch_art(client, session)
        if not args.gamertag and not args.rivals:
            import mcc                  # Halo: MCC matches from Waypoint (never raises)
            await asyncio.to_thread(mcc.ingest, player.spartan_token.token)


def parse_args(argv):
    p = argparse.ArgumentParser(description="Save the members' new matches into Postgres")
    p.add_argument("--source", default="manual",
                   choices=["daily", "night", "morning", "ggs", "backfill", "manual"])
    p.add_argument("--hours", type=float, default=None, help=f"lookback (default {HOURS:g})")
    p.add_argument("--days", type=float, default=None, help="lookback in days (backfill)")
    p.add_argument("--gamertag", default=None, help="backfill only this member")
    p.add_argument("--rivals", action="store_true",
                   help="only group game candidates; add the rivals of stored matches")
    p.add_argument("--max-pages", type=int, default=None,
                   help=f"history pages per member, 25 matches each (default {MAX_PAGES})")
    p.add_argument("--limit", type=int, default=None, help="stop after this many fetches")
    return p.parse_args(argv)


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("ingest.py needs Python 3.11+ (SPNKr)")
    if not db.enabled():
        log("DATABASE_URL is not set: skipping ingestion.")
        sys.exit(0)
    arguments = parse_args(sys.argv[1:])
    if arguments.gamertag and not arguments.gamertag.strip():
        arguments.gamertag = None
    try:
        asyncio.run(main(arguments))
    except SystemExit:
        raise
    except Exception as e:
        log(f"Ingest failed: {e!r}")
        raise
