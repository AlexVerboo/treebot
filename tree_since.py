"""
"Tree since": roughly when each member joined the group (read-only report for now).

    python tree_since.py report          # Database workflow, task "tree-since-report"

Why: /halo5's "since" is the first day someone shared a match with another Tree. One game is
enough, so people who met a Tree once in Halo 5 but joined in Infinite (ElPrimoJorge) look
like Halo 5 Trees. The group's start should need SUSTAINED play with the group of that time.

The rule (one per preset below), on Halo 5 and Infinite together, by day:
  - a group day for a member = a day they played a match with another member (Halo 5: same
    match, the API gives no teams; Infinite: same team, night date like the calendar);
  - the group grows in time order. The first member to play sustained with anyone starts it;
    after that a co-player only counts on days when they were already a Tree, so one early
    game with a newcomer cannot pull others in;
  - a member joins on the first day S such that in [S, S + window) they had `min_days`
    group days with Trees and played with `min_trees` different Trees.
Era = Halo 5 before Halo Infinite's launch (15 Nov 2021), else Infinite.

The report prints, per member, the first game with a Tree (Halo 5 and Infinite) and the date
and era each preset gives, with the evidence of the default one. Nothing is written: after the
review, the chosen rule will be stored in players and shown on the site.
"""

import argparse
import datetime as dt
import os
import sys
from bisect import bisect_left

import db

LAUNCH = dt.date(2021, 11, 15)                    # Halo Infinite multiplayer
NIGHT_SHIFT = dt.timedelta(hours=10)              # a night runs 16:00-10:00 Mexico City

# name: (window days, group days needed, different Trees needed)
PRESETS = {
    "A": (30, 3, 1),
    "B": (30, 3, 2),
    "C": (60, 5, 2),
}
DEFAULT = "B"


def log(msg):
    print(msg, flush=True)


# ==============================
# Pure helpers (tested without a database)
# ==============================
def night_date(start_time):
    """Calendar night of an Infinite match (before 10:00 Mexico City = the night before)."""
    return (start_time.astimezone(db.CDMX) - NIGHT_SHIFT).date()


def group_days(events):
    """events: [(day, [xuid, ...])] = one match with 2+ members (Halo 5: everyone in it;
    Infinite: one team). Returns {xuid: {day: set(co-player xuids)}}."""
    out = {}
    for day, xuids in events:
        xs = set(xuids)
        if len(xs) < 2:
            continue
        for x in xs:
            out.setdefault(x, {}).setdefault(day, set()).update(xs - {x})
    return out


def first_qualifying(days, since, window, min_days, min_trees):
    """First day S where, in [S, S + window), the member had `min_days` days with Trees and
    `min_trees` different Trees. A co-player counts on a day only if they were a Tree by then
    (since[c] <= day); with no Trees yet, anyone counts (the group's start).
    days: {day: set(co-players)}. Returns (S, evidence) or (None, None)."""
    founding = not since

    def trees_on(day):
        cos = days[day]
        return cos if founding else {c for c in cos if c in since and since[c] <= day}

    useful = [(d, t) for d in sorted(days) if (t := trees_on(d))]
    if not useful:
        return None, None
    dates = [d for d, _ in useful]
    span = dt.timedelta(days=window)
    for i, (start, _) in enumerate(useful):
        j = bisect_left(dates, start + span)
        if j - i < min_days:
            continue
        who = set().union(*(t for _, t in useful[i:j]))
        if len(who) >= min_trees:
            return start, {"days": j - i, "trees": sorted(who), "until": useful[j - 1][0]}
    return None, None


def tree_since(gdays, window, min_days, min_trees):
    """Grows the group in time order. Returns {xuid: (since, evidence)} for those who qualify."""
    since, evidence = {}, {}
    while True:
        best = None
        for x, days in gdays.items():
            if x in since:
                continue
            # the group's start: the first people to play sustained together, whoever they are
            need = min_trees if since else 1
            s, ev = first_qualifying(days, since, window, min_days, need)
            if s is not None and (best is None or s < best[1]):
                best = (x, s, ev)
        if best is None:
            break
        x, s, ev = best
        if not since:                   # founders: this member and who played those days too
            days = gdays[x]
            regulars = [c for c in ev["trees"]
                        if sum(1 for d, cos in days.items()
                               if s <= d <= ev["until"] and c in cos) >= min_days]
            for c in regulars:
                since[c] = s
                evidence[c] = dict(ev, trees=sorted({x} | set(ev["trees"]) - {c}),
                                   founder=True)
            ev = dict(ev, founder=True)
        since[x], evidence[x] = s, ev
    return {x: (since[x], evidence[x]) for x in since}


