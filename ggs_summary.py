"""
Recap of the game night, for the "ggs" command in GroupMe.

How it works:
  1. Somebody writes "ggs" in GroupMe.
  2. The bot (app.py, on Render) answers "counting...", writes down when ggs was said (for the
     6 am rule, morning_ggs.py) and starts the "GGs summary" workflow (GH_DISPATCH_TOKEN).
  3. This script stores the missing matches (ingest.py), recomputes the nights (nights.py) and
     posts the recap of:
       - tonight, if tonight already has group games;
       - otherwise the most recent night with group games (a ggs said the next day works).
     The title always carries the date ("GGs — Fri Nov 27") and the end links to
     PUBLIC_URL/night/<YYYY-MM-DD>. The recap is the same JSON the night page shows.

A "night" is 16:00 to 10:00 Mexico City (nights.py). A group game has at least
GGS_MIN_PLAYERS members on the same team.

Environment: the same as records_updater.py, plus
  DATABASE_URL      the recap comes from the DB. If the DB fails (or is not set): alert and
                    fall back to asking Halo for the last GGS_HOURS hours, as in v1.
  GGS_HOURS         (optional, default 10) only for that fallback
  GGS_MIN_PLAYERS   (optional, default 2) members together for a game to count
  PUBLIC_URL        (optional, default https://treesinspace.net) for the night link
  DRY_RUN=1         (optional) print the recap instead of posting it
Requires Python 3.11+ (SPNKr).
"""

import asyncio
import datetime as dt
import os
import re
import sys

import requests

import alerts
import db
import nights
from records_updater import (MODE_NAMES, api, clean_map_name, log, resolve_members,
                             short_err)

HOURS = float(os.getenv("GGS_HOURS", "10"))
MIN_PLAYERS = int(os.getenv("GGS_MIN_PLAYERS", "2"))
DRY_RUN = os.getenv("DRY_RUN", "").lower() in ("1", "true", "yes")
HISTORY_PAGE = 25


def post(text):
    bot_id = os.getenv("GROUPME_BOT_ID")
    if DRY_RUN or not bot_id:
        log("---- GroupMe ----\n" + text)
        return
    from groupme_text import split_message
    for piece in split_message(text):
        requests.post("https://api.groupme.com/v3/bots/post",
                      json={"bot_id": bot_id, "text": piece},
                      timeout=10).raise_for_status()


def xuid_of(player_id):
    return player_id.strip("xuid()")


async def tonight_matches(client, members, since):
    """IDs de partidas desde `since` en las que jugó algún miembro."""
    ids = {}
    for xuid, gt in members.items():
        start = 0
        while True:
            try:
                page = await api(client.stats.get_match_history, xuid, start=start,
                                 count=HISTORY_PAGE, match_type="all")
            except Exception as e:
                log(f"- {gt}: historial no disponible ({short_err(e)})")
                break
            recent = [m for m in page.results if m.match_info.start_time >= since]
            for m in recent:
                ids[str(m.match_id)] = m.match_info.start_time
            if len(recent) < len(page.results) or len(page.results) < HISTORY_PAGE:
                break
            start += HISTORY_PAGE
    return sorted(ids, key=ids.get)


async def build_summary(client, members, since):
    from spnkr.models.refdata import Outcome

    names = {}

    async def map_name(asset):
        key = (asset.asset_id, asset.version_id)
        if key not in names:
            try:
                names[key] = (await api(client.discovery_ugc.get_map,
                                        asset.asset_id, asset.version_id)).public_name
            except Exception:
                names[key] = "?"
        return names[key]

    games, totals = [], {}
    for mid in await tonight_matches(client, members, since):
        try:
            stats = await api(client.stats.get_match_stats, mid)
        except Exception as e:
            log(f"  (no pude leer la partida {mid}: {short_err(e)})")
            continue
        ours = [p for p in stats.players if xuid_of(p.player_id) in members]
        if not ours:
            continue
        # el equipo donde jugaron más miembros
        by_team = {}
        for p in ours:
            by_team.setdefault(p.last_team_id, []).append(p)
        team_id, squad = max(by_team.items(), key=lambda kv: len(kv[1]))
        if len(squad) < MIN_PLAYERS:
            continue

        info = stats.match_info
        cat = info.game_variant_category.name
        mode = (MODE_NAMES.get(cat) or MODE_NAMES.get("MULTIPLAYER_" + cat)
                or cat.replace("MULTIPLAYER_", "").replace("_", " ").title())
        team = next((t for t in stats.teams if t.team_id == team_id), None)
        others = [t for t in stats.teams if t.team_id != team_id]
        outcome = team.outcome if team else squad[0].outcome
        mine = team.stats.core_stats.score if team else 0
        theirs = max((t.stats.core_stats.score for t in others), default=0)
        raw_map = await map_name(info.map_variant)
        ranked = "ranked" in raw_map.lower()
        raw_map = re.sub(r"\s*-\s*ranked\b.*$", "", raw_map, flags=re.I)
        games.append({
            "ranked": ranked,
            "win": outcome == Outcome.WIN, "tie": outcome == Outcome.TIE,
            "map": clean_map_name(raw_map), "mode": mode,
            "score": f"{mine}-{theirs}",
        })

        for p in squad:
            gt = members[xuid_of(p.player_id)]
            core = p.player_team_stats[0].stats.core_stats if p.player_team_stats else None
            if core is None:
                continue
            t = totals.setdefault(gt, {"games": 0, "wins": 0, "kills": 0, "deaths": 0,
                                       "assists": 0, "damage": 0})
            t["games"] += 1
            t["wins"] += outcome == Outcome.WIN
            t["kills"] += core.kills
            t["deaths"] += core.deaths
            t["assists"] += core.assists
            t["damage"] += core.damage_dealt
    return games, totals


