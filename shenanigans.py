"""Shenanigans (/shenanigans): the group games we tell stories about, one tab each.

  - Perfect Games: matchmade group wins where every human of the other team left before the end
    (match_rivals.present_at_completion = false for all of them; bots are not stored, so they
    never count). In Infinite the game ends by itself when that happens.
  - Hold the Flag: matchmade One Flag / CTF and Stockpile games kept going on purpose (holding
    the flag or every seed without scoring). Detected by length only: the group's normal CTF
    games end before ~22 minutes, so 25 minutes (HTF_MIN_MINUTES_CTF) marks them. Stockpile has
    its own threshold (HTF_MIN_MINUTES_STOCKPILE, same default).
  - 69 Club: Slayer-family games (Slayer, Fiesta, SWAT; Team Snipers and the rest are Slayer)
    where the other team finished on exactly 69, win or lose.

"Group game" = 2+ Trees on one team (GGS_MIN_PLAYERS), the same rule as ggs. Everything is read
from the stored matches. Matches stored before migration 011 have no present_at_completion for
their rivals (and no variant name): the Database task shenanigans-backfill fetches those group
wins again. Also: one line per kind in the ggs / 6 am recap (night_lines), and the counts on
the home page card.

    python shenanigans.py backfill [--limit N]     # Halo + database
"""

import argparse
import asyncio
import datetime as dt
import os
import sys
import threading
import time
from collections import Counter, defaultdict

import db
import nights

CACHE_TTL = 300
TABS = ("perfect", "hold", "sixty_nine")
_cache = {}
_lock = threading.Lock()


def log(msg):
    print(msg, flush=True)


def clear_cache():
    with _lock:
        _cache.clear()


def _minutes(name, default=25):
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return float(default)


def thresholds():
    """(CTF seconds, Stockpile seconds) for Hold the Flag."""
    return (int(_minutes("HTF_MIN_MINUTES_CTF") * 60),
            int(_minutes("HTF_MIN_MINUTES_STOCKPILE") * 60))


def mode_label(g):
    """'One Flag' for a One Flag CTF variant, 'CTF' for other CTF, else the stored mode."""
    if g.get("mode_category") == "CTF":
        return "One Flag" if "one flag" in (g.get("variant_name") or "").lower() else "CTF"
    return g.get("mode") or "?"


def mmss(seconds):
    if seconds is None:
        return ""
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def games(since=None, until=None):
    ctf, stockpile = thresholds()
    return db.shenanigan_games(nights.min_players(), ctf, stockpile, since, until)


# ==============================
# Page data (pure: tested without a database)
# ==============================
def _item(g):
    squad = g["squad"]
    held = max((p for p in squad if p.get("hold_s")), key=lambda p: p["hold_s"], default=None)
    return {
        "match_id": g["match_id"],
        "night": nights.night_of(g["start_time"]).isoformat(),
        "year": nights.night_of(g["start_time"]).year,
        "map": g["map"] or "?",
        "mode": mode_label(g),
        "length_s": g["duration_s"],
        "outcome": g["outcome"],
        "score": f"{g['our_score'] or 0}-{g['their_score'] or 0}",
        "last_left_s": g["last_left_s"],
        "trees": [{"gamertag": p["gamertag"], "gamerpic": p["gamerpic"]} for p in squad],
        "held_by": {"gamertag": held["gamertag"], "seconds": held["hold_s"]} if held else None,
    }