def era(day):
    if day is None:
        return None
    return "Halo 5" if day < LAUNCH else "Infinite"


def first_game(gdays, xuid, before=None, after=None):
    days = [d for d in (gdays.get(xuid) or {}) if (before is None or d < before)
            and (after is None or d >= after)]
    return min(days) if days else None


def report(members, h5_events, inf_events, presets=None, default=DEFAULT):
    """members: {xuid: gamertag}. Returns (markdown, rows)."""
    presets = presets or PRESETS
    gdays = group_days(list(h5_events) + list(inf_events))
    h5_only = group_days(h5_events)
    inf_only = group_days(inf_events)
    results = {name: tree_since(gdays, *p) for name, p in presets.items()}
    rows = []
    for x, gt in members.items():
        row = {"xuid": x, "gamertag": gt, "first_h5": first_game(h5_only, x),
               "first_inf": first_game(inf_only, x)}
        for name in presets:
            s, ev = results[name].get(x, (None, None))
            row[name] = s
            row[f"{name}_ev"] = ev
        rows.append(row)
    key = lambda r: (r[default] is None, r[default] or dt.date.max, r["gamertag"].lower())
    rows.sort(key=key)

    fmt = lambda d: f"{d:%Y-%m-%d}" if d else "-"
    names = {x: gt for x, gt in members.items()}
    lines = ["Presets (window days / group days / different Trees): "
             + ", ".join(f"**{n}** {w}/{k}/{t}" for n, (w, k, t) in presets.items())
             + f". Default: **{default}**.", "",
             "| Member | first game with a Tree (H5) | (Infinite) | "
             + " | ".join(f"{n}: since · era" for n in presets) + f" | evidence ({default}) |",
             "|---|---|---|" + "---|" * len(presets) + "---|"]
    for r in rows:
        cells = " | ".join(f"{fmt(r[n])} · {era(r[n]) or '-'}" for n in presets)
        ev = r[f"{default}_ev"]
        evs = (f"{ev['days']} days until {fmt(ev['until'])} with "
               + ", ".join(names.get(t, t) for t in ev["trees"][:5])
               + (f" +{len(ev['trees']) - 5}" if len(ev["trees"]) > 5 else "")) if ev else "-"
        lines.append(f"| {r['gamertag']} | {fmt(r['first_h5'])} | {fmt(r['first_inf'])} | "
                     f"{cells} | {evs} |")
    by_era = {}
    for r in rows:
        by_era.setdefault(era(r[default]) or "no date", []).append(r["gamertag"])
    lines += ["", f"With **{default}**: " + "; ".join(
        f"{k} {len(v)}" for k, v in sorted(by_era.items()))]
    return "\n".join(lines), rows


# ==============================
# Database
# ==============================
def load_events():
    """(members, h5_events, inf_events) of the active members, from the database only."""
    with db.connection() as conn:
        members = {str(x): gt for x, gt in conn.execute(
            "SELECT xuid, gamertag FROM players WHERE active").fetchall()}
        h5 = conn.execute(
            "SELECT m.day, array_agg(mp.xuid) FROM h5_match_players mp "
            "JOIN players p ON p.xuid = mp.xuid AND p.active "
            "JOIN h5_matches m ON m.match_id = mp.match_id "
            "GROUP BY mp.match_id, m.day HAVING count(*) >= 2").fetchall()
        inf = conn.execute(
            "SELECT min(mp.start_time), array_agg(mp.xuid) FROM match_players mp "
            "JOIN players p ON p.xuid = mp.xuid AND p.active "
            "GROUP BY mp.match_id, mp.team_id HAVING count(*) >= 2").fetchall()
    h5_events = [(d, [str(x) for x in xs]) for d, xs in h5]
    inf_events = [(night_date(t), [str(x) for x in xs]) for t, xs in inf]
    return members, h5_events, inf_events


def main(argv):
    p = argparse.ArgumentParser(description="Tree since (read-only report)")
    p.add_argument("step", choices=["report"])
    p.parse_args(argv)
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    try:
        members, h5, inf = load_events()
        log(f"{len(members)} members, {len(h5):,} Halo 5 group matches, "
            f"{len(inf):,} Infinite group teams")
        text, _ = report(members, h5, inf)
    finally:
        db.close()
    log(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"### Tree since (report, nothing saved)\n\n{text}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
