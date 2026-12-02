"""
Read-only probe of the official Halo 5: Guardians API (Phase A of the Halo 5 portal).
Host: s3publicapis.azure-api.net (the old www.haloapi.com still answers Stats/Profile but
returns 401 for Metadata).

    python halo5_probe.py                              # members from the players table
    python halo5_probe.py --gamertags "Hidan MX,Verlock"   # without a database
    python halo5_probe.py --history-max-pages 400 --profiles 3

It never writes to the database and never stores matches. It answers:
  1. Which members have Halo 5 data (Arena and Warzone service records, batched).
  2. How deep Hidan MX's match history goes (pages of 25, newest first, counted in memory
     only; favourite maps and modes come from the same pages for free).
  3. Whether the Spartan render and emblem endpoints work (2-3 members).
  4. How many API calls it all cost.

Key: HALO5_API_KEY (GitHub secret). On Render the names are HALO5_API_KEY_primary and
HALO5_API_KEY_secondary; any of them works. The key goes only in the
Ocp-Apim-Subscription-Key header: it is never printed, logged or written to the report.

Limit: 10 requests every 10 s per key. The client spaces calls under that (sliding window)
and retries 429 / 5xx with backoff (Retry-After when the API sends it).

Output: log lines, a Markdown summary (GITHUB_STEP_SUMMARY when set) and a JSON report
(--out, default halo5_probe.json) with no key in it.
"""

import argparse
import json
import os
import re
import sys
import time
from collections import Counter, deque
from datetime import datetime, timezone
from urllib.parse import quote

import requests

BASE = os.environ.get("HALO5_API_BASE") or "https://s3publicapis.azure-api.net"  # portal host since the Feb 2024 migration
PAGE = 25
BATCH = 32                 # gamertags per service-record call (documented maximum)
ALWAYS = "Hidan MX"        # always probed, even without a database
KEY_VARS = ("HALO5_API_KEY", "HALO5_API_KEY_primary", "HALO5_API_KEY_secondary")


def log(msg):
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}", flush=True)


# ==============================
# Pure helpers (tested without the API)
# ==============================
_DUR = re.compile(r"^P(?:(?P<d>\d+(?:\.\d+)?)D)?(?:T(?:(?P<h>\d+(?:\.\d+)?)H)?"
                  r"(?:(?P<m>\d+(?:\.\d+)?)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$")


def iso_hours(value):
    """ISO 8601 duration ('P3DT4H5M6.7S') -> hours (float). Bad or empty -> 0."""
    m = _DUR.match(str(value or ""))
    if not m or value in ("P", "PT"):
        return 0.0
    g = {k: float(v) if v else 0.0 for k, v in m.groupdict().items()}
    return g["d"] * 24 + g["h"] + g["m"] / 60 + g["s"] / 3600


def batches(items, size=BATCH):
    return [items[i:i + size] for i in range(0, len(items), size)]


def h5_gamertag(gt):
    """Halo 5 only knows classic gamertags: drop a modern '#1234' suffix."""
    return re.sub(r"#\d+$", "", str(gt or "")).strip()


def kd(kills, deaths):
    return round(kills / deaths, 2) if deaths else float(kills or 0)


def pct(part, whole):
    return round(100 * part / whole, 1) if whole else 0.0


def mode_summary(stats, names=None, medal_names=None, top_medals=3):
    """Flattens ArenaStats / WarzoneStat into the numbers the portal would use."""
    names = names or {}
    medal_names = medal_names or {}
    if not stats:
        return None
    games = stats.get("TotalGamesCompleted") or 0
    wins = stats.get("TotalGamesWon") or 0
    kills = stats.get("TotalKills") or 0
    deaths = stats.get("TotalDeaths") or 0
    weapon = stats.get("WeaponWithMostKills") or {}
    wid = str(((weapon.get("WeaponId") or {}).get("StockId")) or "")
    medals = sorted(stats.get("MedalAwards") or [], key=lambda m: -(m.get("Count") or 0))
    return {
        "games": games, "wins": wins, "win_pct": pct(wins, games),
        "kills": kills, "deaths": deaths, "assists": stats.get("TotalAssists") or 0,
        "kd": kd(kills, deaths), "hours": round(iso_hours(stats.get("TotalTimePlayed")), 1),
        "top_weapon": {"id": wid, "name": names.get(wid) or (wid or None),
                       "kills": weapon.get("TotalKills") or 0} if wid else None,
        "top_medals": [{"id": str(m.get("MedalId")),
                        "name": medal_names.get(str(m.get("MedalId"))) or str(m.get("MedalId")),
                        "count": m.get("Count") or 0} for m in medals[:top_medals]],
    }


