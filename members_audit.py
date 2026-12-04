"""
Members audit (read only): finds members that look badly registered.

    python members_audit.py              # Database workflow, task "members-audit"

Why: a member whose gamertag is misspelled in the sheet still resolves if that name exists on
Xbox, but to SOMEONE ELSE's account. Then the bot stores a stranger's games, the real person
shows up in /wingmen as an ally and gets no "since" in /halo5 (it happened with "cam608" for
"cam 680"). The audit lists, for every member:
  - gamertags of the sheet that Xbox does not find (they never reach the database);
  - the gamertag Xbox has now for the stored XUID, when it differs from the sheet (renamed);
  - group games in Infinite (2+ members on the same team) and in Halo 5, and whether each
    full history is complete;
  - for the suspicious ones, allies from /wingmen with a similar name (same letters, or close),
    the likely real account.
It changes nothing (only the "XUIDs" cache sheet, like every run): fixes go to the sheet by
hand, then run "member-history" for that person.

Environment: DATABASE_URL plus the same Halo / Google variables as ingest.py.
  AUDIT_FEW_GROUP_GAMES  (optional, default 5) fewer Infinite group games than this = suspicious
"""

import asyncio
import difflib
import os
import sys

import db

FEW = int(os.getenv("AUDIT_FEW_GROUP_GAMES") or 5)
USERS_BATCH = 50


def log(msg):
    print(msg, flush=True)


# ==============================
# Pure helpers (tested without Halo or a database)
# ==============================
def norm(gamertag):
    """'Cam 680' -> 'cam680': how Xbox compares gamertags (case and spaces do not matter)."""
    return "".join(c for c in str(gamertag or "").lower() if c.isalnum())


def similar(a, b, ratio=0.8):
    """Same letters in another order ('cam608' / 'cam 680') or a close spelling. A name is
    never similar to itself."""
    na, nb = norm(a), norm(b)
    if not na or not nb or na == nb:
        return False
    if sorted(na) == sorted(nb):
        return True
    return difflib.SequenceMatcher(None, na, nb).ratio() >= ratio


def flags(row, xbox_name=None, looked_up=False, few=None):
    """[(level, text)] for one member. level 'check' = probably wrong; 'info' = worth knowing.
    row: db.members_audit_stats() entry; xbox_name: the gamertag Xbox has now for its XUID."""
    few = FEW if few is None else few
    out = []
    if looked_up and not xbox_name:
        out.append(("check", "Xbox did not return a profile for this XUID"))
    elif xbox_name and norm(xbox_name) != norm(row["gamertag"]):
        out.append(("check", f"on Xbox this XUID is now '{xbox_name}' (renamed?)"))
    if row["inf_group"] == 0:
        out.append(("check", "no group games in Infinite"))
    elif row["inf_group"] < few:
        out.append(("check", f"only {row['inf_group']} group games in Infinite"))
    if not row["scan_done"]:
        out.append(("info", "Infinite full history not complete"))
    if not row["h5_scanned"] or not row["h5_scan_done"]:
        out.append(("info", "Halo 5 history not read yet"))
    elif row["h5_games"] == 0:
        out.append(("info", "no Halo 5 history"))
    elif row["h5_group"] == 0:
        out.append(("info", "Halo 5 history, but no games with other Trees"))
    return out


def suspicious(fl):
    return any(level == "check" for level, _ in fl)


def suggestions(gamertag, allies, top=3):
    """Allies with a name similar to `gamertag`, most games first.
    allies: [{xuid, gamertag, games}]"""
    hits = [a for a in allies if a.get("gamertag") and similar(gamertag, a["gamertag"])]
    return sorted(hits, key=lambda a: -a["games"])[:top]


