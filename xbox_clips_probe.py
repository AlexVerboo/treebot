"""
Read-only probe: can the bot see the Trees' Xbox captures (game clips and screenshots)?

    python xbox_clips_probe.py                       # members from the players table
    python xbox_clips_probe.py --gamertags "Hidan MX"  # only these (must be in players)

It logs in with the same Xbox account as the Halo workflows (halo_auth.login), which already
gets an Xbox Live token (audience http://xboxlive.com), and for every member asks the Xbox
capture services for their recent clips and screenshots. It never writes to the database,
never downloads a video and never posts anything. It answers:

  1. For how many Trees the bot can see captures (the rest: privacy settings or no captures).
  2. For each capture: when the recording started (UTC), the game, the length.
  3. Whether that moment falls inside a stored Halo Infinite match the Tree played (then the
     night, map, mode and the other Trees of that match are known with no typing at all),
     or at least inside a game night.
  4. Which endpoint answers (gameclipsmetadata, screenshotsmetadata, mediahub search) and
     with what status, so the real feature can use the one that works.

Output: log lines, a Markdown summary (GITHUB_STEP_SUMMARY when set) and a JSON report
(--out, default xbox_clips_probe.json). The report keeps no tokens and no download URLs
(they are temporary and would only point at the files); it keeps the capture ids.
"""

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
from collections import Counter

CLIPS_URL = "https://gameclipsmetadata.xboxlive.com/users/xuid({xuid})/clips"
SHOTS_URL = "https://screenshotsmetadata.xboxlive.com/users/xuid({xuid})/screenshots"
MEDIAHUB = "https://mediahub.xboxlive.com/{kind}/search"
MAX_ITEMS = 100
_URIS = {}  # clip id -> (download uri, expiration); memory only, never written
_TYPES = {}  # clip id -> uriType values seen (no URLs)


def log(msg):
    print(f"[{dt.datetime.now(dt.timezone.utc):%H:%M:%S}] {msg}", flush=True)


# ==============================
# Pure helpers (tested without Xbox)
# ==============================
def parse_when(value):
    """'2026-12-01T03:12:45.123Z' (or without fraction / with offset) -> aware datetime."""
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    if "." in text:  # Xbox sends up to 7 decimals; fromisoformat takes 6
        head, _, rest = text.partition(".")
        digits = "".join(ch for ch in rest if ch.isdigit())
        tz = rest[len(digits):]
        text = f"{head}.{digits[:6].ljust(6, '0')}{tz}"
    try:
        when = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def capture_item(raw, kind):
    """One clip/screenshot from any of the endpoints -> a small dict without URLs."""
    when = parse_when(raw.get("dateRecorded") or raw.get("dateTaken") or raw.get("uploadDate"))
    return {
        "kind": kind,
        "id": raw.get("gameClipId") or raw.get("screenshotId") or raw.get("contentId") or raw.get("id"),
        "recorded": when.isoformat() if when else None,
        "title": raw.get("titleName") or raw.get("clipName") or raw.get("titleId"),
        "title_id": raw.get("titleId"),
        "seconds": raw.get("durationInSeconds"),
        "caption": raw.get("userCaption") or None,
        "state": raw.get("state"),
        "has_download": bool(raw.get("gameClipUris") or raw.get("screenshotUris")
                             or raw.get("contentLocators")),
        "size": raw.get("fileSize") or None,
    }


def download_uri(raw):
    """(uri, expiration) of the clip's mp4 in any response shape, or (None, None)."""
    uris = [u for u in raw.get("gameClipUris") or [] if isinstance(u, dict) and u.get("uri")]
    for u in uris:  # uriType can be a name ("Download") or a number
        if "download" in str(u.get("uriType", "")).lower() or ".mp4" in str(u["uri"]).lower():
            return u["uri"], u.get("expiration")
    for loc in raw.get("contentLocators") or []:
        if isinstance(loc, dict) and "download" in str(loc.get("locatorType", "")).lower():
            return loc.get("uri"), loc.get("expiration")
    for u in uris:  # last resort: anything that is not a streaming manifest
        if "manifest" not in str(u["uri"]).lower():
            return u["uri"], u.get("expiration")
    return None, None


