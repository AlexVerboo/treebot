"""Read-only probe of the Halo: MCC stats that Halo Waypoint shows (mccapi.svc.halowaypoint.com).

    python mcc_probe.py                                  # active members from the players table
    python mcc_probe.py --gamertags "Hidan MX,Sinova"    # without the players table
    python mcc_probe.py --max-pages 5 --page-size 20

It never writes to the database and never stores matches. It answers:
  1. Which members have an MCC service record (and whether privacy hides it).
  2. How deep each member's recent match list goes (the API keeps ~100), newest and oldest.
  3. What a match carries: field names, a match id or not, time, length, game, map, mode,
     outcome, other players. One sample match is printed (stats only, no tokens).
  4. Whether group games can be spotted: the same match id (or the same start time and game)
     in two or more Trees' lists, and which nights (Mexico City) those were.

Auth: the bot's own Halo login (halo_auth.login, same secrets as the Halo workflows); the
Spartan token goes only in the x-343-authorization-spartan header and is never printed.
These are the endpoints the Waypoint website uses: not a documented public API.

Output: log lines, a Markdown summary (GITHUB_STEP_SUMMARY when set) and a JSON report
(--out, default mcc_probe.json). Database workflow task: mcc-probe.
"""

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import time
from collections import Counter, defaultdict
from urllib.parse import quote

import requests

BASE = os.environ.get("MCC_API_BASE") or "https://mccapi.svc.halowaypoint.com/hmcc"
DELAY_S = 1.5
CDMX = dt.timezone(dt.timedelta(hours=-6))
START_HOUR = 16
ID_KEYS = ("matchId", "MatchId", "id", "gameId", "GameId", "matchGuid")
TIME_KEYS = ("datePlayed", "DatePlayed", "startTime", "dateTime", "gameDate", "date")
LIST_KEYS = ("matches", "Matches", "results", "Results", "items", "games")


def log(msg):
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


# ==============================
# Pure helpers (tested without network)
# ==============================
def match_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in LIST_KEYS:
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def first(m, keys):
    for k in keys:
        if m.get(k) not in (None, ""):
            return m[k]
    return None


def when(m):
    raw = first(m, TIME_KEYS)
    if not raw:
        return None
    try:
        return dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


def night_of(t):
    local = t.astimezone(CDMX)
    return local.date() if local.hour >= START_HOUR else local.date() - dt.timedelta(days=1)


def game_key(m):
    """Same game seen by several Trees: the match id, or start time (to the minute) + game."""
    mid = first(m, ID_KEYS)
    if mid:
        return f"id:{mid}"
    t = when(m)
    if not t:
        return None
    title = m.get("haloTitleId") or m.get("gameTitle") or m.get("game") or "?"
    return f"t:{t.astimezone(dt.timezone.utc):%Y-%m-%dT%H:%M}|{title}"


