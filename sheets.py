# ==============================
# ACCESO A GOOGLE SHEETS
# ==============================
# Todas las lecturas/escrituras a "Trees in space game Records" viven aquí.
#
# Credenciales (en este orden):
#   1. GOOGLE_CREDENTIALS_JSON  -> el contenido completo del JSON de la cuenta de servicio
#   2. GOOGLE_APPLICATION_CREDENTIALS -> ruta a un archivo JSON (útil en local)
# Nunca subas el JSON al repo.

import os
import re
import json
import time
import random
import difflib
import threading

import gspread

SPREADSHEET_NAME = os.getenv("SPREADSHEET_NAME", "Trees in space game Records")

# Hojas de records y la etiqueta que se muestra en el bot / web
RECORD_SHEETS = {
    "btb": "Best Times",
    "squad": "Squad Battle Best Times",
    "heavies": "Heavies",
}

MEMBERS_SHEET = "Trees in Space Members"
IMAGES_SHEET = "Images"
ROLES_SHEET = "Roles"
PLAYER_STATS_SHEET = "Player Stats"

# Hoja de miembros. Formato nuevo: una fila de encabezados con estos nombres (en cualquier
# columna y orden). Formato viejo (sin encabezados): gamertag en AB, nombre de GroupMe en AC,
# ID de GroupMe en AD y perfil de Halo Tracker en J. members_layout() detecta cuál es.
MEMBER_HEADERS = {
    "gamertag": ("gamertag",),
    "groupme_name": ("groupme name", "groupme", "nombre en groupme"),
    "groupme_id": ("groupme id", "id de groupme"),
    "profile": ("halo tracker", "profile", "profile url", "perfil"),
    # optional, empty by default: a date here wins over the calculated one (tree_since.py)
    "tree_since_override": ("tree since (override)", "tree since override", "tree since"),
}
LEGACY_MEMBER_COLS = {"gamertag": 27, "groupme_name": 28, "groupme_id": 29, "profile": 9}

_client = None
_book = None
_book_lock = threading.Lock()
_cache = {}
CACHE_SECONDS = int(os.getenv("SHEETS_CACHE_SECONDS", "300"))


# ------------------------------
# Conexión
# ------------------------------
def _get_book():
    """Opens the spreadsheet once. BackOffHTTPClient retries by itself when Google
    answers 429 (quota) or 5xx, instead of failing the command."""
    global _client, _book
    with _book_lock:
        if _book is None:
            raw = os.getenv("GOOGLE_CREDENTIALS_JSON")
            if raw:
                _client = gspread.service_account_from_dict(
                    json.loads(raw), http_client=gspread.BackOffHTTPClient)
            else:
                _client = gspread.service_account(
                    filename=os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "client_secret.json"),
                    http_client=gspread.BackOffHTTPClient,
                )
            _book = _client.open(SPREADSHEET_NAME)
    return _book


def _values(sheet_name, use_cache=True, raw=False):
    """Todas las celdas de una hoja como lista de filas (con caché corta).
    raw=True trae los números sin formato (la hoja usa coma decimal: "10,577")."""
    now = time.time()
    key = (sheet_name, raw)
    hit = _cache.get(key)
    if use_cache and hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    ws = _get_book().worksheet(sheet_name)
    if raw:
        rows = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
    else:
        rows = ws.get_all_values()
    _cache[key] = (now, rows)
    return rows


def clear_cache():
    _cache.clear()


# ------------------------------
# Limpieza de datos
# ------------------------------
def _clean(s):
    return (s or "").strip()


def _clean_date(s):
    s = _clean(s)
    if s in ("", "---"):
        return ""
    # Fechas que Sheets exportó como número de serie (ej. 44941)
    if s.isdigit() and 30000 < int(s) < 60000:
        from datetime import date, timedelta
        return (date(1899, 12, 30) + timedelta(days=int(s))).strftime("%d/%m/%Y")
    return s