def items_from(payload):
    """The list of captures in any of the response shapes."""
    if not isinstance(payload, dict):
        return []
    for key in ("gameClips", "screenshots", "values", "results"):
        if isinstance(payload.get(key), list):
            return payload[key]
    return []


# ==============================
# Xbox calls
# ==============================
async def get_json(session, method, url, auth, contract, body=None):
    headers = {"Authorization": auth, "x-xbl-contract-version": str(contract),
               "Accept": "application/json", "Accept-Language": "en-US"}
    try:
        async with session.request(method, url, headers=headers, json=body,
                                   params=None if body else {"maxItems": MAX_ITEMS}) as r:
            status = r.status
            try:
                data = await r.json(content_type=None)
            except Exception:  # noqa: BLE001
                data = None
            return status, data
    except Exception as e:  # noqa: BLE001 - a probe never stops
        return f"{type(e).__name__}", None


async def captures_for(session, auth, xuid):
    """Asks every known endpoint; returns (items, {endpoint: status})."""
    statuses, found = {}, {}
    calls = [
        ("clips", "clip", "GET", CLIPS_URL.format(xuid=xuid), 1, None),
        ("screenshots", "screenshot", "GET", SHOTS_URL.format(xuid=xuid), 5, None),
        ("mediahub-clips", "clip", "POST", MEDIAHUB.format(kind="gameclips"), 3,
         {"max": MAX_ITEMS, "skip": 0, "query": f"OwnerXuid eq {xuid}"}),
        ("mediahub-shots", "screenshot", "POST", MEDIAHUB.format(kind="screenshots"), 3,
         {"max": MAX_ITEMS, "skip": 0, "query": f"OwnerXuid eq {xuid}"}),
    ]
    for name, kind, method, url, contract, body in calls:
        status, data = await get_json(session, method, url, auth, contract, body)
        raw = items_from(data) if status == 200 else []
        statuses[name] = f"{status} ({len(raw)})" if status == 200 else str(status)
        for item in raw:
            c = capture_item(item, kind)
            key = (kind, c["id"] or f"{c['recorded']}-{c['title']}")
            found.setdefault(key, c)  # the same capture can come from two endpoints
            uri, exp = download_uri(item)
            if uri and kind == "clip":
                _URIS.setdefault(c["id"], (uri, exp))
                _TYPES.setdefault(c["id"], [str(u.get("uriType")) for u in item.get("gameClipUris") or []
                                            if isinstance(u, dict)])
    items = sorted(found.values(), key=lambda c: c["recorded"] or "", reverse=True)
    return items, statuses


# ==============================
# Download test (only the bot account's own clips)
# ==============================
async def download_test(session, clip, auth=None, path="clip_test.mp4"):
    """Downloads one clip to the runner, inspects it with ffprobe and deletes it."""
    import shutil
    import subprocess
    uri, exp = _URIS.get(clip["id"], (None, None))
    out = {"clip_id": clip["id"], "recorded": clip["recorded"], "title": clip["title"],
           "listed_size": clip.get("size"), "uri_expiration": exp, "ok": False}
    if not uri:
        out["error"] = "no download URI in the listing"
        return out
    from urllib.parse import urlsplit
    from yarl import URL
    parts = urlsplit(uri)
    out["uri_host"] = parts.netloc
    out["uri_path_tail"] = parts.path.rsplit("/", 1)[-1][:40]
    out["uri_types_seen"] = _TYPES.get(clip["id"])
    out["attempts"] = []
    try:
        r = None
        # 1) exact URL (no re-quoting: SAS signatures break if re-encoded); 2) + Xbox auth header
        tries = [("plain", {})]
        host = parts.netloc.lower()
        if auth and (host.endswith(".xboxlive.com") or host.endswith(".xbox.com")):
            tries.append(("xbl-auth", {"Authorization": auth}))  # never sent to other hosts
        for label, headers in tries:
            r = await session.get(URL(uri, encoded=True), headers=headers)
            out["attempts"].append({"how": label, "http": r.status,
                                    "content_type": r.headers.get("Content-Type")})
            if r.status == 200:
                break
            r.release()
        out["http"] = r.status
        out["content_type"] = r.headers.get("Content-Type")
        if r.status != 200:
            return out
        size = 0
        with open(path, "wb") as fh:
            async for chunk in r.content.iter_chunked(1 << 16):
                fh.write(chunk)
                size += len(chunk)
        r.release()
        out["downloaded_bytes"] = size
        if shutil.which("ffprobe"):
            res = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                  "format=duration,format_name:stream=codec_name,width,height",
                                  "-of", "json", path], capture_output=True, text=True, timeout=60)
            out["ffprobe"] = json.loads(res.stdout or "{}")
        out["ok"] = size > 0
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        if os.path.exists(path):
            os.remove(path)
    return out