def shape(value, depth=0):
    """Field names and types, values cut short (for the sample, nothing private in MCC stats)."""
    if isinstance(value, dict):
        if depth > 3:
            return "{…}"
        return {k: shape(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, list):
        return [shape(value[0], depth + 1), f"… {len(value)} items"] if value else []
    if isinstance(value, str):
        return value[:60]
    return value


def group_games(per_tree):
    """{key: [gamertags]} for the games that two or more Trees have in their lists."""
    seen = defaultdict(set)
    for gt, matches in per_tree.items():
        for m in matches:
            k = game_key(m)
            if k:
                seen[k].add(gt)
    return {k: sorted(v) for k, v in seen.items() if len(v) >= 2}


# ==============================
# Network
# ==============================
def get(session, token, path, tries=4):
    for attempt in range(tries):
        time.sleep(DELAY_S)
        r = session.get(BASE + path, timeout=60, headers={
            "x-343-authorization-spartan": token, "Accept": "application/json",
            "User-Agent": "treebot-mcc-probe"})
        if r.status_code in (429, 500, 502, 503, 504) and attempt < tries - 1:
            time.sleep(float(r.headers.get("Retry-After") or 3 * 2 ** attempt))
            continue
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body, r.text[:200] if body is None else ""
    return r.status_code, None, ""


async def spartan_token():
    from aiohttp import ClientSession
    import halo_auth
    async with ClientSession() as session:
        player = await halo_auth.login(session)
        log(f"Halo session as {player.gamertag}")
        return player.spartan_token.token


def members(args):
    if args.gamertags:
        return [g.strip() for g in args.gamertags.split(",") if g.strip()]
    import db
    return [gt for _, gt in db.active_players()]


def probe(token, gamertags, max_pages, page_size):
    s = requests.Session()
    report = {"trees": {}, "fields": Counter(), "titles": Counter(), "sample": None}
    per_tree = {}
    for gt in gamertags:
        path = f"/users/gt({quote(gt)})"
        sr_status, sr, sr_text = get(s, token, path + "/service-record")
        row = {"service_record": sr_status,
               "service_record_keys": sorted(sr)[:30] if isinstance(sr, dict) else None}
        if sr_status != 200:
            row["service_record_error"] = sr_text or (json.dumps(sr)[:200] if sr else "")
        matches, statuses = [], []
        for page in range(1, max_pages + 1):
            st, body, text = get(s, token, f"{path}/matches?page={page}&pageSize={page_size}")
            statuses.append(st)
            got = match_list(body) if st == 200 else []
            if page == 1 and st == 200 and isinstance(body, dict):
                row["matches_keys"] = sorted(body)[:20]
            if st != 200:
                row["matches_error"] = text or (json.dumps(body)[:200] if body else "")
            if not got:
                break
            matches.extend(m for m in got if isinstance(m, dict))
            if len(got) < page_size:
                break
        times = sorted(t for t in (when(m) for m in matches) if t)
        row.update({"match_pages": statuses, "matches": len(matches),
                    "newest": times[-1].isoformat() if times else None,
                    "oldest": times[0].isoformat() if times else None,
                    "has_id": any(first(m, ID_KEYS) for m in matches),
                    "nights": len({night_of(t) for t in times})})
        for m in matches:
            report["fields"].update(m.keys())
            report["titles"][str(m.get("haloTitleId") or m.get("gameTitle") or m.get("game") or "?")] += 1
        if matches and report["sample"] is None:
            report["sample"] = {"tree": gt, "match": shape(matches[0])}
        per_tree[gt] = matches
        report["trees"][gt] = row
        log(f"{gt}: service record {sr_status} · matches {row['matches']} "
            f"(pages {statuses}) · newest {row['newest'] or '—'} · id {row['has_id']}")
    together = group_games(per_tree)
    nights = Counter()
    for k, gts in together.items():
        t = when(next(m for m in per_tree[gts[0]] if game_key(m) == k))
        if t:
            nights[str(night_of(t))] += 1
    report["group_games"] = {"count": len(together), "by_night": dict(sorted(nights.items())),
                             "examples": [{"key": k, "trees": v} for k, v in list(together.items())[:10]]}
    report["fields"] = dict(report["fields"].most_common())
    report["titles"] = dict(report["titles"].most_common())
    return report


def markdown(rep):
    lines = ["## MCC probe", "", "| Tree | Service record | Matches | Newest | Oldest | Id |",
             "|---|---|---|---|---|---|"]
    for gt, r in rep["trees"].items():
        lines.append(f"| {gt} | {r['service_record']} | {r['matches']} | {(r['newest'] or '—')[:16]} "
                     f"| {(r['oldest'] or '—')[:16]} | {'yes' if r['has_id'] else 'no'} |")
    g = rep["group_games"]
    lines += ["", f"- Games in 2+ Trees' lists: **{g['count']}** · nights: "
              + (", ".join(f"{n} ({c})" for n, c in g["by_night"].items()) or "none"),
              f"- Games: {rep['titles'] or '—'}",
              f"- Match fields: {', '.join(rep['fields']) or '—'}", "",
              "Sample match:", "```json", json.dumps(rep["sample"], indent=1, default=str)[:3000], "```"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gamertags", default="")
    ap.add_argument("--max-pages", type=int, default=5)
    ap.add_argument("--page-size", type=int, default=20)
    ap.add_argument("--out", default="mcc_probe.json")
    args = ap.parse_args()
    gamertags = members(args)
    log(f"{len(gamertags)} Trees to probe")
    token = asyncio.run(spartan_token())
    rep = probe(token, gamertags, args.max_pages, args.page_size)
    with open(args.out, "w") as f:
        json.dump(rep, f, indent=1, default=str)
    md = markdown(rep)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md + "\n")
    ok = sum(1 for r in rep["trees"].values() if r["matches"])
    log(f"Done: {ok}/{len(gamertags)} Trees with MCC matches; {rep['group_games']['count']} shared games")
    return 0


if __name__ == "__main__":
    sys.exit(main())