def _clean_result(s):
    """'2:32:00' (minutos capturados como horas) -> '2:32'; '3:19:' -> '3:19'."""
    s = _clean(s)
    if s == "---":
        return ""
    m = re.fullmatch(r"(\d{1,2}):(\d{2}):(00)?", s)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    return s


def _parse_records(rows):
    """Cada hoja de records tiene dos bloques lado a lado:
    columnas A-F = Best Times, G-L = Good Times (Date, Mode, Map, Time, Image, Link)."""
    out = []
    for row in rows:
        for offset, tier in ((0, "best"), (6, "good")):
            cells = (row + [""] * 12)[offset:offset + 6]
            date, mode, mapa, result, _img, link = cells
            mode, mapa = _clean(mode), _clean(mapa)
            if not mode or not mapa or _clean(date).lower() == "date":
                continue
            if not _clean(result) or _clean(result) == "---":
                continue
            out.append({
                "tier": tier,
                "date": _clean_date(date),
                "mode": mode,
                "map": mapa,
                "result": _clean_result(result),
                "link": _clean(link) if _clean(link).startswith("http") else "",
            })
    return out


def members_layout(rows):
    """(columnas, índice de la primera fila de datos). Con una fila de encabezados que tenga
    "Gamertag" y "GroupMe ID" en las primeras 5 filas usa esos nombres; si no, el formato
    viejo (AB/AC/AD/J, datos desde la fila 1)."""
    for i, row in enumerate(rows[:5]):
        header = [_clean(h).lower() for h in row]
        cols = {}
        for key, names in MEMBER_HEADERS.items():
            for j, h in enumerate(header):
                if h in names:
                    cols[key] = j
                    break
        if "gamertag" in cols and "groupme_id" in cols:
            return cols, i + 1
    return dict(LEGACY_MEMBER_COLS), 0


def member_rows(rows):
    """Filas de la hoja de miembros -> [{gamertag, groupme_name, groupme_id, profile, row}]
    (row = número de fila en la hoja, base 1). Se saltan las filas sin gamertag."""
    cols, start = members_layout(rows)

    def cell(r, key):
        j = cols.get(key)
        return _clean(r[j]) if j is not None and j < len(r) else ""
    out = []
    for i, r in enumerate(rows[start:], start=start + 1):
        gt = cell(r, "gamertag")
        if gt:
            out.append({"gamertag": gt, "groupme_name": cell(r, "groupme_name"),
                        "groupme_id": cell(r, "groupme_id"), "profile": cell(r, "profile"),
                        "tree_since_override": cell(r, "tree_since_override"), "row": i})
    return out


def tree_since_overrides():
    """{gamertag: text} of the filled cells of the optional "Tree since (override)" column
    (fresh read, no cache). {} when the column does not exist."""
    return {m["gamertag"]: m["tree_since_override"]
            for m in member_rows(_values(MEMBERS_SHEET, use_cache=False))
            if m["tree_since_override"]}


def groupme_gamertags():
    """{GroupMe user id: gamertag} of the members linked with iam! (5-minute cache)."""
    return {m["groupme_id"]: m["gamertag"] for m in member_rows(_values(MEMBERS_SHEET))
            if m["groupme_id"]}


def member_gamertags(use_cache=True):
    """Gamertags de la hoja de miembros, en orden."""
    return [m["gamertag"] for m in member_rows(_values(MEMBERS_SHEET, use_cache=use_cache))]


def _profiles(members):
    return [m["profile"] for m in members if m["profile"].startswith("http")]


def get_records(kind="btb"):
    return _parse_records(_values(RECORD_SHEETS[kind]))


def get_members():
    """Lista pública de miembros: solo gamertag y perfil (sin IDs de GroupMe)."""
    rows = member_rows(_values(MEMBERS_SHEET))
    profiles = _profiles(rows)
    return [{"gamertag": m["gamertag"], "profile": _profile_for(m["gamertag"], profiles)}
            for m in rows]


def _optional_values(sheet_name, raw=False):
    """Como _values, pero devuelve [] si la hoja todavía no existe."""
    try:
        return _values(sheet_name, raw=raw)
    except gspread.WorksheetNotFound:
        return []


