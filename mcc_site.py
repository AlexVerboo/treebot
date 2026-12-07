"""
Halo: MCC on the site (v1): group nights, attendance, the /mcc archive and MCC in Roots.

Waypoint only keeps each player's last ~100 MCC matches and gives no match id, players or
teams (see mcc.py, mcc_probe.py), so everything here is derived from mcc_matches:

  - Group game: the same game (haloTitleId) started within GROUP_TOLERANCE_S seconds by 2+ Trees
    (their start times differ by 1-2 s).
  - Result of a group game: W when every Tree in it won, L when none did, and "X" (split) when some
    won and some did not: Trees on opposite teams or a free-for-all. Splits stay out of the W-L.
  - MCC night (decided 7 dec 2026): a night (16:00-10:00 Mexico City, as nights.py) with at least
    one group game. Attendance = the Trees in its group games.
  - Old nights can miss Trees whose ~100-match window no longer reaches back that far.

The whole thing is small (a few thousand rows), so it is rebuilt into one snapshot
(site_snapshots['mcc']) after every ingestion that runs mcc.py, and on demand:

    python mcc_site.py            # rebuild the snapshot (Database task: mcc-snapshot)

The site only reads the snapshot: /mcc (archive with every Tree's stats), /mcc/night/<date>,
the MCC color in /calendar, the MCC chapter in /roots and the link from /night/<date>.
Infinite-only features (ggs, awards, the 6 am recap, Wrapped) do not change.
"""

import datetime as dt
import sys
import threading
import time
from collections import Counter, defaultdict
from urllib.parse import quote

import db

SNAPSHOT_KEY = "mcc"
GROUP_TOLERANCE_S = 10
FAME_MIN_GAMES = 20          # rates (K/D, win %, headshots) need a real sample
CACHE_TTL = 600
START_HOUR = 16              # same night as nights.py: 16:00 to 10:00 Mexico City

TITLES = {
    "Halo1": "Halo: CE",
    "Halo2": "Halo 2",
    "Groundhog": "Halo 2: Anniversary",
    "Halo3": "Halo 3",
    "Halo3ODST": "Halo 3: ODST",
    "Halo4": "Halo 4",
    "HaloReach": "Halo: Reach",
}
TITLE_ORDER = ("HaloReach", "Halo1", "Halo2", "Groundhog", "Halo3", "Halo3ODST", "Halo4")

_cache = {}
_lock = threading.Lock()


def log(msg):
    print(f"[{dt.datetime.now(dt.timezone.utc):%H:%M:%S}] mcc_site: {msg}", flush=True)


def clear_cache():
    with _lock:
        _cache.clear()


def title_name(t):
    return TITLES.get(t or "", t or "MCC")


def _iso(v):
    return v.isoformat() if v is not None and hasattr(v, "isoformat") else v


def night_of(when):
    """Mexico City date of the evening a game belongs to (as nights.night_of)."""
    local = when.astimezone(db.CDMX)
    return local.date() if local.hour >= START_HOUR else local.date() - dt.timedelta(days=1)


def label(day):
    return f"{day:%a %b} {day.day}, {day.year}"


def day_level(games):
    """Calendar intensity 1-4 (same steps as calendar_page.level)."""
    if games <= 0:
        return 0
    return 1 if games <= 2 else 2 if games <= 5 else 3 if games <= 9 else 4


def month_level(n):
    """Year-strip shade 0-4 by nights (same steps as roots.month_level)."""
    if n <= 0:
        return 0
    return 1 if n <= 3 else 2 if n <= 8 else 3 if n <= 14 else 4


def _rec(wins, losses):
    return {"wins": wins, "losses": losses,
            "win_pct": round(100 * wins / (wins + losses)) if wins + losses else None}


# ==============================
# Pure: group games and nights
# ==============================
def group_games(rows, tolerance=GROUP_TOLERANCE_S):
    """rows: db.mcc_rows() dicts. Clusters each game's rows whose start times are within
    `tolerance` seconds of the cluster's first row (one row per Tree). Returns the clusters with
    2+ Trees, oldest first: [{"at", "title", "rows": [...], "result"}]."""
    by_title = defaultdict(list)
    for r in rows:
        if r.get("played_at") is not None:
            by_title[r["title"]].append(r)
    out = []
    for title, rs in by_title.items():
        rs.sort(key=lambda r: (r["played_at"], r["xuid"]))
        cluster = []
        for r in rs:
            if cluster and ((r["played_at"] - cluster[0]["played_at"]).total_seconds() <= tolerance
                            and all(c["xuid"] != r["xuid"] for c in cluster)):
                cluster.append(r)
                continue
            if len(cluster) >= 2:
                out.append(_game(title, cluster))
            cluster = [r]
        if len(cluster) >= 2:
            out.append(_game(title, cluster))
    out.sort(key=lambda g: g["at"])
    return out