def summarize_record(entry, weapon_names=None, medal_names=None, mode_key="ArenaStats"):
    """One entry of a service-record batch -> {found, gamertag, spartan_rank, stats}."""
    ok = entry.get("ResultCode") == 0 and entry.get("Result")
    if not ok:
        return {"query": entry.get("Id"), "found": False, "code": entry.get("ResultCode")}
    res = entry["Result"]
    pid = res.get("PlayerId") or {}
    return {"query": entry.get("Id"), "found": True,
            "gamertag": pid.get("Gamertag") or entry.get("Id"),
            "spartan_rank": res.get("SpartanRank"), "xp": res.get("Xp"),
            "stats": mode_summary(res.get(mode_key), weapon_names, medal_names)}


def match_date(m):
    raw = ((m.get("MatchCompletedDate") or {}).get("ISO8601Date")) or ""
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def history_summary(dates, maps, modes, map_names=None, mode_names=None, top=5):
    map_names, mode_names = map_names or {}, mode_names or {}
    dates = [d for d in dates if d]
    per_year = dict(sorted(Counter(d.year for d in dates).items()))
    return {
        "matches": len(dates),
        "newest": max(dates).isoformat() if dates else None,
        "oldest": min(dates).isoformat() if dates else None,
        "per_year": per_year,
        "top_maps": [{"id": k, "name": map_names.get(k) or k, "matches": n}
                     for k, n in Counter(maps).most_common(top) if k],
        "top_modes": [{"id": k, "name": mode_names.get(k) or k, "matches": n}
                      for k, n in Counter(modes).most_common(top) if k],
    }


def api_message(resp, limit=200):
    """The API's own error text (e.g. why a 401), trimmed; never echoes headers."""
    try:
        body = resp.json()
        msg = body.get("message") or body.get("Message") if isinstance(body, dict) else None
    except Exception:
        msg = None
    if not msg:
        msg = getattr(resp, "text", "") or ""
    msg = " ".join(str(msg).split())[:limit]
    return f" ({msg})" if msg else ""


# ==============================
# API client: rate limit + backoff, key only in the header
# ==============================
class Halo5:
    def __init__(self, key, per_window=10, window=10.0, max_tries=6, session=None,
                 sleep=time.sleep, clock=time.monotonic):
        if not key:
            raise SystemExit("No Halo 5 key: set HALO5_API_KEY (or HALO5_API_KEY_primary).")
        self.s = session or requests.Session()
        self.s.headers["Ocp-Apim-Subscription-Key"] = key
        self.s.headers["Accept-Language"] = "en"
        self.per_window, self.window, self.max_tries = per_window, window, max_tries
        self.sleep, self.clock = sleep, clock
        self.sent = deque()
        self.calls = 0          # every HTTP request sent to haloapi.com
        self.throttled = 0      # 429 answers
        self.retries = 0

    def _wait_slot(self):
        while True:
            now = self.clock()
            while self.sent and now - self.sent[0] >= self.window:
                self.sent.popleft()
            if len(self.sent) < self.per_window:
                self.sent.append(now)
                return
            self.sleep(self.window - (now - self.sent[0]) + 0.05)

    def get(self, path, params=None, redirects=True):
        """Response (any status < 500 except 429). Raises after max_tries."""
        url = BASE + path
        for attempt in range(1, self.max_tries + 1):
            self._wait_slot()
            self.calls += 1
            try:
                r = self.s.get(url, params=params, timeout=30, allow_redirects=redirects)
            except requests.RequestException as e:
                err = type(e).__name__
                r = None
            if r is not None and r.status_code != 429 and r.status_code < 500:
                return r
            if r is not None and r.status_code == 429:
                self.throttled += 1
            self.retries += 1
            wait = 2 ** attempt
            if r is not None:
                try:
                    wait = max(wait, float(r.headers.get("Retry-After", 0)))
                except ValueError:
                    pass
                err = f"HTTP {r.status_code}"
            if attempt == self.max_tries:
                raise RuntimeError(f"{path}: {err} after {attempt} tries")
            log(f"  {path}: {err}, retry {attempt} in {wait:.0f} s")
            self.sleep(min(wait, 60))

    def json(self, path, params=None):
        r = self.get(path, params)
        if r.status_code != 200:
            msg = api_message(r)
            key = self.s.headers.get("Ocp-Apim-Subscription-Key")
            if key:
                msg = msg.replace(key, "***")
            raise RuntimeError(f"{path}: HTTP {r.status_code}{msg}")
        return r.json()


# ==============================
# Probe steps
# ==============================
def metadata(api):
    """id -> name for weapons, medals, maps and game base variants (4 calls)."""
    out = {}
    for key, path in (("weapons", "/metadata/h5/metadata/weapons"),
                      ("medals", "/metadata/h5/metadata/medals"),
                      ("maps", "/metadata/h5/metadata/maps"),
                      ("modes", "/metadata/h5/metadata/game-base-variants")):
        try:
            out[key] = {str(x.get("id")): x.get("name") for x in api.json(path)}
        except Exception as e:
            log(f"metadata {key}: {e}")
            out[key] = {}
    return out