TRUTHY = {"true", "x", "yes", "si", "sí", "1", "✔", "✓", "✅"}


def get_roles():
    """Hoja "Roles": columna A = gamertag, una columna por rol (casilla o "x").
    Devuelve (lista de roles en el orden de la hoja, {gamertag: [roles]})."""
    rows = _optional_values(ROLES_SHEET)
    if not rows:
        return [], {}
    header = [_clean(h) for h in rows[0]]
    names = [h for h in header[1:] if h and h.lower() != "last played"]
    tags = {}
    for r in rows[1:]:
        if not r or not _clean(r[0]):
            continue
        tags[_clean(r[0])] = [header[i] for i in range(1, min(len(r), len(header)))
                              if header[i] in names and _clean(r[i]).lower() in TRUTHY]
    return names, tags


MOST_WANTED_SHEET = "Most Wanted"
_WANTED_HEADERS = {
    "gamertag": ("gamertag", "gt"),
    "alias": ("alias", "apodo", "nickname"),
    "notes": ("notes", "notas", "nota"),
    "declared_by": ("declared by", "declarado por", "by", "por",
                    "nominated by", "nominado por"),
    "declared_on": ("date", "fecha", "declared on", "declarado el",
                    "nominated on", "nominado el"),
}
HONORARY_SHEET = "Honorary Trees"


def parse_most_wanted(rows):
    """Filas de la hoja "Most Wanted" -> [{gamertag, alias, notes, declared_by, declared_on,
    position}]. La primera fila es el encabezado (en inglés o español, cualquier orden);
    sin encabezado reconocible se asume A = gamertag, B = apodo, C = notas, D = declarado
    por, E = fecha. Gamertags repetidos: cuenta el primero."""
    if not rows:
        return []
    header = [_clean(h).lower() for h in rows[0]]
    cols = {}
    for key, names in _WANTED_HEADERS.items():
        for i, h in enumerate(header):
            if h in names:
                cols[key] = i
                break
    body = rows[1:]
    if "gamertag" not in cols:
        cols = dict(zip(_WANTED_HEADERS, range(5)))
        body = rows
    out, seen = [], set()
    for r in body:
        def cell(key):
            i = cols.get(key)
            return _clean(r[i]) if i is not None and i < len(r) else ""
        gt = cell("gamertag")
        if not gt or gt.lower() in seen:
            continue
        seen.add(gt.lower())
        out.append({"gamertag": gt, "alias": cell("alias") or None,
                    "notes": cell("notes") or None, "declared_by": cell("declared_by") or None,
                    "declared_on": _wanted_date(cell("declared_on")), "position": len(out)})
    return out


def _wanted_date(s):
    """'2026-11-29', '29/11/2026' o '11/29/2026' -> date; otra cosa -> None."""
    import datetime as dt
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def get_most_wanted():
    """Los némesis declarados a mano (hoja "Most Wanted"; [] si todavía no existe)."""
    return parse_most_wanted(_optional_values(MOST_WANTED_SHEET))


def get_honorary_trees():
    """Los Honorary Trees nombrados a mano (hoja "Honorary Trees", mismas columnas que
    "Most Wanted": Gamertag, Apodo, Notas, Nominado por, Fecha; [] si no existe).
    Devuelve [{gamertag, alias, notes, nominated_by, nominated_on, position}]."""
    rows = parse_most_wanted(_optional_values(HONORARY_SHEET))
    return [{"gamertag": r["gamertag"], "alias": r["alias"], "notes": r["notes"],
             "nominated_by": r["declared_by"], "nominated_on": r["declared_on"],
             "position": r["position"]} for r in rows]


def get_player_stats():
    """Hoja "Player Stats" (la escribe player_stats_updater.py).
    Devuelve ({gamertag: {stat: número}}, fecha de actualización)."""
    rows = _optional_values(PLAYER_STATS_SHEET, raw=True)
    if not rows:
        return {}, ""
    header = [_clean(h) for h in rows[0]]
    stats, updated = {}, ""
    for r in rows[1:]:
        if not r or not _clean(r[0]):
            continue
        if _clean(r[0]).lower() == "updated":
            updated = _clean(r[1]) if len(r) > 1 else ""
            continue
        row = {}
        for k, v in zip(header[1:], r[1:]):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                row[k] = float(v)
                continue
            try:
                row[k] = float(str(v).strip().replace(",", "."))
            except ValueError:
                pass
        stats[_clean(r[0])] = row
    return stats, updated