def _game(title, cluster):
    won = {r["won"] for r in cluster if r["won"] is not None}
    result = "X" if len(won) == 2 else "W" if won == {True} else "L" if won == {False} else "?"
    return {"at": cluster[0]["played_at"], "title": title, "rows": cluster, "result": result}


def _game_json(g):
    d = max((r["duration_s"] or 0) for r in g["rows"])
    trees = sorted(g["rows"], key=lambda r: (-(r["score"] or 0), r["gamertag"].lower()))
    return {
        "at": _iso(g["at"]), "title": title_name(g["title"]), "result": g["result"],
        "duration_s": d or None, "map_id": g["rows"][0]["map_id"],
        "trees": [{"gamertag": r["gamertag"], "won": r["won"], "kills": r["kills"],
                   "deaths": r["deaths"], "assists": r["assists"], "score": r["score"],
                   "headshots": r["headshots"]} for r in trees],
    }


def nights_from(games):
    """Group games -> nights, oldest first, plus each night's games (JSON-ready)."""
    by_night = defaultdict(list)
    for g in games:
        by_night[night_of(g["at"])].append(g)
    nights, detail = [], {}
    for day in sorted(by_night):
        gs = by_night[day]
        res = Counter(g["result"] for g in gs)
        who = defaultdict(int)
        names = {}
        for g in gs:
            for r in g["rows"]:
                who[r["xuid"]] += 1
                names[r["xuid"]] = r["gamertag"]
        titles = Counter(g["title"] for g in gs)
        nights.append({
            "date": day.isoformat(), "label": label(day), "games": len(gs),
            "wins": res["W"], "losses": res["L"], "splits": res["X"], "unknown": res["?"],
            "trees": len(who),
            "attendance": [{"gamertag": names[x], "games": n}
                           for x, n in sorted(who.items(), key=lambda kv: (-kv[1], names[kv[0]].lower()))],
            "titles": [title_name(t) for t, _ in titles.most_common()],
            "first_at": _iso(gs[0]["at"]), "last_at": _iso(gs[-1]["at"]),
        })
        detail[day.isoformat()] = [_game_json(g) for g in gs]
    return nights, detail


# ==============================
# Pure: the archive (every Tree), hall of fame
# ==============================
def tree_stats(rows, games, nights):
    """One card per active Tree with stored MCC matches, most games first."""
    group_n, night_n, first_night = defaultdict(int), defaultdict(int), {}
    for g in games:
        for r in g["rows"]:
            group_n[r["xuid"]] += 1
    for n in nights:
        for a in n["attendance"]:
            night_n[a["gamertag"]] += 1
            first_night.setdefault(a["gamertag"], n["date"])
    acc = {}
    for r in rows:
        if not r.get("active"):
            continue
        a = acc.setdefault(r["xuid"], {"gamertag": r["gamertag"], "gamerpic": r.get("gamerpic"),
                                       "games": 0, "wins": 0, "decided": 0, "kills": 0, "deaths": 0,
                                       "assists": 0, "headshots": 0, "medals": 0, "titles": Counter(),
                                       "first": r["played_at"], "last": r["played_at"]})
        a["games"] += 1
        if r["won"] is not None:
            a["decided"] += 1
            a["wins"] += 1 if r["won"] else 0
        for k in ("kills", "deaths", "assists", "headshots", "medals"):
            a[k] += r[k] or 0
        a["titles"][r["title"]] += 1
        a["first"] = min(a["first"], r["played_at"])
        a["last"] = max(a["last"], r["played_at"])
    out = []
    for x, a in acc.items():
        g = a["games"]
        fav = a["titles"].most_common(1)[0][0] if a["titles"] else None
        out.append({
            "gamertag": a["gamertag"], "gamerpic": a["gamerpic"] or "",
            "games": g, "wins": a["wins"],
            "win_pct": round(100 * a["wins"] / a["decided"]) if a["decided"] else None,
            "kills": a["kills"], "deaths": a["deaths"], "assists": a["assists"],
            "kd": round(a["kills"] / a["deaths"], 2) if a["deaths"] else float(a["kills"]),
            "kills_pg": round(a["kills"] / g, 1) if g else 0,
            "headshots": a["headshots"], "hs_pg": round(a["headshots"] / g, 1) if g else 0,
            "medals_pg": round(a["medals"] / g, 1) if g else 0,
            "fav_title": title_name(fav) if fav else None,
            "titles": [{"name": title_name(t), "games": n} for t, n in a["titles"].most_common()],
            "first_game": _iso(a["first"]), "last_game": _iso(a["last"]),
            "group_games": group_n.get(x, 0), "nights": night_n.get(a["gamertag"], 0),
            "first_night": first_night.get(a["gamertag"]),
            "player_url": "/player/" + quote(a["gamertag"]),
        })
    out.sort(key=lambda t: (-t["nights"], -t["games"], t["gamertag"].lower()))
    return out