def report(stats, xbox, looked_up, allies, not_found=(), few=None):
    """Markdown report. Returns (text, number of members to check)."""
    lines, checks = [], 0
    if not_found:
        lines += ["#### Sheet gamertags Xbox does not find (not in the database)", ""]
        for gt in not_found:
            hint = suggestions(gt, allies)
            extra = ("; similar allies: " + ", ".join(
                f"{a['gamertag']} ({a['games']} games, xuid {a['xuid']})" for a in hint)
            ) if hint else ""
            lines.append(f"- **{gt}**{extra}")
            checks += 1
        lines.append("")
    rows = []
    for r in stats:
        fl = flags(r, xbox.get(r["xuid"]), looked_up, few)
        rows.append((r, fl))
    bad = [(r, fl) for r, fl in rows if suspicious(fl)]
    checks += len(bad)
    lines += [f"#### To check ({len(bad)})", ""]
    if not bad:
        lines.append("Nothing suspicious.")
    for r, fl in bad:
        lines.append(f"- **{r['gamertag']}** (xuid {r['xuid']}): "
                     + "; ".join(t for _, t in fl))
        for a in suggestions(r["gamertag"], allies):
            lines.append(f"  - similar ally: **{a['gamertag']}**, {a['games']} group games, "
                         f"xuid {a['xuid']}")
    lines += ["", "#### Every member", "",
              "| Member | Infinite games | group | last | full history | Halo 5 games | "
              "H5 group | first H5 group day | notes |",
              "|---|---:|---:|---|---|---:|---:|---|---|"]
    for r, fl in rows:
        last = f"{r['inf_last']:%Y-%m-%d}" if r["inf_last"] else "-"
        first = f"{r['h5_first_group']:%Y-%m-%d}" if r["h5_first_group"] else "-"
        mark = "⚠️ " if suspicious(fl) else ""
        notes = "; ".join(t for _, t in fl) or "-"
        lines.append(f"| {mark}{r['gamertag']} | {r['inf_games']:,} | {r['inf_group']:,} | {last} "
                     f"| {'yes' if r['scan_done'] else 'no'} | {r['h5_games']:,} | "
                     f"{r['h5_group']:,} | {first} | {notes} |")
    return "\n".join(lines), checks


def write_summary(text):
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"### Members audit\n\n{text}\n")


# ==============================
# Halo and database
# ==============================
async def xbox_names(client, xuids):
    """{xuid str: current gamertag}. Returns (names, looked_up) where looked_up is False when
    Xbox could not be asked at all (then no 'missing profile' flags are raised)."""
    from records_updater import api, short_err
    names, ok = {}, False
    xuids = [str(x) for x in xuids]
    for i in range(0, len(xuids), USERS_BATCH):
        try:
            users = await api(client.profile.get_users_by_id, xuids[i:i + USERS_BATCH])
            ok = True
        except Exception as e:
            log(f"(could not read Xbox profiles: {short_err(e)})")
            return {}, False
        for u in users:
            names[str(u.xuid)] = u.gamertag
    return names, ok


def allies_list():
    """Non-members who played on our side (Wingmen data, last WANTED_DAYS days) with a known
    gamertag: [{xuid, gamertag, games}]."""
    import wingmen
    aggs, profiles, _hon, _base = wingmen.compute()
    out = []
    for x, a in aggs.items():
        gt = (profiles.get(x) or {}).get("gamertag")
        if gt:
            out.append({"xuid": x, "gamertag": gt, "games": a["games"]})
    return out


async def main():
    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth
    import sheets
    from records_updater import resolve_members

    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        client = HaloInfiniteClient(session=session,
                                    spartan_token=player.spartan_token.token,
                                    clearance_token=player.clearance_token.token,
                                    requests_per_second=4)
        sheet = sheets.member_gamertags(use_cache=False)
        members = await resolve_members(client)
        found = {norm(gt) for gt in members.values()}
        not_found = [gt for gt in sheet if norm(gt) not in found]
        stats = db.members_audit_stats()
        xbox, looked_up = await xbox_names(client, [r["xuid"] for r in stats])
    try:
        allies = allies_list()
    except Exception as e:
        log(f"(could not read the Wingmen allies: {e!r})")
        allies = []
    text, checks = report(stats, xbox, looked_up, allies, not_found)
    log(text)
    write_summary(text)
    log(f"\n{len(stats)} members in the database, {len(sheet)} in the sheet; "
        f"{checks} to check. Nothing was changed.")


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("members_audit.py needs Python 3.11+ (SPNKr)")
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    try:
        asyncio.run(main())
    finally:
        db.close()
