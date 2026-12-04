"""
One member's whole history, on demand: Infinite (back to Nov 2021) and Halo 5.

    python member_history.py --gamertag "cam 680" --minutes 150

Used by "Add member" (after its 90-day backfill) and by the Database task "member-history"
(for a member whose gamertag was fixed in the sheet, or one added before this existed).
It does not need HISTORY_BACKFILL nor the scheduler: it pages only this member's history.

Steps, all resumable (run it again and it carries on where it stopped):
  1) Infinite: history.scan for this member alone (a new XUID starts at 0, so a fixed
     gamertag is scanned from scratch), then history.fill until the queue is empty. The fill
     recomputes the game nights of the dates it touched, as in the scheduled blocks.
  2) Halo 5 (needs HALO5_API_KEY): service record and Spartan images, the match history,
     then the /halo5 snapshot is rebuilt.
  3) Wingmen refresh, so a member found among the allies leaves that list.

Environment: DATABASE_URL, HALO5_API_KEY plus the same Halo / Google variables as ingest.py.
"""

import argparse
import asyncio
import os
import sys

import db

H5_RESERVE_MIN = 15          # minutes kept for Halo 5 and the wrap-up


def log(msg):
    print(msg, flush=True)


def norm(gamertag):
    return "".join(c for c in str(gamertag or "").lower() if c.isalnum())


def find_member(members, gamertag):
    """(xuid, gamertag as in the sheet) of `gamertag` among {xuid: gamertag}, or (None, None).
    Case and spaces do not matter."""
    key = norm(gamertag)
    for x, gt in members.items():
        if norm(gt) == key:
            return str(x), gt
    return None, None


def complete(state):
    return state["scan_done"] and state["queued_pending"] == 0 and state["h5_done"]


def describe(gamertag, state, h5_skipped=False):
    inf = ("complete" if state["scan_done"] and state["queued_pending"] == 0 else
           f"scan {'done' if state['scan_done'] else 'not finished'} "
           f"({state['scan_pages']} pages), {state['queued_pending']:,} matches still queued")
    h5 = ("skipped (no HALO5_API_KEY)" if h5_skipped and not state["h5_done"] else
          f"complete ({state['h5_matches']:,} matches)" if state["h5_done"] else
          f"not finished ({state['h5_matches']:,} matches so far)")
    return f"{gamertag}: Infinite {inf}; Halo 5 {h5}"


async def infinite(client, members, xuid, gamertag, minutes):
    """Scan this member's history, then fill the queue, within `minutes`."""
    import history
    clock = history.Clock(minutes)
    target = {xuid: gamertag}
    while clock.left() > 60:
        st = db.member_history_state(xuid)
        if st["scan_done"] and st["queued_pending"] == 0:
            break
        left = clock.left() / 60
        pages = 0
        if not st["scan_done"]:
            pages = (await history.scan(client, target, left / 2))["pages"]
        out = await history.fill(client, members, clock.left() / 60)
        if not pages and not out["fetched"] and not out["already"]:
            break                       # no progress: Halo errors; the next run retries


def halo5_part(xuid, gamertag, minutes):
    """Returns False when there is no Halo 5 key (step skipped)."""
    import halo5
    key = next((os.environ.get(v) for v in halo5.KEY_VARS if os.environ.get(v)), "")
    if not key:
        log("No HALO5_API_KEY: Halo 5 skipped.")
        return False
    api = halo5.Halo5(key)
    me = [(int(xuid), gamertag)]
    found, _missing = halo5.sync(api, me)
    if not found:
        log(f"{gamertag}: no Halo 5 service record (never played it, or another gamertag there)")
    out = halo5.history(api, me, max(minutes, 5))
    for e in out["errors"]:
        log(f"  Halo 5: {e}")
    halo5.rebuild()
    log(f"{api.calls} Halo 5 API calls ({api.throttled} throttled)")
    return True


async def main(args):
    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth
    import history
    import wingmen
    from records_updater import resolve_members

    clock = history.Clock(args.minutes)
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
        if not members:
            raise SystemExit("The members list is empty (Sheets problem?): nothing done.")
        db.sync_players(members)
        xuid, gamertag = find_member(members, args.gamertag)
        if not xuid:
            raise SystemExit(f"'{args.gamertag}' is not in the members sheet (or Xbox did not "
                             "find it). Fix the sheet first.")
        log(f"{gamertag}: xuid {xuid}")
        await infinite(client, members, xuid, gamertag,
                       max(clock.left() / 60 - H5_RESERVE_MIN, 1))
        h5 = halo5_part(xuid, gamertag, clock.left() / 60 - 3)
        await wingmen.refresh(client)
    import tree_since
    tree_since.refresh()            # the new matches can move their (and others') join date
    st = db.member_history_state(xuid)
    text = describe(gamertag, st, h5_skipped=not h5)
    if not complete(st):
        text += ". Not finished yet: run member-history again with the same gamertag."
    log(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"### Member history\n\n{text}\n")


def parse_args(argv):
    p = argparse.ArgumentParser(description="One member's full history (Infinite + Halo 5)")
    p.add_argument("--gamertag", required=True)
    p.add_argument("--minutes", type=float, default=100, help="time budget of this run")
    return p.parse_args(argv)


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("member_history.py needs Python 3.11+ (SPNKr)")
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    arguments = parse_args(sys.argv[1:])
    if not arguments.gamertag.strip():
        sys.exit("--gamertag is empty")
    try:
        asyncio.run(main(arguments))
    finally:
        db.close()