def fame(trees, nights, games):
    """Fun superlatives, nothing negative. Rates need FAME_MIN_GAMES stored games."""
    out = []
    if not trees:
        return out
    t = max(trees, key=lambda x: (x["nights"], x["group_games"]))
    if t["nights"]:
        out.append({"title": "Iron Tree of MCC", "who": t["gamertag"],
                    "stat": f"{t['nights']} MCC night{'s' if t['nights'] != 1 else ''} · {t['group_games']} group games"})
    pool = [x for x in trees if x["games"] >= FAME_MIN_GAMES]
    if pool:
        t = max(pool, key=lambda x: x["kd"])
        out.append({"title": "Best K/D", "who": t["gamertag"], "stat": f"{t['kd']:.2f} in {t['games']} games"})
        rated = [x for x in pool if x["win_pct"] is not None]
        if rated:
            t = max(rated, key=lambda x: (x["win_pct"], x["games"]))
            out.append({"title": "Best win rate", "who": t["gamertag"], "stat": f"{t['win_pct']}% of {t['games']} games"})
        t = max(pool, key=lambda x: x["hs_pg"])
        if t["hs_pg"]:
            out.append({"title": "Headshot machine", "who": t["gamertag"], "stat": f"{t['hs_pg']} headshots a game"})
        t = max(pool, key=lambda x: x["medals_pg"])
        if t["medals_pg"]:
            out.append({"title": "Medal hoarder", "who": t["gamertag"], "stat": f"{t['medals_pg']} medals a game"})
    titles = Counter(g["title"] for g in games)
    if titles:
        name, n = titles.most_common(1)[0]
        out.append({"title": "Our game", "who": title_name(name), "stat": f"{n} of {len(games)} group games"})
    return out[:6]


# ==============================
# Pure: Roots chapter and calendar days
# ==============================
def roots_chapter(nights, today):
    """Year by year with a 12-month strip (by nights), the first / biggest night."""
    if not nights:
        return None
    by_year = defaultdict(lambda: {"nights": 0, "games": 0, "wins": 0, "losses": 0, "splits": 0})
    by_month = defaultdict(lambda: [0, 0, None])     # (y, m) -> nights, games, first night
    for n in nights:
        d = dt.date.fromisoformat(n["date"])
        y = by_year[d.year]
        y["nights"] += 1
        for k in ("games", "wins", "losses", "splits"):
            y[k] += n[k]
        m = by_month[(d.year, d.month)]
        m[0] += 1
        m[1] += n["games"]
        m[2] = m[2] or n["date"]
    years = []
    for year in sorted(by_year, reverse=True):
        y = by_year[year]
        years.append({"year": year, **y, **_rec(y["wins"], y["losses"]), "months": [
            {"month": f"{year}-{mo:02d}", "nights": by_month[(year, mo)][0],
             "games": by_month[(year, mo)][1], "first_night": by_month[(year, mo)][2],
             "level": month_level(by_month[(year, mo)][0]),
             "future": dt.date(year, mo, 1) > today} for mo in range(1, 13)]})
    by_tree = defaultdict(lambda: defaultdict(int))   # gamertag -> year -> MCC nights
    for n in nights:
        for a in n["attendance"]:
            by_tree[a["gamertag"]][n["date"][:4]] += 1
    big = max(nights, key=lambda n: (n["games"], n["date"]))
    wins = sum(n["wins"] for n in nights)
    losses = sum(n["losses"] for n in nights)
    return {
        "first_night": nights[0]["date"], "last_night": nights[-1]["date"],
        "nights": len(nights), "games": sum(n["games"] for n in nights),
        "splits": sum(n["splits"] for n in nights), **_rec(wins, losses),
        "biggest": {k: big[k] for k in ("date", "games", "wins", "losses", "trees")},
        "years": years,
        "nights_by_tree": {gt: dict(ys) for gt, ys in sorted(by_tree.items())},
    }


def calendar_days(snapshot, first, last):
    """{date iso: {games, wins, losses, splits, trees, level}} of the MCC nights in [first, last]."""
    out = {}
    for n in (snapshot or {}).get("nights") or []:
        if first.isoformat() <= n["date"] <= last.isoformat():
            out[n["date"]] = {"games": n["games"], "wins": n["wins"], "losses": n["losses"],
                              "splits": n["splits"], "trees": n["trees"],
                              "level": day_level(n["games"])}
    return out