def _top_tree(items):
    c = Counter(t["gamertag"] for it in items for t in it["trees"])
    if not c:
        return None
    gt, n = min(c.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    return {"gamertag": gt, "count": n}


def build(rows):
    """The /shenanigans JSON from db.shenanigan_games() rows."""
    tabs = {k: [] for k in TABS}
    for g in rows:
        it = _item(g)
        if g["perfect"]:
            tabs["perfect"].append(it)
        if g["hold"]:
            tabs["hold"].append(it)
        if g["sixty_nine"]:
            tabs["sixty_nine"].append(it)

    perfect, hold, s69 = tabs["perfect"], tabs["hold"], tabs["sixty_nine"]
    fastest = min(perfect, key=lambda it: it["length_s"] or 10 ** 9, default=None)

    def longest(mode_pred):
        return max((it for it in hold if mode_pred(it["mode"])),
                   key=lambda it: it["length_s"] or 0, default=None)

    held_total = defaultdict(float)
    for g in rows:
        if g["hold"]:
            for p in g["squad"]:
                if p.get("hold_s"):
                    held_total[p["gamertag"]] += p["hold_s"]
    holder = max(held_total.items(), key=lambda kv: kv[1], default=None)
    ctf, stockpile = thresholds()
    years = sorted({it["year"] for k in TABS for it in tabs[k]}, reverse=True)
    trees = sorted({t["gamertag"] for k in TABS for it in tabs[k] for t in it["trees"]},
                   key=str.lower)
    return {
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "thresholds": {"ctf_min": ctf // 60, "stockpile_min": stockpile // 60},
        "counts": {k: len(tabs[k]) for k in TABS},
        "years": years,
        "trees": trees,
        "tabs": {
            "perfect": {"games": perfect, "records": {
                "fastest": fastest, "top_tree": _top_tree(perfect),
                "top_mode": (Counter(it["mode"] for it in perfect).most_common(1) or [None])[0]}},
            "hold": {"games": hold, "records": {
                "longest_ctf": longest(lambda m: m in ("One Flag", "CTF")),
                "longest_stockpile": longest(lambda m: m == "Stockpile"),
                "holder": {"gamertag": holder[0], "seconds": holder[1]} if holder else None}},
            "sixty_nine": {"games": s69, "records": {
                "latest": s69[0] if s69 else None, "top_tree": _top_tree(s69),
                "wins": sum(1 for it in s69 if it["outcome"] == "win")}},
        },
    }


def page_data():
    """(json, status) for /shenanigans and /api/shenanigans; cached 5 minutes."""
    if not db.enabled():
        return None, 503
    try:
        with _lock:
            hit = _cache.get("page")
            if hit and time.time() - hit[0] < CACHE_TTL:
                return hit[1], 200
        data = build(games())
        with _lock:
            _cache["page"] = (time.time(), data)
        return data, 200
    except Exception as e:
        log(f"Shenanigans page failed: {e!r}")
        return None, 503


def counts():
    """{perfect, hold, sixty_nine} for the home page card, or None."""
    data, status = page_data()
    return data["counts"] if status == 200 and data else None


# ==============================
# Marks on other pages: /night/<date>, /calendar and /player/<gamertag>
# (read from the cached page data: no extra queries)
# ==============================
ICONS = {"perfect": "🏳️", "hold": "🚩", "sixty_nine": "😏"}
LABELS = {"perfect": "Perfect Game", "hold": "Hold the Flag", "sixty_nine": "69 Club"}
HASHES = {"perfect": "perfect", "hold": "holdtheflag", "sixty_nine": "69"}


def _tabs():
    data, status = page_data()
    return data["tabs"] if status == 200 and data else None


def marks_from(tabs, night=None):
    """{match_id: [kind, ...]} (kinds in TABS order), only that night's games when night is
    given (YYYY-MM-DD)."""
    out = {}
    for kind in TABS:
        for it in tabs[kind]["games"]:
            if night is None or it["night"] == night:
                out.setdefault(str(it["match_id"]), []).append(kind)
    return out


def days_from(tabs, first, last):
    """{YYYY-MM-DD: [kind, ...]} for the nights between first and last (dates, inclusive)."""
    lo, hi = first.isoformat(), last.isoformat()
    out = {}
    for kind in TABS:
        for it in tabs[kind]["games"]:
            if lo <= it["night"] <= hi and kind not in out.setdefault(it["night"], []):
                out[it["night"]].append(kind)
    return {d: [k for k in TABS if k in kinds] for d, kinds in out.items()}


def player_from(tabs, gamertag):
    """{perfect, hold, sixty_nine} games of that Tree (case and spaces ignored)."""
    key = "".join((gamertag or "").lower().split())
    return {kind: sum(1 for it in tabs[kind]["games"]
                      if any("".join(t["gamertag"].lower().split()) == key for t in it["trees"]))
            for kind in TABS}


def night_marks(night_date):
    """Marks for the games of a night page ({} on failure; never raises)."""
    try:
        tabs = _tabs()
        return marks_from(tabs, night_date.isoformat()) if tabs else {}
    except Exception as e:
        log(f"Shenanigans night marks failed: {e!r}")
        return {}


def calendar_days(first, last):
    """{date: [kind]} for the calendar ({} on failure; never raises)."""
    try:
        tabs = _tabs()
        return days_from(tabs, first, last) if tabs else {}
    except Exception as e:
        log(f"Shenanigans calendar marks failed: {e!r}")
        return {}


def player_counts(gamertag):
    """Counts for the player page, or None (no database / failure)."""
    try:
        tabs = _tabs()
        return player_from(tabs, gamertag) if tabs else None
    except Exception as e:
        log(f"Shenanigans player counts failed: {e!r}")
        return None


# ==============================
# ggs / 6 am recap
# ==============================
def recap_lines_for(rows):
    """Lines for one night's recap from its db.shenanigan_games() rows ([] if nothing)."""
    out = []
    perfect = [g for g in rows if g["perfect"]]
    if perfect:
        n = len(perfect)
        out.append(f"🏳️ {n} perfect game{'s' if n > 1 else ''}: the other team left "
                   + ", ".join(f"{g['map'] or '?'} ({g['our_score']}-{g['their_score']})"
                               for g in perfect[:3]))
    for g in [g for g in rows if g["hold"]][:3]:
        out.append(f"🚩 Hold the Flag: {mmss(g['duration_s'])} on {g['map'] or '?'} "
                   f"({mode_label(g)})")
    for g in [g for g in rows if g["sixty_nine"]][:3]:
        out.append(f"😏 69 Club: {g['our_score']}-{g['their_score']} on {g['map'] or '?'}")
    if out:
        out.append(f"Shenanigans: {nights.public_url()}/shenanigans")
    return out


def night_lines(night_date):
    """Recap lines of that night. Never raises (returns [] on failure)."""
    if not db.enabled():
        return []
    try:
        start, end = nights.window(night_date)
        return recap_lines_for(games(start, end))
    except Exception as e:
        log(f"Shenanigans recap lines failed: {e!r}")
        return []


# ==============================
# Backfill: rivals' participation and variant names of the stored group wins
# ==============================
async def backfill(client, members, limit=1500):
    import ingest
    from records_updater import api, short_err
    ctf, stockpile = thresholds()
    todo = db.shenanigans_backfill_targets(nights.min_players(), ctf, stockpile, limit)
    log(f"{len(todo)} stored matches to read again from Halo (limit {limit})")
    names = ingest._Names(client)
    done = errors = 0
    for i, mid in enumerate(todo, 1):
        try:
            stats = await api(client.stats.get_match_stats, mid)
            info = stats.match_info
            variant = (await names.get("variant", info.ugc_game_variant)) or None
            playlist = (await names.get("playlist", info.playlist)) if info.playlist else ""
            match = {"match_id": mid, "variant_name": variant,
                     "mode_category": getattr(info.game_variant_category, "name", None),
                     "mode": ingest.stored_mode(info.game_variant_category, variant, playlist)}
            db.update_shenanigans_fields(match, ingest.rival_rows(stats, members))
            done += 1
        except Exception as e:
            log(f"  (match {mid}: {short_err(e)})")
            errors += 1
        if i % 250 == 0:
            log(f"  {i}/{len(todo)}")
    log(f"Shenanigans backfill: {done} updated, {errors} errors"
        + (" (run it again: there may be more)" if len(todo) == limit else ""))
    return {"updated": done, "errors": errors, "more": len(todo) == limit}


async def _main(args):
    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth
    from records_updater import resolve_members

    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        client = HaloInfiniteClient(session=session,
                                    spartan_token=player.spartan_token.token,
                                    clearance_token=player.clearance_token.token,
                                    requests_per_second=4)
        members = await resolve_members(client)
        await backfill(client, members, args.limit)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["backfill"])
    p.add_argument("--limit", type=int, default=1500)
    arguments = p.parse_args()
    if sys.version_info < (3, 11):
        sys.exit("shenanigans.py needs Python 3.11+ (SPNKr)")
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    asyncio.run(_main(arguments))