def recap_since(now):
    """Start of the lookback for the ingestion: the start of last night, so a ggs said the
    next afternoon (or early the next evening) still has every game of that night."""
    return nights.window(nights.night_of(now) - dt.timedelta(days=1))[0]


async def recap_with_db(client, members, now):
    """Stores the missing matches, recomputes the nights and returns the message.
    Raises if the DB fails (main() then falls back to Halo)."""
    import clips
    import ingest
    since = recap_since(now)
    await ingest.run(client, members, source="ggs",
                     hours=(now - since).total_seconds() / 3600, recompute_nights=False)
    nights.recompute_range(since, now)
    clips.safe_sync()                     # new clips make it into this recap (never raises)
    return recap_message(now)


def recap_message(now):
    night, summary = nights.recap_night(now)
    if not summary:
        return ("No Trees in Space games lately 🌴😴 "
                f"(I only count games with {MIN_PLAYERS}+ Trees on the same team)")
    return nights.format_recap(night, summary, extra=nights.recap_extras(night))


def format_summary(games, totals, night=None):
    """v1 format, used only when the database is unavailable (recap straight from Halo)."""
    if not games:
        return (f"No Trees in Space games in the last {HOURS:g} hours 🌴😴 "
                f"(I only count games with {MIN_PLAYERS}+ Trees on the same team)")
    wins = sum(g["win"] for g in games)
    ties = sum(g["tie"] for g in games)
    losses = len(games) - wins - ties
    record = f"{wins}W - {losses}L" + (f" - {ties}T" if ties else "")
    night = night or nights.night_of(dt.datetime.now(dt.timezone.utc))
    out = [f"🌴 GGs — {nights.label(night)}: {len(games)} games, {record}", ""]
    for g in games[-15:]:
        icon = "✅" if g["win"] else ("➖" if g["tie"] else "❌")
        ranked = " (Ranked)" if g["ranked"] else ""
        out.append(f"{icon} {g['mode']} on {g['map']}{ranked} ({g['score']})")
    if len(games) > 15:
        out.append(f"…and {len(games) - 15} earlier games")

    # Líderes por promedio por partida (no por total, para no premiar solo al que jugó más),
    # entre los que jugaron al menos la mitad de las partidas de la noche
    min_games = max(1, (len(games) + 1) // 2)
    regulars = {gt: t for gt, t in totals.items() if t["games"] >= min_games}
    if regulars:
        def per_game(t, key):
            return t[key] / t["games"]

        def best(fn):
            return max(regulars.items(), key=lambda kv: fn(kv[1]))

        out.append("")
        gt, t = best(lambda t: per_game(t, "kills"))
        out.append(f"🔥 Most kills: {gt} ({per_game(t, 'kills'):.1f}/game)")
        gt, t = best(lambda t: t["kills"] / max(t["deaths"], 1))
        out.append(f"🎯 Best K/D: {gt} ({t['kills'] / max(t['deaths'], 1):.2f})")
        gt, t = best(lambda t: per_game(t, "assists"))
        out.append(f"🤝 Most assists: {gt} ({per_game(t, 'assists'):.1f}/game)")
        gt, t = best(lambda t: per_game(t, "damage"))
        out.append(f"💥 Most damage: {gt} ({per_game(t, 'damage'):,.0f}/game)")
        gt, t = best(lambda t: per_game(t, "deaths"))
        out.append(f"💀 Most deaths: {gt} ({per_game(t, 'deaths'):.1f}/game) — thanks for your sacrifice")
    return "\n".join(out)


async def recap(client, members, now):
    """The message to post: from the database, or straight from Halo if the DB fails."""
    if db.enabled():
        try:
            return await recap_with_db(client, members, now)
        except Exception as e:
            log(f"Database unavailable ({e!r}); building the recap straight from Halo")
            alerts.send(f"ggs: database unavailable ({type(e).__name__}), used Halo directly",
                        key="db-ggs")
    games, totals = await build_summary(client, members, now - dt.timedelta(hours=HOURS))
    for gt, t in sorted(totals.items(), key=lambda kv: -kv[1]["games"]):
        log(f"  {gt}: {t}")
    return format_summary(games, totals)


async def main():
    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth

    now = dt.datetime.now(dt.timezone.utc)
    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        client = HaloInfiniteClient(session=session,
                                    spartan_token=player.spartan_token.token,
                                    clearance_token=player.clearance_token.token,
                                    requests_per_second=4)
        members = await resolve_members(client)
        message = await recap(client, members, now)
        built = dt.datetime.now(dt.timezone.utc)
        post(message)
        if not DRY_RUN and os.getenv("GROUPME_BOT_ID"):
            import clips
            clips.after_post(message, built)


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("ggs_summary.py necesita Python 3.11+ (SPNKr)")
    try:
        asyncio.run(main())
    except Exception as e:
        log(f"Error: {e!r}")
        post("I tried to count tonight's games but Halo's servers said no 🌴💥 try again in a bit")
        raise