def service_records(api, gamertags, mode, meta):
    path = f"/stats/h5/servicerecords/{mode}"
    key = "ArenaStats" if mode == "arena" else "WarzoneStat"
    rows = []
    for chunk in batches(gamertags):
        data = api.json(path, {"players": ",".join(chunk)})
        for entry in data.get("Results") or []:
            rows.append(summarize_record(entry, meta["weapons"], meta["medals"], key))
    return rows


def history(api, gamertag, max_pages, meta):
    dates, maps, modes, pages, t0 = [], [], [], 0, time.monotonic()
    path = f"/stats/h5/players/{quote(gamertag)}/matches"
    end_reached = False
    for page in range(max_pages):
        data = api.json(path, {"start": page * PAGE, "count": PAGE})
        pages += 1
        results = data.get("Results") or []
        for m in results:
            dates.append(match_date(m))
            maps.append(str(m.get("MapId") or ""))
            modes.append(str(m.get("GameBaseVariantId") or ""))
        if pages % 20 == 0 and dates:
            log(f"  {pages} pages, {len(dates)} matches, oldest so far "
                f"{min(d for d in dates if d):%Y-%m-%d}")
        if len(results) < PAGE:
            end_reached = True
            break
    summary = history_summary(dates, maps, modes, meta["maps"], meta["modes"])
    summary.update(pages=pages, end_reached=end_reached,
                   minutes=round((time.monotonic() - t0) / 60, 1))
    return summary


def profile_images(api, gamertag):
    """Checks spartan + emblem: the API answers 302 to an image URL (no key in it)."""
    out = {}
    for kind, params in (("spartan", {"size": 256, "crop": "full"}), ("emblem", {"size": 256})):
        r = api.get(f"/profile/h5/profiles/{quote(gamertag)}/{kind}", params, redirects=False)
        loc = r.headers.get("Location")
        item = {"status": r.status_code, "url": loc}
        if loc:
            try:
                img = requests.get(loc, timeout=30)
                item.update(image_status=img.status_code,
                            content_type=img.headers.get("Content-Type"),
                            kb=round(len(img.content) / 1024, 1))
            except requests.RequestException as e:
                item["image_error"] = type(e).__name__
        out[kind] = item
    return out


def members_from_db():
    import db
    with db.connect_direct(timeout=15) as conn:
        rows = conn.execute("SELECT gamertag FROM players WHERE active ORDER BY lower(gamertag)"
                            ).fetchall()
    return [r[0] for r in rows]


