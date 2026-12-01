"""
Read-only probe of a member's full Halo match history (pilot for the full-history backfill).

    python history_probe.py --gamertag "Verlock"
    python history_probe.py --gamertag "Verlock" --sample 24 --max-pages 1000

It never writes to the database. It answers three questions before a full backfill:
  1. How far back does the match history go? (pages it all, newest first)
  2. Can old matches still be read with get_match_stats? (a sample spread across the years)
  3. How long does each kind of call take? (to size the scheduled blocks)

Environment: the same Halo / Google variables as ingest.py (members come from Sheets).
Requires Python 3.11+ (SPNKr).
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter

from records_updater import api, log, short_err

PAGE = 25


# ==============================
# Pure helpers (tested without Halo)
# ==============================
def per_year(start_times):
    """{year: matches}, oldest year first."""
    return dict(sorted(Counter(t.year for t in start_times).items()))


def spread_sample(items, n):
    """n items spread evenly from newest to oldest, always including both ends.
    `items` is ordered newest first (as the history comes)."""
    if n <= 0 or not items:
        return []
    if n >= len(items):
        return list(items)
    if n == 1:
        return [items[-1]]
    step = (len(items) - 1) / (n - 1)
    picked, seen = [], set()
    for i in range(n):
        idx = round(i * step)
        if idx not in seen:
            seen.add(idx)
            picked.append(items[idx])
    return picked



# ==============================
# Halo
# ==============================
async def full_history(client, xuid, max_pages):
    """[(match_id, start_time)] newest first, plus timing."""
    out, start, pages, t0 = [], 0, 0, time.monotonic()
    for _ in range(max_pages):
        page = await api(client.stats.get_match_history, xuid, start=start, count=PAGE,
                         match_type="all")
        pages += 1
        out.extend((str(m.match_id), m.match_info.start_time) for m in page.results)
        if pages % 40 == 0:
            log(f"  {pages} pages, {len(out)} matches, oldest so far "
                f"{out[-1][1]:%Y-%m-%d}" if out else f"  {pages} pages")
        if len(page.results) < PAGE:
            break
        start += PAGE
    else:
        log(f"  stopped at --max-pages {max_pages}: the history may go further back")
    return out, pages, time.monotonic() - t0


async def probe_matches(client, sample):
    """Fetches each sampled match; returns one result dict per match."""
    results = []
    for mid, when in sample:
        t0 = time.monotonic()
        try:
            stats = await api(client.stats.get_match_stats, mid)
            secs = time.monotonic() - t0
            size = len(json.dumps(stats.model_dump(mode="json"))) if hasattr(stats, "model_dump") else None
            results.append({"match": mid, "date": f"{when:%Y-%m-%d}", "ok": True,
                            "secs": round(secs, 2), "players": len(stats.players),
                            "json_kb": round(size / 1024, 1) if size else None})
        except Exception as e:
            results.append({"match": mid, "date": f"{when:%Y-%m-%d}", "ok": False,
                            "secs": round(time.monotonic() - t0, 2), "error": short_err(e)})
    return results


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
        target = [x for x, gt in members.items() if gt.lower() == args.gamertag.lower()]
        if not target:
            raise SystemExit(f"'{args.gamertag}' is not in the members list (Sheets).")
        xuid = target[0]

        log(f"Paging the full history of {args.gamertag} (read only)...")
        history, pages, h_secs = await full_history(client, xuid, args.max_pages)
        if not history:
            log("No matches in the history (private?).")
            return
        log(f"History: {len(history)} matches in {pages} pages, {h_secs:.0f} s "
            f"({h_secs / pages:.2f} s per page)")
        log(f"Newest {history[0][1]:%Y-%m-%d}, oldest {history[-1][1]:%Y-%m-%d}")
        for year, n in per_year([t for _, t in history]).items():
            log(f"  {year}: {n} matches")

        sample = spread_sample(history, args.sample)
        log(f"Reading {len(sample)} matches spread from newest to oldest...")
        results = await probe_matches(client, sample)
        for r in results:
            if r["ok"]:
                log(f"  {r['date']}  ok   {r['secs']:.2f} s  {r['players']} players  "
                    f"{r['json_kb']} KB")
            else:
                log(f"  {r['date']}  FAIL {r['secs']:.2f} s  {r['error']}")
        ok = [r for r in results if r["ok"]]
        failed = len(results) - len(ok)
        avg = sum(r["secs"] for r in ok) / len(ok) if ok else 0
        oldest_ok = min((r["date"] for r in ok), default="-")
        log(f"Match stats: {len(ok)} ok, {failed} failed, {avg:.2f} s average, "
            f"oldest readable {oldest_ok}")
        if ok:
            log(f"This member alone (if nobody else shared the matches): "
                f"~{len(history) * avg / 3600:.1f} h of match fetches, "
                f"plus {h_secs / 60:.0f} min of history paging")


def parse_args(argv):
    p = argparse.ArgumentParser(description="Read-only probe of one member's full history")
    p.add_argument("--gamertag", required=True)
    p.add_argument("--sample", type=int, default=24, help="matches to read (spread by date)")
    p.add_argument("--max-pages", type=int, default=1000, help="25 matches per page")
    return p.parse_args(argv)


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("history_probe.py needs Python 3.11+ (SPNKr)")
    asyncio.run(main(parse_args(sys.argv[1:])))