# ==============================
# Database (read only)
# ==============================
def members(gamertags=None):
    import db
    with db.connect_direct(timeout=15) as conn:
        rows = conn.execute("SELECT xuid, gamertag FROM players WHERE active "
                            "ORDER BY lower(gamertag)").fetchall()
    rows = [(int(x), g) for x, g in rows]
    if gamertags:
        wanted = {g.strip().lower() for g in gamertags if g.strip()}
        rows = [r for r in rows if r[1].lower() in wanted]
    return rows


def link(conn, xuid, when):
    """Where a capture taken at `when` by `xuid` falls: match (with its Trees) and night."""
    import nights
    out = {"night": nights.night_of(when).isoformat(), "night_has_games": False, "match": None}
    row = conn.execute(
        "SELECT m.match_id, m.map_name, m.mode, m.start_time, "
        "       coalesce(m.end_time, m.start_time + make_interval(secs => coalesce(m.duration_s, 900))) "
        "FROM match_players mp JOIN matches m USING (match_id) "
        "WHERE mp.xuid = %s AND m.start_time <= %s "
        "  AND coalesce(m.end_time, m.start_time + make_interval(secs => coalesce(m.duration_s, 900)))"
        "      + interval '2 minutes' >= %s "
        "ORDER BY m.start_time DESC LIMIT 1", (xuid, when, when)).fetchone()
    if row:
        trees = conn.execute(
            "SELECT p.gamertag FROM match_players mp JOIN players p USING (xuid) "
            "WHERE mp.match_id = %s ORDER BY lower(p.gamertag)", (row[0],)).fetchall()
        out["match"] = {"id": str(row[0]), "map": row[1], "mode": row[2],
                        "start": row[3].isoformat(), "trees": [t[0] for t in trees]}
    night = conn.execute("SELECT games FROM game_nights WHERE night_date = %s",
                         (out["night"],)).fetchone()
    out["night_has_games"] = bool(night and night[0])
    return out