def md_report(rep):
    """Markdown summary for the Actions run page."""
    a = {str(r["query"]).lower(): r for r in rep["arena"]}
    w = {str(r["query"]).lower(): r for r in rep["warzone"]}
    lines = ["# Halo 5 probe", "",
             f"Members probed: **{len(rep['queried'])}** · with Halo 5 data: "
             f"**{len(rep['found'])}** · API calls: **{rep['calls']}** "
             f"(429: {rep['throttled']}, retries: {rep['retries']}) · "
             f"{rep['minutes']} min", "",
             "| Gamertag | SR | Arena games | Win % | K/D | Hours | Warzone games | WZ hours | "
             "Top weapon | Top medal |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for q in rep["queried"]:
        ar, wz = a.get(q.lower()) or {}, w.get(q.lower()) or {}
        if not ar.get("found") and not wz.get("found"):
            lines.append(f"| {q} | — not found — | | | | | | | | |")
            continue
        s, z = ar.get("stats") or {}, wz.get("stats") or {}
        weapon = (s.get("top_weapon") or {}).get("name") or ""
        medal = (s.get("top_medals") or [{}])[0].get("name", "") if s.get("top_medals") else ""
        lines.append(f"| {ar.get('gamertag', q)} | {ar.get('spartan_rank', '')} | "
                     f"{s.get('games', '')} | {s.get('win_pct', '')} | {s.get('kd', '')} | "
                     f"{s.get('hours', '')} | {z.get('games', '')} | {z.get('hours', '')} | "
                     f"{weapon} | {medal} |")
    h = rep.get("history")
    if h:
        lines += ["", f"## Match history of {h['gamertag']}",
                  f"{h['matches']} matches in {h['pages']} pages "
                  f"({'end reached' if h['end_reached'] else 'stopped at the page limit'}), "
                  f"oldest {h['oldest']}, newest {h['newest']}.", "",
                  "Per year: " + ", ".join(f"{y}: {n}" for y, n in h["per_year"].items()), "",
                  "Top maps: " + ", ".join(f"{m['name']} ({m['matches']})" for m in h["top_maps"]),
                  "", "Top modes: " + ", ".join(f"{m['name']} ({m['matches']})"
                                                for m in h["top_modes"])]
    if rep.get("profiles"):
        lines += ["", "## Profile images", "| Gamertag | Spartan | Emblem |", "|---|---|---|"]
        for gt, p in rep["profiles"].items():
            cell = lambda x: (f"{x.get('status')} → {x.get('image_status', '-')} "
                              f"{x.get('content_type', '')} {x.get('kb', '')} KB")
            lines.append(f"| {gt} | {cell(p['spartan'])} | {cell(p['emblem'])} |")
    if rep.get("errors"):
        lines += ["", "## Errors"] + [f"- {e}" for e in rep["errors"]]
    return "\n".join(lines) + "\n"


def run(args, api=None):
    t0 = time.monotonic()
    key = next((os.environ.get(v) for v in KEY_VARS if os.environ.get(v)), "")
    api = api or Halo5(key)
    errors = []

    if args.gamertags:
        members = [g.strip() for g in args.gamertags.split(",") if g.strip()]
    else:
        try:
            members = members_from_db()
            log(f"{len(members)} active members in the players table")
        except Exception as e:
            log(f"players table not available ({type(e).__name__}); probing {ALWAYS} only")
            errors.append(f"players table: {type(e).__name__}")
            members = []
    queried = []
    for gt in [ALWAYS] + members:
        g = h5_gamertag(gt)
        if g and g.lower() not in {q.lower() for q in queried}:
            queried.append(g)

    meta = metadata(api)
    log(f"Metadata: {len(meta['weapons'])} weapons, {len(meta['medals'])} medals, "
        f"{len(meta['maps'])} maps, {len(meta['modes'])} modes")

    arena, warzone = [], []
    for mode, bucket in (("arena", arena), ("warzone", warzone)):
        try:
            bucket.extend(service_records(api, queried, mode, meta))
        except Exception as e:
            log(f"{mode} service records: {e}")
            errors.append(f"{mode} service records: {e}")
    hit = {str(r["query"]).lower() for r in arena + warzone if r.get("found")}
    found = [q for q in queried if q.lower() in hit]
    missing = [q for q in queried if q.lower() not in hit]
    for r in arena:
        if r.get("found") and r.get("stats"):
            s = r["stats"]
            log(f"  {r['gamertag']}: SR {r['spartan_rank']}, arena {s['games']} games, "
                f"{s['win_pct']}% wins, K/D {s['kd']}, {s['hours']} h")
    log(f"With Halo 5 data: {len(found)} of {len(queried)}. Not found: {', '.join(missing) or '-'}")

    hist = None
    if args.history_max_pages > 0:
        log(f"Paging the match history of {ALWAYS} (in memory only)...")
        try:
            hist = history(api, ALWAYS, args.history_max_pages, meta)
            hist["gamertag"] = ALWAYS
            log(f"History: {hist['matches']} matches, {hist['pages']} pages, "
                f"oldest {hist['oldest']}, newest {hist['newest']}, "
                f"end reached: {hist['end_reached']}")
        except Exception as e:
            log(f"history: {e}")
            errors.append(f"history: {e}")

    profiles = {}
    for gt in ([ALWAYS] + [f for f in found if f.lower() != ALWAYS.lower()])[:args.profiles]:
        try:
            profiles[gt] = profile_images(api, gt)
            log(f"  profile {gt}: spartan {profiles[gt]['spartan'].get('status')}, "
                f"emblem {profiles[gt]['emblem'].get('status')}")
        except Exception as e:
            errors.append(f"profile {gt}: {e}")

    rep = {"generated": datetime.now(timezone.utc).isoformat(), "queried": queried,
           "found": found, "missing": missing, "arena": arena, "warzone": warzone,
           "history": hist, "profiles": profiles, "errors": errors,
           "calls": api.calls, "throttled": api.throttled, "retries": api.retries,
           "minutes": round((time.monotonic() - t0) / 60, 1)}
    log(f"Done: {api.calls} API calls ({api.throttled} throttled), {rep['minutes']} min")
    return rep


def parse_args(argv):
    p = argparse.ArgumentParser(description="Read-only Halo 5 API probe")
    p.add_argument("--gamertags", default="", help="comma separated (default: players table)")
    p.add_argument("--history-max-pages", type=int, default=600,
                   help="pages of 25 of Hidan MX's history (0 = skip)")
    p.add_argument("--profiles", type=int, default=3, help="members whose images to check")
    p.add_argument("--out", default="halo5_probe.json")
    return p.parse_args(argv)


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    report = run(args)
    with open(args.out, "w") as f:
        json.dump(report, f, indent=2, default=str)
    md = md_report(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(md)
    print(md)
    if not report["found"]:
        sys.exit("No member had Halo 5 data: check the key and the gamertags.")