def _profile_for(gamertag, profiles):
    from urllib.parse import unquote
    key = gamertag.lower().replace(" ", "")
    for url in profiles:
        m = re.search(r"/xbl/([^/]+)/", url)
        if m and unquote(m.group(1)).lower().replace(" ", "") == key:
            return url
    return ("https://halotracker.com/halo-infinite/profile/xbl/"
            + gamertag.replace(" ", "%20") + "/overview")


# ------------------------------
# Funciones que usa el bot
# ------------------------------
def _close_match(query, options):
    query = query.lower().strip()
    lowered = {o.lower().strip(): o for o in options if o}
    if query in lowered:
        return lowered[query]
    m = difflib.get_close_matches(query, list(lowered), n=1, cutoff=0.6)
    return lowered[m[0]] if m else None


def format_records(kind, query):
    records = get_records(kind)
    label = {"btb": "Big Team", "squad": "Squad Battle", "heavies": "Heavies"}[kind]
    query = query.strip()
    if not query:
        maps = sorted({r["map"] for r in records}, key=str.lower)
        return f"Usage: {kind_command(kind)} <map or game mode>\nMaps: " + ", ".join(maps)

    mapa = _close_match(query, [r["map"] for r in records])
    if mapa:
        rows = [r for r in records if r["map"].lower() == mapa.lower()]
        out = f"These are the {label} records for MAP {mapa}\n"
        for r in rows:
            out += f"{'🏆' if r['tier'] == 'best' else '👍'} {r['mode']} ➡️ {r['result']}\n"
        return out

    mode = _close_match(query, [r["mode"] for r in records])
    if mode:
        rows = [r for r in records if r["mode"].lower() == mode.lower()]
        out = f"These are the {label} records for GAMEMODE {mode}\n"
        for r in rows:
            out += f"{'🏆' if r['tier'] == 'best' else '👍'} {r['map']} ➡️ {r['result']}\n"
        return out

    return f"Yeah, dude, I dont see that one on the {label} maps or game modes"


def kind_command(kind):
    return {"btb": "records!", "squad": "squadrecords!", "heavies": "heavyrecords!"}[kind]


def random_image():
    rows = [r[0] for r in _values(IMAGES_SHEET) if r and _clean(r[0]).startswith("http")]
    idx = random.randrange(len(rows))
    return idx + 1, rows[idx]


def personal_stats(sender_id):
    rows = member_rows(_values(MEMBERS_SHEET))
    gamertag = next((m["gamertag"] for m in rows if m["groupme_id"] == str(sender_id)), None)
    if not gamertag:
        return ("I don't know who you are yet 🌲 Reply iam! <your Xbox gamertag> "
                "and I'll link your stats.")

    # Stats de por vida de matchmaking (hoja "Player Stats", la llena el workflow diario)
    stats, updated = get_player_stats()
    key = gamertag.lower().replace(" ", "")
    row = next((v for gt, v in stats.items() if gt.lower().replace(" ", "") == key), None)
    if row:
        return _format_personal_stats(gamertag, row, updated)

    profile = _profile_for(gamertag, _profiles(rows))
    return (f"I don't have stats for {gamertag} yet (they update once a day). "
            f"Check your profile here: {profile}")


_MYSTATS = ["matches", "win_pct", "kd", "kda", "kills_pg", "deaths_pg", "assists_pg",
            "dmg_pg", "accuracy", "headshot_pct", "max_spree", "caps_pg", "zone_caps_pg"]


