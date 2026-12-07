"""Halo: MCC matches and service records from Halo Waypoint, saved into Postgres (migration 020).

The Waypoint MCC API keeps only each player's last ~100 matches, so every ingestion run
(ingest.py, after the Infinite matches) saves what is new; nothing older can be fetched later.

    python mcc.py                       # all active members (own Halo login)
    python mcc.py --gamertag "Hidan MX"
    python mcc.py --status              # what is stored (Database task mcc-status)

Per member: matches pages of 20, newest first; it stops at the first page that holds a match
already stored (or after MCC_MAX_PAGES, default 5 = the whole ~100). The service record is
refreshed once a day. Endpoints are the ones the Waypoint site uses (not a documented API):
  {BASE}/users/gt(<gamertag>)/matches?page=N&pageSize=20
  {BASE}/users/gt(<gamertag>)/service-record
It never raises out of ingest(): a failure is logged and the Infinite ingestion goes on.
MCC_INGEST=0 turns it off.
"""

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import time
from urllib.parse import quote

import requests

import db

BASE = os.environ.get("MCC_API_BASE") or "https://mccapi.svc.halowaypoint.com/hmcc"
PAGE_SIZE = 20
DELAY_S = 1.0
SERVICE_RECORD_HOURS = 20
INT_FIELDS = {"map_id": "mapId", "category_id": "gameCategoryId", "duration_s": "durationSeconds",
              "standing": "standing", "score": "score", "kills": "kills", "deaths": "deaths",
              "assists": "assists", "headshots": "headshots", "medals": "medals"}


def log(msg):
    print(f"[{dt.datetime.now():%H:%M:%S}] mcc: {msg}", flush=True)


def enabled():
    return os.environ.get("MCC_INGEST", "1").strip() not in ("0", "false", "no", "off")


def max_pages():
    try:
        return max(1, int(os.environ.get("MCC_MAX_PAGES") or 5))
    except ValueError:
        return 5


# ==============================
# Parsing (pure)
# ==============================
def match_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("matches", "Matches", "results", "items"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def _int(v):
    try:
        return int(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def parse_match(m):
    """A Waypoint match → row dict, or None when it has no usable time or title."""
    if not isinstance(m, dict):
        return None
    raw, title = m.get("datePlayed"), m.get("haloTitleId")
    if not raw or not title:
        return None
    try:
        played = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if played.tzinfo is None:
        played = played.replace(tzinfo=dt.timezone.utc)
    row = {"played_at": played, "title": str(title),
           "won": m["won"] if isinstance(m.get("won"), bool) else None, "data": m}
    row.update({col: _int(m.get(key)) for col, key in INT_FIELDS.items()})
    return row


# ==============================
# Network
# ==============================
class Waypoint:
    def __init__(self, token, session=None, delay=DELAY_S):
        self.token, self.s, self.delay = token, session or requests.Session(), delay

    def get(self, path, tries=4):
        """(status, json or None)."""
        status = None
        for attempt in range(tries):
            time.sleep(self.delay)
            try:
                r = self.s.get(BASE + path, timeout=60, headers={
                    "x-343-authorization-spartan": self.token, "Accept": "application/json",
                    "User-Agent": "treebot"})
            except requests.RequestException as e:
                status = f"error {type(e).__name__}"
                time.sleep(3 * 2 ** attempt)
                continue
            status = r.status_code
            if status in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(float(r.headers.get("Retry-After") or 3 * 2 ** attempt))
                continue
            try:
                return status, r.json()
            except ValueError:
                return status, None
        return status, None

    def matches(self, gamertag, page):
        return self.get(f"/users/gt({quote(gamertag)})/matches?page={page}&pageSize={PAGE_SIZE}")

    def service_record(self, gamertag):
        return self.get(f"/users/gt({quote(gamertag)})/service-record")


def ingest_member(api, xuid, gamertag, pages=None, now=None):
    """Saves a member's new matches (and the daily service record). Returns (new, status)."""
    pages = pages or max_pages()
    known = db.mcc_played_times(xuid)
    new, status = 0, 200
    for page in range(1, pages + 1):
        status, body = api.matches(gamertag, page)
        if status != 200:
            break
        rows = [r for r in (parse_match(m) for m in match_list(body)) if r]
        if not rows:
            break
        fresh = [r for r in rows if r["played_at"] not in known]
        new += db.save_mcc_matches(xuid, fresh)
        if len(fresh) < len(rows) or len(match_list(body)) < PAGE_SIZE:
            break                           # reached what was already stored, or the end
    if db.mcc_service_record_age_hours(xuid, now) >= SERVICE_RECORD_HOURS:
        sr_status, sr = api.service_record(gamertag)
        if sr_status == 200 and isinstance(sr, dict):
            db.save_mcc_service_record(xuid, sr)
    return new, status


def ingest(token, members=None, session=None, only=None):
    """All active members (or `only`, a gamertag). Never raises. Returns the number saved."""
    if not enabled():
        log("MCC_INGEST=0: skipped")
        return 0
    try:
        api = Waypoint(token, session)
        members = members if members is not None else db.active_players()
        if only:
            members = [(x, g) for x, g in members if g.lower() == only.lower()]
        total, failed = 0, []
        for xuid, gamertag in members:
            try:
                new, status = ingest_member(api, int(xuid), gamertag)
            except Exception as e:                      # one member never stops the rest
                new, status = 0, f"{type(e).__name__}: {e}"[:120]
            total += new
            if status != 200:
                failed.append(f"{gamertag} ({status})")
            if new:
                log(f"{gamertag}: {new} new")
        log(f"{total} new MCC matches from {len(members)} members"
            + (f"; failed: {', '.join(failed)}" if failed else ""))
        import mcc_site                 # nights, /mcc, calendar and Roots (never raises)
        mcc_site.refresh_after_ingest(total)
        return total
    except Exception as e:
        log(f"failed: {type(e).__name__}: {e}")
        return 0


async def _token():
    from aiohttp import ClientSession
    import halo_auth
    async with ClientSession() as session:
        player = await halo_auth.login(session)
        log(f"Halo session as {player.gamertag}")
        return player.spartan_token.token


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--gamertag", default=None)
    p.add_argument("--status", action="store_true", help="only print what is stored")
    args = p.parse_args(argv)
    if not db.enabled():
        log("DATABASE_URL is not set: skipping")
        return 0
    if args.status:
        counts = db.mcc_counts()
        for gt, (n, newest, oldest) in counts.items():
            print(f"{gt}: {n} matches · {oldest:%Y-%m-%d} → {newest:%Y-%m-%d %H:%M}Z")
        print(f"{sum(c[0] for c in counts.values())} MCC matches from {len(counts)} members")
        return 0
    ingest(asyncio.run(_token()), only=args.gamertag)
    return 0


if __name__ == "__main__":
    sys.exit(main())