# ==============================
# Report
# ==============================
def md_report(rep):
    lines = ["# Xbox captures probe", "",
             f"Logged in as **{rep['account']}** · {rep['generated']}", "",
             f"- Trees checked: **{rep['totals']['trees']}**",
             f"- Trees with visible captures: **{rep['totals']['trees_with_captures']}**",
             f"- Clips: **{rep['totals']['clips']}** · Screenshots: **{rep['totals']['screenshots']}**",
             f"- Captures inside a stored match: **{rep['totals']['in_match']}** · "
             f"inside a game night: **{rep['totals']['in_night']}**",
             f"- Games: {', '.join(f'{t} ({n})' for t, n in rep['totals']['games']) or '—'}", "",
             "| Tree | Endpoints (status (items)) | Clips | Shots | Newest | In a match |",
             "|---|---|---|---|---|---|"]
    for p in rep["players"]:
        clips = [c for c in p["captures"] if c["kind"] == "clip"]
        shots = [c for c in p["captures"] if c["kind"] == "screenshot"]
        newest = p["captures"][0]["recorded"][:16] if p["captures"] and p["captures"][0]["recorded"] else "—"
        in_match = sum(1 for c in p["captures"] if (c.get("where") or {}).get("match"))
        eps = ", ".join(f"{k}: {v}" for k, v in p["endpoints"].items())
        lines.append(f"| {p['gamertag']} | {eps} | {len(clips)} | {len(shots)} | {newest} | {in_match} |")
    examples = [(p["gamertag"], c) for p in rep["players"] for c in p["captures"]
                if (c.get("where") or {}).get("match")][:15]
    if examples:
        lines += ["", "## Captures that land inside a match (sample)", "",
                  "| Tree | Kind | Recorded (UTC) | Game | Night | Map · Mode | Trees in the match |",
                  "|---|---|---|---|---|---|---|"]
        for gt, c in examples:
            m = c["where"]["match"]
            lines.append(f"| {gt} | {c['kind']} | {c['recorded'][:19]} | {c['title']} | "
                         f"{c['where']['night']} | {m['map']} · {m['mode']} | {', '.join(m['trees'])} |")
    if rep.get("download_test"):
        lines += ["", "## Download test (bot account's own clip, deleted after the check)", "",
                  "```json", json.dumps(rep["download_test"], indent=1, default=str), "```"]
    return "\n".join(lines) + "\n"


async def main(args):
    from aiohttp import ClientSession
    from spnkr import AzureApp
    import db
    import halo_auth

    roster = members(args.gamertags.split(",") if args.gamertags else None)
    log(f"{len(roster)} Trees to check")
    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    rep = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "players": []}
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        rep["account"] = player.gamertag
        log(f"Xbox session as {player.gamertag}")
        auth = player.xbl_authorization_header_value
        with db.connect_direct(timeout=15) as conn:
            for xuid, gamertag in roster:
                items, statuses = await captures_for(session, auth, xuid)
                for c in items:
                    when = parse_when(c["recorded"])
                    c["where"] = link(conn, xuid, when) if when else None
                rep["players"].append({"gamertag": gamertag, "xuid": str(xuid),
                                       "endpoints": statuses, "captures": items})
                log(f"{gamertag}: {len(items)} captures · {statuses}")
                if args.download_test and gamertag.lower() == (player.gamertag or "").lower():
                    clip = next((c for c in items if c["kind"] == "clip" and c["id"] in _URIS), None)
                    rep["download_test"] = (await download_test(session, clip, auth) if clip
                                            else {"ok": False, "error": "no own clip with a download URI"})
                    log(f"download test: {rep['download_test']}")
                await asyncio.sleep(0.5)

    allc = [c for p in rep["players"] for c in p["captures"]]
    rep["totals"] = {
        "trees": len(rep["players"]),
        "trees_with_captures": sum(1 for p in rep["players"] if p["captures"]),
        "clips": sum(1 for c in allc if c["kind"] == "clip"),
        "screenshots": sum(1 for c in allc if c["kind"] == "screenshot"),
        "in_match": sum(1 for c in allc if (c.get("where") or {}).get("match")),
        "in_night": sum(1 for c in allc if (c.get("where") or {}).get("night_has_games")),
        "games": Counter(c["title"] or "?" for c in allc).most_common(10),
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(rep, fh, ensure_ascii=False, indent=1, default=str)
    md = md_report(rep)
    print(md)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md)
    return rep


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--gamertags", default="", help="comma separated; empty = every active Tree")
    p.add_argument("--out", default="xbox_clips_probe.json")
    p.add_argument("--download-test", action="store_true",
                   help="download ONE clip of the bot's own account (never other Trees'), "
                        "check it with ffprobe and delete it; the file is never kept")
    return p.parse_args(argv)


if __name__ == "__main__":
    asyncio.run(main(parse_args(sys.argv[1:])))