def _format_personal_stats(gamertag, row, updated):
    import roles
    out = f"These are the stats for {gamertag} (matchmaking, lifetime)\n"
    for k in _MYSTATS:
        if k not in row or k not in roles.STATS:
            continue
        label, fmt, _ = roles.STATS[k]
        v = row[k]
        if fmt == "i":
            txt = f"{int(round(v)):,}"
        elif fmt == "pct":
            txt = f"{v * 100:.1f}%"
        elif fmt == "time":
            txt = f"{int(v) // 60}:{int(v) % 60:02d}"
        else:
            txt = f"{v:.2f}"
        out += f"{label} ➡️ {txt}\n"
    if updated:
        out += f"Updated: {updated}"
    if os.getenv("DATABASE_URL"):
        from urllib.parse import quote
        base = (os.getenv("PUBLIC_URL") or "https://treesinspace.net").rstrip("/")
        out += (f"\nYour page (30-day trend, best duos, maps to work on): "
                f"{base}/player/{quote(gamertag)}")
    return out


# ------------------------------
# iam!: ligar a alguien de GroupMe con su gamertag
# ------------------------------
GAMERTAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 #]{0,19}$")


def _gt_key(gt):
    return (gt or "").lower().replace(" ", "")


def plan_identity(members, sender_id, gamertag):
    """Qué hacer con "iam! <gamertag>" (sin tocar la hoja). members: member_rows().
    Devuelve (acción, miembro o gamertag):
      "already"      ya estaba ligado a ese gamertag
      "linked_other" su ID ya está ligado a OTRO gamertag (no se cambia solo)
      "taken"        ese gamertag ya tiene OTRO ID de GroupMe (no se cambia solo)
      "link"         es miembro sin ID: hay que escribir su ID
      "did_you_mean" no es miembro pero se parece mucho a uno sin ID
      "new"          no es miembro: se agrega (Add member)"""
    sid = str(sender_id)
    mine = next((m for m in members if m["groupme_id"] == sid), None)
    if mine:
        same = _gt_key(mine["gamertag"]) == _gt_key(gamertag)
        return ("already" if same else "linked_other"), mine
    match = next((m for m in members if _gt_key(m["gamertag"]) == _gt_key(gamertag)), None)
    if match:
        return ("taken" if match["groupme_id"] else "link"), match
    free = {_gt_key(m["gamertag"]): m for m in members if not m["groupme_id"]}
    close = difflib.get_close_matches(_gt_key(gamertag), list(free), n=1, cutoff=0.85)
    if close:
        return "did_you_mean", free[close[0]]
    return "new", gamertag


def link_groupme(member_row, sender_id, groupme_name):
    """Escribe el ID y el nombre de GroupMe en la fila del miembro."""
    ws = _get_book().worksheet(MEMBERS_SHEET)
    cols, _start = members_layout(ws.get_all_values())
    ws.update_cell(member_row, cols["groupme_id"] + 1, str(sender_id))
    if groupme_name:
        ws.update_cell(member_row, cols["groupme_name"] + 1, groupme_name.strip())
    _cache.pop((MEMBERS_SHEET, False), None)


def identify(sender_id, groupme_name, gamertag):
    """iam!: decide y, si toca, liga en la hoja. Devuelve (acción, gamertag del miembro)."""
    members = member_rows(_values(MEMBERS_SHEET, use_cache=False))
    action, who = plan_identity(members, sender_id, gamertag)
    if action == "link":
        link_groupme(who["row"], sender_id, groupme_name)
    return action, (who["gamertag"] if isinstance(who, dict) else who)


def update_name(old_name, new_name):
    """Cuando GroupMe avisa 'X changed name to Y', actualiza la columna del nombre de GroupMe."""
    ws = _get_book().worksheet(MEMBERS_SHEET)
    rows = ws.get_all_values()
    cols, _start = members_layout(rows)
    for m in member_rows(rows):
        if m["groupme_name"].lower() == old_name.strip().lower():
            ws.update_cell(m["row"], cols["groupme_name"] + 1, new_name.strip())
            _cache.pop((MEMBERS_SHEET, False), None)
            return f"I will update {old_name} to {new_name}"
    return "For starters, I dont know who you are, you may want to add your name to the list"