# ==============================
# Pure: the snapshot
# ==============================
def build(rows, today=None):
    today = today or dt.datetime.now(db.CDMX).date()
    games = group_games(rows)
    nights, detail = nights_from(games)
    trees = tree_stats(rows, games, nights)
    res = Counter(g["result"] for g in games)
    titles = Counter(g["title"] for g in games)
    played = [r["played_at"] for r in rows if r.get("played_at") is not None]
    return {
        "totals": {
            "trees": len(trees), "games": len(rows), "group_games": len(games),
            "nights": len(nights), "splits": res["X"], **_rec(res["W"], res["L"]),
            "first_game": _iso(min(played)) if played else None,
            "last_game": _iso(max(played)) if played else None,
            "first_night": nights[0]["date"] if nights else None,
            "last_night": nights[-1]["date"] if nights else None,
        },
        "titles": [{"name": title_name(t), "group_games": n} for t, n in titles.most_common()],
        "fame": fame(trees, nights, games),
        "trees": trees,
        "nights": nights,
        "night_games": detail,
        "roots": roots_chapter(nights, today),
        "tolerance_s": GROUP_TOLERANCE_S,
    }


def rebuild():
    data = build(db.mcc_rows())
    data["built_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    db.save_snapshot(SNAPSHOT_KEY, data)
    clear_cache()
    t = data["totals"]
    log(f"snapshot: {t['games']} matches of {t['trees']} Trees, {t['group_games']} group games, "
        f"{t['nights']} nights ({t['first_night']} .. {t['last_night']})")
    return data


def refresh_after_ingest(new_matches):
    """Rebuilds when there are new matches or no snapshot yet. Never raises."""
    try:
        if new_matches or db.get_snapshot(SNAPSHOT_KEY) is None:
            return safe_rebuild()
    except Exception as e:
        log(f"refresh skipped: {type(e).__name__}: {e}")
    return None


def safe_rebuild():
    """After an ingestion: never raises (the site keeps the old snapshot)."""
    try:
        return rebuild()
    except Exception as e:
        log(f"snapshot failed: {type(e).__name__}: {e}")
        return None


# ==============================
# Web: (data, status); the snapshot is cached CACHE_TTL seconds
# ==============================
def snapshot():
    """The stored snapshot or None (never raises: MCC is extra on the calendar and Roots)."""
    if not db.enabled():
        return None
    with _lock:
        hit = _cache.get(SNAPSHOT_KEY)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    try:
        data = db.get_snapshot(SNAPSHOT_KEY)
    except Exception as e:
        log(f"snapshot unavailable: {type(e).__name__}")
        return None
    with _lock:
        _cache[SNAPSHOT_KEY] = (time.time(), data)
    return data


ERRORS = {400: "That is not a date I understand 🎮 (use YYYY-MM-DD)",
          404: "No MCC night there 🎮😴",
          503: "The MCC archive is unavailable right now 🎮🔥 try later"}
ARCHIVE_ERRORS = {404: "The MCC archive has not been built yet 🎮 (it builds after the next ingestion)",
                  503: ERRORS[503]}


def page_data():
    """/mcc and /api/mcc: everything but the per-night games."""
    if not db.enabled():
        return None, 503
    data = snapshot()
    if data is None:
        return None, 404
    return {k: v for k, v in data.items() if k != "night_games"}, 200


def night_summary(day):
    """The MCC night of that date (no games) or None. day: date."""
    data = snapshot()
    for n in (data or {}).get("nights") or []:
        if n["date"] == day.isoformat():
            return n
    return None


def night_data(day_text):
    """/mcc/night/<date> and /api/mcc/night/<date>."""
    try:
        day = dt.date.fromisoformat((day_text or "").strip())
    except ValueError:
        return None, 400
    if not db.enabled():
        return None, 503
    data = snapshot()
    if data is None:
        return None, 404
    all_n = data.get("nights") or []
    idx = next((i for i, n in enumerate(all_n) if n["date"] == day.isoformat()), None)
    if idx is None:
        return None, 404
    n = all_n[idx]
    return {**n, "games_list": (data.get("night_games") or {}).get(n["date"], []),
            "prev": all_n[idx - 1]["date"] if idx > 0 else None,
            "next": all_n[idx + 1]["date"] if idx + 1 < len(all_n) else None,
            "tolerance_s": data.get("tolerance_s", GROUP_TOLERANCE_S)}, 200


if __name__ == "__main__":
    if not db.enabled():
        sys.exit("DATABASE_URL is not set")
    rebuild()
