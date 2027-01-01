# ==============================
# IMPORTS
# ==============================
import os
import re
import sys
import hmac
import datetime
import json
import random
import time
import platform
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

import requests
from urllib.parse import quote
from flask import Flask, Response, request, jsonify, render_template, url_for, redirect, abort, session

import alerts
from groupme_text import split_message
import callouts
import calendar_page
import clips
import home as home_page
import most_wanted
import wingmen
import db
import halo5
import maps as maps_page
import mcc_site
import nights
import player_page
import sheets
import roles
import roots
import roots_h5
import scheduler
import search
import shenanigans
import site_hours
import sitecache
import still
import status as status_page
import wrapped
import snakemagic
import soundboard
import faq
import howto
import portal
import publish
import r2
import uploads
import xbox_clips

# ==============================
# CONFIGURACIÓN DEL BOT
# ==============================
app = Flask(__name__)
portal.setup(app)   # /manage: gallery manager (login! code, edits, uploads)
sitecache.apply()   # page caches last until the data changes (saves Neon network transfer)

# ===== Logo: a different tree on every page load (static/logos, built by make_logos.py) =====
_LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "logos")
LOGO_TREES = sorted(f[:-4] for f in os.listdir(_LOGO_DIR) if f.endswith(".png")) \
    if os.path.isdir(_LOGO_DIR) else []


@app.context_processor
def _logo():
    """logo_url: the same tree everywhere on one page, a random one on the next load."""
    tree = random.choice(LOGO_TREES) if LOGO_TREES else None
    return {"logo_url": f"/static/logos/{tree}.png" if tree else "/static/logo.png",
            "logo_tree": tree or "pine"}


@app.context_processor
def _callouts_context():
    """callouts_json for templates/_callouts.html (name clips, callouts.py)."""
    return {"callouts_json": json.dumps(callouts.callout_map(url_for))}


GROUPME_API_URL = 'https://api.groupme.com/v3/bots/post'
GROUPME_BOT_ID = os.getenv("GROUPME_BOT_ID")
BOT_NAME = os.getenv("BOT_NAME", "Wild Palm Tree")
VERSION = "2.0.0-dev"
STARTED_AT = time.time()

# Secret in the GroupMe callback URL (https://.../?token=...). GroupMe does not
# sign its callbacks, so without this anyone who knows the URL could make the bot post.
# If WEBHOOK_TOKEN is not set, every POST is accepted (same as v1.0).
WEBHOOK_TOKEN = (os.getenv("WEBHOOK_TOKEN") or "").strip()

# Messages are processed in the background: GroupMe gets its "200 OK" right away
# and the bot answers a moment later. Two threads are enough for the group.
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cmd")
_side_executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="side")

# ==============================
# FUNCIONES DE ENVÍO DE MENSAJES
# ==============================
def log(msg):
    print(str(msg))
    sys.stdout.flush()

def _post_to_groupme(data, attempts=3):
    """Sends any payload to the bot. Retries on network errors, 429 and 5xx."""
    for attempt in range(1, attempts + 1):
        try:
            response = requests.post(GROUPME_API_URL, json=data, timeout=10)
            if response.status_code == 429 or response.status_code >= 500:
                raise requests.exceptions.HTTPError(f"GroupMe answered {response.status_code}")
            response.raise_for_status()
            return True
        except requests.exceptions.RequestException as e:
            log(f"Error sending to GroupMe (attempt {attempt}/{attempts}): {e}")
            if attempt < attempts:
                time.sleep(attempt)
    alerts.send("GroupMe rejected a bot message 3 times in a row.", key="groupme-post")
    return False

def send_message(msg):
    # GroupMe corta los mensajes de más de 1000 caracteres: se parte en líneas en blanco,
    # luego en saltos de línea y luego en espacios (nunca a media palabra)
    for piece in split_message(msg):
        _post_to_groupme({'bot_id': GROUPME_BOT_ID, 'text': piece})
    return True

def send_image(msg, imageurl):
    data = {
        "bot_id": GROUPME_BOT_ID,
        "text": msg,
        "attachments": [{"type": "image", "url": imageurl}]
    }
    return _post_to_groupme(data)

def cmd_wrapped(sender_id):
    """wrapped!: the sender's Trees Wrapped once it is out (the group's if they have none)."""
    base = nights.public_url() + "/wrapped"
    yr = wrapped.year()
    if not wrapped.revealed():
        send_message(f"🎁 Trees Wrapped {yr} is not out yet. Stay tuned 👀")
        return
    try:
        _, gt = uploads._sender(sender_id)
        data = wrapped.cached()
        tree = wrapped.find_tree(data, gt) if gt else None
    except Exception as e:
        print(f"wrapped!: {e!r}", flush=True)
        tree = None
    if tree:
        send_message(f"🌲 {tree['gamertag']}, your {yr} with Trees in Space: "
                     f"{base}/{quote(tree['gamertag'])}")
    else:
        send_message(f"🌲 Trees Wrapped {yr}: {base}")


def show_help():
    return (
        "📖 Available commands:\n"
        "- bot? → Says hi\n"
        "- rules! → Shows the group rules\n"
        "- back out → Exit message\n"
        "- settings! → Controller settings\n"
        "- that's it for me boys / bye bye → Says goodbye\n"
        "- who is the best at halo? → Picks a name (at random)\n"
        "- do you speak spanish? → Find out if the bot speaks Spanish\n"
        "- records! <map or mode> → Big Team records\n"
        "- squadrecords! <map or mode> → Squad Battle records\n"
        "- heavyrecords! <map or mode> → Heavies records\n"
        "- random! → Random image from the archive\n"
        "- snakemagic! → Random video from snakemagic.com\n"
        "- mystats! → Your stats\n"
        "- iam! <gamertag> → Tell me your Xbox gamertag (links your stats; new here? it makes you a Tree)\n"
        "- ggs → Tonight's recap (or the last night played), with a link to its page\n"
        "- wanted! → Top 5 Most Wanted rivals (by bounty)\n"
        "- upload! [title] [@Trees] [night <date>] [game <infinite|mcc|halo 5>] [#tags] → "
        "send it WITH a photo or video to add it to the gallery (then confirm!)\n"
        "- subir! … → lo mismo en español (luego confirmar!)\n"
        "- just send a video (e.g. shared from the Xbox app) → I ask if it goes to TreesTV; "
        "reply ok\n"
        "- autoclips! on | ask | off → your Halo clips from Xbox: added on their own / offered "
        "in the morning post (confirm! <code>) / never, also for videos you send (autoclips! "
        "sí | preguntar | no)\n"
        "- login! <code> → log in to the gallery manager (treesinspace.net/manage) / entrar! <código>\n"
        + ("- wrapped! → Your Trees Wrapped (the year in Halo)\n" if wrapped.revealed() else "")
        + "- howto! → Picture guide: how to send your clips to TreesTV\n"
        + "- menu! / help → This list"
    )

def safe(fn):
    """Si Google Sheets falla, el bot avisa en vez de tronar."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            log(f"Error en {fn.__name__}: {e!r}")
            alerts.send(f"`{fn.__name__}` failed reading Google Sheets: {type(e).__name__}: {str(e)[:200]}",
                        key=f"sheets-{fn.__name__}")
            return send_message("My spreadsheet brain is not working right now 🌴🔥 try later")
    return wrapper

# ===== ggs: resumen de la noche =====
# El resumen necesita la API de Halo (SPNKr, Python 3.11+), que no corre en Render,
# así que el bot arranca el workflow "GGs summary" de GitHub y ese manda el resumen.
GH_DISPATCH_TOKEN = (os.getenv("GH_DISPATCH_TOKEN") or "").strip()
GH_REPO = os.getenv("GH_REPO", "AlexVerboo/treebot")
GGS_COOLDOWN = 300  # segundos entre resúmenes, para que no lo spameen
_last_ggs = [0.0]

def remember_ggs(now=None):
    """Writes down when ggs was said, for the 6 am rule (morning_ggs.py): only a ggs said during
    the night and before 06:00 Mexico City counts. Never fails the command."""
    if not db.enabled():
        return False
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if not nights.counts_as_ggs(now):
        return False
    try:
        return db.record_ggs(nights.night_of(now), now)
    except Exception as e:
        log(f"ggs: could not save when it was said: {e!r}")
        return False

def cmd_ggs():
    remember_ggs()
    if not GH_DISPATCH_TOKEN:
        log("ggs: falta GH_DISPATCH_TOKEN en Render")
        return send_message("GGs! 🌴 (my boss still has to plug in the recap thing)")
    if time.time() - _last_ggs[0] < GGS_COOLDOWN:
        return send_message("Hold on, I'm already counting tonight's games 🌴🧮")
    try:
        r = requests.post(
            f"https://api.github.com/repos/{GH_REPO}/actions/workflows/ggs.yml/dispatches",
            headers={"Authorization": f"Bearer {GH_DISPATCH_TOKEN}",
                     "Accept": "application/vnd.github+json"},
            json={"ref": "master"}, timeout=10)
        r.raise_for_status()
    except requests.exceptions.RequestException as e:
        log(f"ggs: no pude arrancar el workflow: {e!r}")
        return send_message("GGs! 🌴 (I couldn't get tonight's recap, try later)")
    _last_ggs[0] = time.time()
    return send_message("GGs! 🌴 Counting tonight's games, give me a minute or two...")

def cmd_wanted():
    if not db.enabled():
        return send_message("The bounty board is closed right now 🤠🌴")
    try:
        board = most_wanted.wanted_board()
    except Exception as e:
        log(f"wanted!: {e!r}")
        alerts.send(f"`wanted!` failed: {type(e).__name__}: {str(e)[:200]}", key="wanted")
        return send_message("The bounty board is closed right now 🤠🔥 try later")
    return send_message(most_wanted.wanted_message(board))

@safe
def cmd_records(kind, query):
    return send_message(sheets.format_records(kind, query))

@safe
def cmd_random_image():
    n, url = sheets.random_image()
    return send_image(f"Picking Random Image No{n} from Trees in Spaces Archive", url)

def cmd_howto(arg):
    """howto! [guide]: the picture guide (posted as a picture if HOWTO_<NAME>_IMAGE is set)."""
    text, image = howto.reply(arg, nights.public_url())
    if image and send_image(text, image):
        return True
    return send_message(text)

def cmd_snakemagic():
    msg = snakemagic.random_video()
    if not msg:
        return send_message("The snake is sleeping right now 🐍💤 try later (snakemagic.com)")
    return send_message(msg)

@safe
def cmd_mystats(sender_id):
    return send_message(sheets.personal_stats(sender_id))

IAM_COOLDOWN = 600  # segundos entre altas pedidas por la misma persona
_iam_pending = {}


def dispatch_add_member(gamertag, sender_id, groupme_name):
    """Arranca el workflow "Add member" (valida en Xbox, agrega a la hoja y a la DB y avisa
    en GroupMe cómo le fue). True si GitHub lo aceptó."""
    if not GH_DISPATCH_TOKEN:
        log("iam!: falta GH_DISPATCH_TOKEN en Render")
        return False
    try:
        r = requests.post(
            f"https://api.github.com/repos/{GH_REPO}/actions/workflows/add-member.yml/dispatches",
            headers={"Authorization": f"Bearer {GH_DISPATCH_TOKEN}",
                     "Accept": "application/vnd.github+json"},
            json={"ref": "master", "inputs": {"gamertag": gamertag,
                                              "groupme_id": str(sender_id),
                                              "groupme_name": groupme_name or ""}},
            timeout=10)
        r.raise_for_status()
        return True
    except Exception as e:
        log(f"iam!: no pude arrancar Add member: {e!r}")
        alerts.send(f"`iam! {gamertag}` couldn't start Add member: {str(e)[:200]}", key="iam")
        return False


@safe
def cmd_iam(sender_id, groupme_name, raw):
    gamertag = " ".join((raw or "").split())
    if not gamertag:
        return send_message("Usage: iam! <your Xbox gamertag>")
    if not sheets.GAMERTAG_RE.match(gamertag):
        return send_message(f"Hmm, '{gamertag[:30]}' doesn't look like an Xbox gamertag 🤔")
    action, gt = sheets.identify(sender_id, groupme_name, gamertag)
    if action == "already":
        return send_message(f"I already know you, {gt} 🌲")
    if action == "link":
        return send_message(f"Got it, you're {gt} 🌲 Try mystats!")
    if action == "linked_other":
        alerts.send(f"`iam! {gamertag}` from GroupMe {groupme_name} ({sender_id}), "
                    f"who is already linked to **{gt}** in the Members sheet.", key="iam-conflict")
        return send_message(f"You're already linked to {gt}. If that's wrong, my boss has to fix it.")
    if action == "taken":
        alerts.send(f"`iam! {gamertag}` from GroupMe {groupme_name} ({sender_id}), but **{gt}** "
                    f"already has another GroupMe ID in the Members sheet.", key="iam-conflict")
        return send_message(f"{gt} is already linked to someone else. I told my boss 👀")
    if action == "did_you_mean":
        return send_message(f"Did you mean {gt}? Send iam! {gt}")
    # new: being in this chat is what makes you a Tree
    last = _iam_pending.get(str(sender_id), 0)
    if time.time() - last < IAM_COOLDOWN:
        return send_message("I'm still adding you, give me a minute 🌲")
    if not dispatch_add_member(gamertag, sender_id, groupme_name):
        return send_message("I couldn't add you right now, try again later 🌲")
    _iam_pending[str(sender_id)] = time.time()
    return send_message(f"Welcome to Trees in Space! 🌲 Checking {gamertag} on Xbox, "
                        "give me a minute...")


JOIN_RE = re.compile(r"^(?:(?P<who>.+?) has (?:re)?joined the group|"
                     r"(?P<who2>.+?) (?:re)?joined the group|"
                     r".+? added (?P<added>.+?) to the group)\.?$")


def joined_names(text):
    """Nombres de quien entró, a partir del aviso del sistema de GroupMe."""
    m = JOIN_RE.match((text or "").strip())
    if not m:
        return []
    if m.group("added"):
        return [n.strip() for n in re.split(r",\s*|\s+and\s+", m.group("added")) if n.strip()]
    return [(m.group("who") or m.group("who2")).strip()]


@safe
def cmd_welcome(text):
    names = joined_names(text)
    if not names:
        return None
    who = ", ".join(names)
    return send_message(f"Welcome {who} 🌲 Reply iam! <your Xbox gamertag> so I can link "
                        "your stats.")


@safe
def cmd_changed_name(text):
    m = re.match(r"^(.*) changed name to (.*)$", text.strip())
    if m:
        return send_message(sheets.update_name(m.group(1), m.group(2)))
    return None

def normalize(text):
    return (text or "").lower().replace("’", "'").replace("‘", "'").strip()

# ==============================
# PÁGINA WEB PÚBLICA
# ==============================
def club_69():
    """The 69 Club for the records page: [] if the database is off or fails."""
    if not db.enabled():
        return []
    try:
        return db.sixty_nine_wins()
    except Exception as e:
        log(f"69 Club unavailable: {e!r}")
        return []


def site_data():
    return {
        "records": {kind: sheets.get_records(kind) for kind in sheets.RECORD_SHEETS},
        "members": sheets.get_members(),
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
    }

@app.route("/", methods=['GET'])
def home():
    """Home page: last night, this month, Most Wanted top 3 and the Trees (home.py)."""
    return render_template("home.html", data_json=_json_for_page(home_page.home_data()),
                           wrapped_open=wrapped.revealed(), wrapped_year=wrapped.year(),
                           wrapped_archived=wrapped.archived())


@app.route("/manifest.webmanifest", methods=['GET'])
def manifest():
    """Makes the site installable (Add to Home Screen / Install app)."""
    icon = lambda name, size, purpose="any": {
        "src": f"/static/{name}", "sizes": size, "type": "image/png", "purpose": purpose}
    body = {
        "id": "/", "name": "Trees in Space", "short_name": "Trees",
        "description": "Trees in Space: our Halo Infinite game nights, awards, rivals and records.",
        "start_url": "/?source=app", "scope": "/", "display": "standalone",
        "background_color": "#0c1424", "theme_color": "#0c1424", "orientation": "any",
        "icons": [icon("icon-192.png", "192x192"), icon("icon-512.png", "512x512"),
                  icon("icon-maskable-512.png", "512x512", "maskable")],
        "shortcuts": [
            {"name": "Calendar", "url": "/calendar", "icons": [icon("icon-192.png", "192x192")]},
            {"name": "Most Wanted", "url": "/most-wanted", "icons": [icon("icon-192.png", "192x192")]},
            {"name": "Records", "url": "/records", "icons": [icon("icon-192.png", "192x192")]},
        ],
    }
    return app.response_class(json.dumps(body), mimetype="application/manifest+json")


@app.route("/api/home", methods=['GET'])
def api_home():
    return jsonify(json.loads(json.dumps(home_page.home_data(), default=str)))


@app.route("/records", methods=['GET'])
def records_page():
    """The sheet's records: third tab of Maps & Modes."""
    return _maps_view("records")

@app.route("/api/records", methods=['GET'])
def api_records():
    return jsonify(site_data())

def roles_data():
    role_names, tags = sheets.get_roles()
    stats, updated = sheets.get_player_stats()
    key = lambda gt: gt.lower().replace(" ", "")
    tags_by_key = {key(gt): t for gt, t in tags.items()}
    profiles = {key(m["gamertag"]): m["profile"] for m in sheets.get_members()}
    pics = _gamerpics()
    players, seen = [], set()
    for gt in list(stats) + list(tags):
        k = key(gt)
        if k in seen:
            continue
        seen.add(k)
        players.append({
            "gamertag": gt,
            "roles": tags_by_key.get(k, []),
            "stats": stats.get(gt, {}),
            "profile": profiles.get(k, ""),
            "gamerpic": pics.get(k, ""),
        })
    cfg = roles.page_config(role_names)
    cfg.update({"players": players, "updated": updated or "never"})
    return cfg

@app.route("/roles", methods=['GET'])
def roles_page():
    try:
        data = roles_data()
    except Exception as e:
        log(f"Error leyendo roles: {e!r}")
        return "Trees in Space! (roles unavailable right now)", 503
    return render_template("roles.html", data_json=json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))

@app.route("/api/roles", methods=['GET'])
def api_roles():
    return jsonify(roles_data())

def _gt_key(gt):
    return "".join((gt or "").lower().split())


def _gamerpics():
    """{gamertag key: gamerpic URL} from the DB. Empty if there is no DB or it fails:
    the pages then show initials instead of the picture."""
    if not db.enabled():
        return {}
    try:
        return db.gamerpics()
    except Exception as e:
        log(f"Could not read gamerpics: {e!r}")
        return {}


def members_data():
    members = sheets.get_members()
    try:
        _, tags = sheets.get_roles()
    except Exception as e:
        log(f"Could not read roles for the members page: {e!r}")
        tags = {}
    tags = {_gt_key(gt): t for gt, t in tags.items()}
    pics = _gamerpics()
    activity = _members_activity()
    out = []
    for m in members:
        k = _gt_key(m["gamertag"])
        recent, last = activity.get(k, (None, None))
        out.append({"gamertag": m["gamertag"], "profile": m["profile"],
                    "roles": tags.get(k, []), "gamerpic": pics.get(k, ""),
                    "recent_nights": recent,
                    "last_night": last.isoformat() if last else None})
    return {"members": out, "activity": bool(activity),
            "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}


def _members_activity():
    """{gamertag key: (nights in the last 30 days, last night)} from the DB; {} without it."""
    if not db.enabled():
        return {}
    try:
        return db.members_activity(db.today_cdmx() - datetime.timedelta(days=30))
    except Exception as e:
        log(f"Could not read members activity: {e!r}")
        return {}


@app.route("/members", methods=['GET'])
def members_page():
    try:
        data = members_data()
    except Exception as e:
        log(f"Error leyendo miembros: {e!r}")
        return "Trees in Space! (members unavailable right now)", 503
    return render_template("members.html", data_json=json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))


@app.route("/api/members", methods=['GET'])
def api_members():
    return jsonify(members_data())


def _roles_for(gamertag):
    _, tags = sheets.get_roles()
    return next((t for gt, t in tags.items() if _gt_key(gt) == _gt_key(gamertag)), [])


def _profile_for(gamertag):
    return next((m["profile"] for m in sheets.get_members()
                 if _gt_key(m["gamertag"]) == _gt_key(gamertag)), "")


def player_data(gamertag):
    """(data, http status). data is None when there is nothing to show."""
    if not db.enabled():
        return None, 503
    try:
        return player_page.load(gamertag, roles_for=_roles_for, profile_for=_profile_for), 200
    except player_page.NotFound:
        return None, 404
    except Exception as e:
        log(f"Error building the player page for {gamertag!r}: {e!r}")
        alerts.send(f"Player page failed for `{gamertag[:40]}`: {type(e).__name__}: "
                    f"{str(e)[:200]}", key="player-page")
        return None, 503


_PLAYER_ERRORS = {404: "I don't know that Tree 🌴 (check the gamertag, or ask to be added)",
                  503: "Player stats are unavailable right now 🌴🔥 try later"}


@app.route("/player/<path:gamertag>", methods=['GET'])
def player_view(gamertag):
    data, status = player_data(gamertag)
    if data is None:
        return render_template("player.html", data_json="null", gamertag=gamertag,
                               error=_PLAYER_ERRORS[status]), status
    data["gamerpic"] = _gamerpics().get(_gt_key(data["gamertag"]), "")
    return render_template("player.html", gamertag=data["gamertag"], error="",
                           data_json=json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))


@app.route("/api/player/<path:gamertag>", methods=['GET'])
def api_player(gamertag):
    data, status = player_data(gamertag)
    if data is None:
        return jsonify({"error": _PLAYER_ERRORS[status]}), status
    return jsonify(data)


# ===== Game-night calendar (Phase 3.5) =====
def _json_for_page(data):
    return json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")


@app.route("/calendar", methods=['GET'])
def calendar_view():
    data, status = calendar_page.calendar_data(request.args)
    return render_template("calendar.html", data_json=_json_for_page(data),
                           error=calendar_page.error_text(status, request.args)
                           if status != 200 else ""), status


@app.route("/api/calendar", methods=['GET'])
def api_calendar():
    data, status = calendar_page.calendar_data(request.args)
    if status != 200:
        return jsonify({"error": calendar_page.error_text(status, request.args)}), status
    return jsonify(data)


# ===== Search (top bar) =====
@app.route("/api/search", methods=['GET'])
def api_search():
    data, status = search.run(request.args.get("q", ""))
    return jsonify(data), status


@app.route("/night/<day>", methods=['GET'])
def night_view(day):
    data, status = calendar_page.night_data(day)
    if status == 404:
        when = datetime.date.fromisoformat(day.strip())
        if mcc_site.night_summary(when):
            return redirect(f"/mcc/night/{day}")       # an MCC-only night
        if roots_h5.day_summary(when):
            return redirect(f"/roots/h5/{day}")        # a Halo 5 group day
    error = calendar_page.ERRORS.get(status, "")
    if status == 400:
        # an unreadable date is a page that does not exist (crawlers pick up template strings
        # such as /night/${esc(N.date)} from inline scripts); /api/night keeps its 400
        status = 404
    return render_template("night.html", data_json=_json_for_page(data), day=day,
                           error=error), status


@app.route("/api/night/<day>", methods=['GET'])
def api_night(day):
    data, status = calendar_page.night_data(day)
    if status != 200:
        return jsonify({"error": calendar_page.ERRORS[status]}), status
    return jsonify(data)


# ===== Most Wanted (Phase 4) =====
_WANTED_ERRORS = {503: "The bounty board is closed right now 🤠🔥 try later"}


@app.route("/most-wanted", methods=['GET'])
def most_wanted_view():
    data, status = most_wanted.page_data()
    return render_template("most_wanted.html", data_json=_json_for_page(data),
                           error=_WANTED_ERRORS.get(status, "")), status


@app.route("/api/most-wanted", methods=['GET'])
def api_most_wanted():
    data, status = most_wanted.page_data()
    if data is None:
        return jsonify({"error": _WANTED_ERRORS[status]}), status
    return jsonify(data)


@app.route("/blacklist", methods=['GET'])
def blacklist_view():
    data, status = most_wanted.blacklist_data()
    return render_template("blacklist.html", data_json=_json_for_page(data),
                           error=_WANTED_ERRORS.get(status, "")), status


@app.route("/api/blacklist", methods=['GET'])
def api_blacklist():
    data, status = most_wanted.blacklist_data()
    if data is None:
        return jsonify({"error": _WANTED_ERRORS[status]}), status
    return jsonify(data)


@app.route("/wingmen", methods=['GET'])
def wingmen_view():
    data, status = wingmen.page_data()
    return render_template("wingmen.html", data_json=_json_for_page(data),
                           error=_WANTED_ERRORS.get(status, "")), status


@app.route("/api/wingmen", methods=['GET'])
def api_wingmen():
    data, status = wingmen.page_data()
    if data is None:
        return jsonify({"error": _WANTED_ERRORS[status]}), status
    return jsonify(data)


# ===== Trees Roots: the group's story =====
_ROOTS_ERRORS = {503: "Our roots are unavailable right now 🌴🔥 try later"}


@app.route("/roots", methods=['GET'])
def roots_view():
    data, status = roots.page_data()
    return render_template("roots.html", data_json=_json_for_page(data),
                           error=_ROOTS_ERRORS.get(status, "")), status


@app.route("/api/roots", methods=['GET'])
def api_roots():
    data, status = roots.page_data()
    if data is None:
        return jsonify({"error": _ROOTS_ERRORS[status]}), status
    return jsonify(data)


@app.route("/roots/h5/<day>", methods=['GET'])
def roots_h5_day_view(day):
    data, status = roots_h5.day_data(day)
    return render_template("roots_h5_day.html", data_json=_json_for_page(data), day=day,
                           error=roots_h5.ERRORS.get(status, "")), status


@app.route("/api/roots/h5/<day>", methods=['GET'])
def api_roots_h5_day(day):
    data, status = roots_h5.day_data(day)
    if data is None:
        return jsonify({"error": roots_h5.ERRORS[status]}), status
    return jsonify(data)


# ===== Shenanigans: perfect games, Hold the Flag and the 69 Club =====
_SHENANIGANS_ERRORS = {503: "Shenanigans are unavailable right now 🌴🔥 try later"}


@app.route("/shenanigans", methods=['GET'])
def shenanigans_view():
    data, status = shenanigans.page_data()
    return render_template("shenanigans.html", data_json=_json_for_page(data),
                           error=_SHENANIGANS_ERRORS.get(status, "")), status


@app.route("/api/shenanigans", methods=['GET'])
def api_shenanigans():
    data, status = shenanigans.page_data()
    if data is None:
        return jsonify({"error": _SHENANIGANS_ERRORS[status]}), status
    return jsonify(data)


# ===== Gallery: clips and captures of the nights (clips.py, migration 013) =====
_CLIPS_ERRORS = {503: "The gallery is unavailable right now 🎬🔥 try later"}


@app.route("/media", methods=['GET'])
def media_view():
    data, status = clips.page_data()
    try:
        user = portal.current_user()
    except Exception:
        user = None
    return render_template("media.html", data_json=_json_for_page(data), user=user,
                           error=_CLIPS_ERRORS.get(status, "")), status


@app.route("/clips", methods=['GET'])
def clips_view():
    """Old address of the gallery: same filters, new page."""
    query = request.query_string.decode()
    return redirect("/media" + (f"?{query}" if query else ""), code=301)


@app.route("/api/media", methods=['GET'])
@app.route("/api/clips", methods=['GET'])
def api_clips():
    data, status = clips.page_data()
    if data is None:
        return jsonify({"error": _CLIPS_ERRORS[status]}), status
    return jsonify(data)


@app.route("/m/<path:key>", methods=['GET'])
def media_file(key):
    """Gallery images kept in the private R2 bucket (when R2_PUBLIC_BASE is not set). Keys never
    change (a new upload gets a new key), so browsers keep them for a year."""
    if not key.startswith("img/") or ".." in key or not r2.configured():
        return "", 404
    try:
        got = r2.get(key)
    except Exception as e:
        log(f"R2 read failed for {key}: {e!r}")
        return "", 503
    if got is None:
        return "", 404
    body, ctype = got
    return Response(body, mimetype=ctype,
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ===== Privacy policy and terms (needed for the YouTube API audit) =====
LEGAL_UPDATED = "December 4, 2026"


@app.route("/privacy", methods=['GET'])
def privacy_view():
    return render_template("legal.html", page="privacy", updated=LEGAL_UPDATED,
                           contact=(os.getenv("CONTACT_EMAIL") or "").strip())


@app.route("/terms", methods=['GET'])
def terms_view():
    return render_template("legal.html", page="terms", updated=LEGAL_UPDATED,
                           contact=(os.getenv("CONTACT_EMAIL") or "").strip())


# ===== FAQ: questions new (and old) Trees ask (faq.py), English and Spanish =====
@app.route("/faq", methods=['GET'])
def faq_view():
    return render_template("faq.html", sections={l: faq.page_data(l) for l in faq.LANGS})


# ===== Picture guides: /howto/<name> (howto.py; howto! in GroupMe links here) =====
@app.route("/howto", methods=['GET'])
@app.route("/howto/<name>", methods=['GET'])
def howto_view(name=howto.DEFAULT):
    if name not in howto.GUIDES:
        abort(404)
    image_url = url_for("static", filename=f"howto/{name}.png")
    return render_template("howto.html", guide=howto.GUIDES[name], image_url=image_url,
                           image_abs=nights.public_url() + image_url)


# ===== Soundboard: every announcer clip of the group (soundboard.py) =====
def _soundboard_data():
    pics = {}
    if db.enabled():
        try:
            pics = db.gamerpics()
        except Exception as e:   # the board works without pictures
            log(f"soundboard: gamerpics unavailable: {e}")
    return soundboard.page_data(url_for, pics)


@app.route("/soundboard", methods=['GET'])
def soundboard_view():
    return render_template("soundboard.html", data_json=_json_for_page(_soundboard_data()))


@app.route("/api/soundboard", methods=['GET'])
def api_soundboard():
    return jsonify(_soundboard_data())


# ===== Halo 5 archive: where it all began (snapshot only; never calls the Halo 5 API) =====
_HALO5_ERRORS = {404: "The Halo 5 archive has not been built yet 🛰️",
                 503: "The Halo 5 archive is unavailable right now 🛰️ try later"}


@app.route("/halo5", methods=['GET'])
def halo5_view():
    data, status = halo5.page_data()
    return render_template("halo5.html", data_json=_json_for_page(data),
                           error=_HALO5_ERRORS.get(status, "")), status


@app.route("/api/halo5", methods=['GET'])
def api_halo5():
    data, status = halo5.page_data()
    if data is None:
        return jsonify({"error": _HALO5_ERRORS[status]}), status
    return jsonify(data)


# ===== Halo: MCC archive and its group nights (snapshot only, mcc_site.py) =====
@app.route("/mcc", methods=['GET'])
def mcc_view():
    data, status = mcc_site.page_data()
    return render_template("mcc.html", data_json=_json_for_page(data),
                           error=mcc_site.ARCHIVE_ERRORS.get(status, "")), status


@app.route("/api/mcc", methods=['GET'])
def api_mcc():
    data, status = mcc_site.page_data()
    if data is None:
        return jsonify({"error": mcc_site.ARCHIVE_ERRORS[status]}), status
    return jsonify(data)


@app.route("/mcc/night/<day>", methods=['GET'])
def mcc_night_view(day):
    data, status = mcc_site.night_data(day)
    return render_template("mcc_night.html", data_json=_json_for_page(data), day=day,
                           error=mcc_site.ERRORS.get(status, "")), status


@app.route("/api/mcc/night/<day>", methods=['GET'])
def api_mcc_night(day):
    data, status = mcc_site.night_data(day)
    if data is None:
        return jsonify({"error": mcc_site.ERRORS[status]}), status
    return jsonify(data)


# Pictures stored in Neon (Halo 5 spartans, map art) never change once saved: keep them in
# memory so each one is read from Neon once per deploy, not once per visitor (network transfer).
_IMG_CACHE = {}
_IMG_CACHE_MAX = int(os.getenv("IMG_CACHE_MB", "40")) * 1024 * 1024
_img_lock = threading.Lock()


def _db_image(key, load):
    """bytes or None, from memory when possible. Misses (None) are not kept."""
    with _img_lock:
        if key in _IMG_CACHE:
            return _IMG_CACHE[key]
    data = load()
    if data is not None:
        data = bytes(data)
        with _img_lock:
            used = sum(len(v) for v in _IMG_CACHE.values())
            if used + len(data) <= _IMG_CACHE_MAX:
                _IMG_CACHE[key] = data
    return data


@app.route("/halo5/img/<int:xuid>/<kind>.png", methods=['GET'])
def halo5_image(xuid, kind):
    if kind not in ("spartan", "emblem") or not db.enabled():
        return "", 404
    try:
        png = _db_image(("h5", xuid, kind), lambda: db.h5_image(xuid, kind))
    except Exception as e:
        log(f"Halo 5 image failed: {e!r}")
        return "", 503
    if png is None:
        return "", 404
    return Response(png, mimetype="image/png",
                    headers={"Cache-Control": "public, max-age=604800, immutable"})


# ===== Maps & Modes: the catalog (maps.py) =====
_MAPS_ERROR = "The map catalog is unavailable right now 🗺️🔥 try later"


def _maps_view(tab):
    """Maps, Modes and Records: one page, three tabs (templates/maps.html). The catalog comes
    from the database (maps.py), the records from the Google Sheet: each tab works without
    the other's source."""
    data, status = maps_page.page_data()
    try:
        records = site_data()["records"]
    except Exception as e:
        log(f"Error leyendo la hoja para la web: {e!r}")
        records = None
    if data is None:
        data = maps_page.empty()
    ok = records is not None if tab == "records" else not data.get("unavailable")
    return render_template("maps.html", tab=tab, data_json=_json_for_page(data),
                           records_json=_json_for_page(records)), 200 if ok else 503


@app.route("/maps", methods=['GET'])
def maps_view():
    return _maps_view("maps")


@app.route("/modes", methods=['GET'])
def modes_view():
    return _maps_view("modes")


@app.route("/api/maps", methods=['GET'])
def api_maps():
    data, status = maps_page.page_data()
    if data is None:
        return jsonify({"error": _MAPS_ERROR}), status
    return jsonify(data)


@app.route("/maps/img/<name>.webp", methods=['GET'])
def map_image(name):
    kind = "thumb" if name.endswith("-thumb") else "image"
    map_key = name[:-6] if kind == "thumb" else name
    if not 0 < len(map_key) <= 120 or "/" in map_key or not db.enabled():
        return "", 404
    try:
        webp = _db_image(("map", map_key, kind), lambda: db.map_art_image(map_key, kind))
    except Exception as e:
        log(f"Map image failed: {e!r}")
        return "", 503
    if webp is None:
        return "", 404
    return Response(webp, mimetype="image/webp",
                    headers={"Cache-Control": "public, max-age=2592000, immutable"})


def _check_sheets():
    sheets._values(sheets.MEMBERS_SHEET)  # uses the 5-minute cache
    return "ok"


DB_HEALTH_TIMEOUT = float(os.getenv("DB_HEALTH_TIMEOUT", "4"))


def _check_database():
    return db.health(timeout=DB_HEALTH_TIMEOUT)


# ===== Trees Wrapped: the year in Halo (wrapped.py) =====
def _wrapped_page(gamertag=None):
    try:
        user = portal.current_user()
    except Exception:
        user = None
    admin = bool(user and user.get("admin"))
    is_open = wrapped.revealed()
    base = {"reveal": wrapped.reveal_at().isoformat(), "year": wrapped.year(),
            "me": wrapped.slug(user["gamertag"]) if user else None, "preview": admin and not is_open,
            "intro_sound": url_for("static", filename="sounds/fx/spectacular-2026.mp3"),
            "callouts": callouts.callout_map(url_for)}
    if not (is_open or admin):
        return dict(base, mode="teaser"), 200
    try:
        data = wrapped.cached()
    except Exception as e:
        print(f"wrapped: {e!r}", flush=True)
        return dict(base, mode="error"), 503
    if not data:
        return dict(base, mode="empty"), 200
    if gamertag is None:
        return dict(base, mode="group", wrapped=data), 200
    tree = wrapped.find_tree(data, gamertag)
    if not tree:
        return dict(base, mode="missing", wrapped=data, asked=gamertag), 404
    return dict(base, mode="tree", wrapped=data, tree=tree), 200


@app.route("/wrapped", methods=['GET'])
@app.route("/wrapped/<path:gamertag>", methods=['GET'])
def wrapped_view(gamertag=None):
    page, code = _wrapped_page(gamertag)
    return render_template("wrapped.html", data_json=_json_for_page(page), page=page), code


@app.route("/api/wrapped", methods=['GET'])
@app.route("/api/wrapped/<path:gamertag>", methods=['GET'])
def api_wrapped(gamertag=None):
    page, code = _wrapped_page(gamertag)
    return jsonify(page), code


# ===== Status page for admins (status.py) =====
def _status_user():
    try:
        user = portal.current_user()
    except Exception:
        user = None
    return user if user and user.get("admin") else None, user


@app.route("/status", methods=['GET'])
def status_view():
    admin, user = _status_user()
    if not admin:
        return render_template("status.html", data_json="null", user=user), (403 if user else 401)
    data = status_page.cached(force=bool(request.args.get("refresh")))
    return render_template("status.html", data_json=_json_for_page(data), user=admin)


@app.route("/api/status", methods=['GET'])
def api_status():
    admin, user = _status_user()
    if not admin:
        return jsonify({"error": "admins only" if user else "login"}), (403 if user else 401)
    return jsonify(status_page.cached(force=bool(request.args.get("refresh"))))


@app.route("/health", methods=['GET'])
def health():
    """Light check for the uptime monitor and Render. /health?deep=1 also checks Google Sheets
    and the database (keep the uptime monitor on the light one: the deep one wakes Neon up).
    Always answers 200 while the bot process is alive; a failing check shows as "degraded"."""
    body = {
        "status": "ok",
        "version": VERSION,
        "python": platform.python_version(),
        "uptime_s": int(time.time() - STARTED_AT),
        "checks": {
            "groupme_bot_id": "ok" if GROUPME_BOT_ID else "missing",
            "webhook_token": "on" if WEBHOOK_TOKEN else "off",
            "alerts": "on" if os.getenv("DISCORD_ALERT_WEBHOOK") else "off",
            "daily_scheduler": "on" if os.getenv("GH_DISPATCH_TOKEN") else "off",
        },
    }
    if request.args.get("deep"):
        # both checks run at the same time, each with its own short timeout
        sheets_job = _side_executor.submit(_check_sheets)
        db_job = _side_executor.submit(_check_database) if db.enabled() else None
        try:
            body["checks"]["sheets"] = sheets_job.result(timeout=8)
        except FutureTimeout:
            body["checks"]["sheets"] = "timeout"
        except Exception as e:
            body["checks"]["sheets"] = f"error: {type(e).__name__}"
        if db_job is None:
            body["checks"]["database"] = "off"
        else:
            try:
                info = db_job.result(timeout=DB_HEALTH_TIMEOUT + 1)
                body["checks"]["database"] = info["status"]
                body["last_ingest"] = info["last_ingest"]
            except FutureTimeout:
                body["checks"]["database"] = "timeout"
            except Exception as e:
                body["checks"]["database"] = f"error: {type(e).__name__}"
    if any(v not in ("ok", "on", "off") for v in body["checks"].values()):
        body["status"] = "degraded"
    return jsonify(body), 200


@app.before_request
def _daily_job_check():
    """On every request (the uptime monitor pings every 5 min), check in the
    background whether today's records job or the night ingestion still has to be started."""
    if request.environ.get("treebot.still"):
        return None                   # still.py is copying this page
    _side_executor.submit(scheduler.maybe_run_all)
    if still.due():
        _side_executor.submit(still.make, _still_get)
    if _asleep():
        return _asleep_answer()       # outside opening hours: no query, Neon keeps sleeping
    copy = _open_copy()
    if copy is not None:
        return copy                   # the saved copy is up to date: no query either
    # never for light pages: one robots.txt or picture must not wake the database up
    if request.method != "POST" and not site_hours.light(request.path) \
            and sitecache.due(request.path):
        # page caches last hours; one tiny query tells whether the data changed (sitecache.py)
        _side_executor.submit(sitecache.run_check)


def _wants_live():
    """Logged in to /manage, or pressed "Wake the site"."""
    if request.cookies.get(site_hours.COOKIE):
        return True
    # only look at the session when there is one: reading it adds "Vary: Cookie", bad for the CDN
    return portal.configured() and app.config["SESSION_COOKIE_NAME"] in request.cookies \
        and bool(session.get("xuid"))


def _asleep():
    return db.enabled() and site_hours.asleep(request.method, request.path,
                                              request.cookies.get(site_hours.COOKIE), _wants_live())


def _copy_response(html):
    return Response(html, mimetype="text/html", headers={"Cache-Control": still.EDGE_CACHE})


def _open_copy():
    """While the site is open: the saved copy for visitors, or None to build the page live."""
    if request.method not in ("GET", "HEAD") or not db.enabled() or site_hours.hours() is None \
            or site_hours.light(request.path) or _wants_live():
        return None
    html = still.page(request.path, request.query_string.decode(errors="replace"), "", is_open=True)
    return None if html is None else _copy_response(html)


def _asleep_answer():
    """Outside opening hours: the saved copy of the page (still.py), or the "asleep" page."""
    headers = {"Retry-After": str(site_hours.seconds_to_open()), "Cache-Control": "no-store"}
    path = request.path
    if path.startswith("/api/"):
        return jsonify({"error": "Saved copy: wake the site to use this.", "asleep": True,
                        "open": site_hours.label()}), 503, headers
    if path.startswith(("/maps/img/", "/halo5/img/")):
        got = still.image(path)
        if got is None:
            return "", 404, {"Cache-Control": "no-store"}
        return Response(got[0], mimetype=got[1], headers={"Cache-Control": "public, max-age=604800"})
    query = request.query_string.decode(errors="replace")
    target = request.full_path if query else path
    html = still.page(path, query, target)
    if html is not None:
        return _copy_response(html)
    return render_template("asleep.html", hours=site_hours.label(), next=target), 503, headers


def _still_get(path):
    """A page of this site as a visitor who is not logged in sees it (for still.py)."""
    with app.test_client(use_cookies=False) as client:
        r = client.get(path, environ_overrides={"treebot.still": True})
        return r.status_code, r.get_data(), r.content_type or ""


@app.after_request
def _note_night(response):
    """Night pages opened while the site is open are kept for the hours it sleeps."""
    if request.method == "GET" and response.status_code == 200 and site_hours.hours() \
            and request.path.startswith(still.NIGHTS) and response.mimetype == "text/html" \
            and not request.environ.get("treebot.still") and not _wants_live() \
            and "s-maxage" not in response.headers.get("Cache-Control", ""):
        still.note(request.path, request.query_string.decode(errors="replace"), response.get_data())
    if request.method == "POST" and response.status_code < 300 and \
            request.path.startswith("/api/manage/") and "/suggest" not in request.path:
        still.ask(gallery=True)       # the gallery changed: new copies soon
    return response


@app.route("/publish", methods=["POST"])
def publish_copies():
    """The GitHub jobs call this after writing to the database (publish.py)."""
    force = request.headers.get("X-Publish-Force") == "1"
    if not publish.verify(request.headers.get("X-Publish-Time", ""), force,
                          request.headers.get("X-Publish-Signature", "")):
        return "forbidden", 403
    still.ask(force)
    return "ok", 202


@app.route("/wake", methods=["POST"])
def wake():
    """The "Wake the site" button: this browser uses the site normally for an hour."""
    answer = redirect(site_hours.safe_next(request.form.get("next")), code=303)
    answer.set_cookie(site_hours.COOKIE, "1", max_age=site_hours.WAKE_MINUTES * 60,
                      httponly=True, samesite="Lax", secure=bool(os.getenv("RENDER")))
    return answer


@app.route("/robots.txt", methods=["GET"])
def robots():
    return Response(site_hours.ROBOTS, mimetype="text/plain",
                    headers={"Cache-Control": "public, max-age=86400"})

# ==============================
# WEBHOOK DE GROUPME
# ==============================
@app.route('/', methods=['POST'])
def webhook():
    if WEBHOOK_TOKEN and not hmac.compare_digest(request.args.get("token", ""), WEBHOOK_TOKEN):
        log("Webhook rejected: wrong or missing token")
        return "forbidden", 403

    data = request.get_json(silent=True) or {}
    log(f"Recieved {data}")

    # ===== Ignorar respuestas del propio bot =====
    if data.get('sender_type') == 'bot' or data.get('name', '') == BOT_NAME:
        # ...except to remember the id of an upload summary (a reply to it confirms or fixes it)
        if uploads.PROMPT_RE.search(data.get('text') or ''):
            _side_executor.submit(uploads.remember_prompt, data.get('text'), data.get('id'))
        return "ok", 200

    # Answer GroupMe right away; the command runs in the background.
    _executor.submit(_handle_safely, data)
    return "ok", 200


def _handle_safely(data):
    try:
        handle_message(data)
    except Exception as e:
        log(f"Error handling message: {e!r}")
        alerts.send(f"The bot failed handling `{(data.get('text') or '')[:80]}`: "
                    f"{type(e).__name__}: {str(e)[:200]}", key="handle-message")


def handle_message(data):
    """Everything the bot does with a GroupMe message (same behavior as v1.0)."""
    originaldata = data.get('text') or ''
    text = normalize(originaldata)
    name = data.get('name', '')
    sender_id = data.get('sender_id', '')

    # Small pause so the answer shows up after the member's message
    time.sleep(1)

    byebye = [
        f"night-night {name}", f"sweet dreams, I love you {name}", 
        "Bye Fucker", f"Adiós {name}", 
        f"Yeah, go away already. Everyone!, {name} is gone, lets play!"
    ]
    hihi = ["Hello", "Mande", "Yes?", "Hola", "uh?", f"{name}?"]
    rules_text = (
        "These are the Group rules (They also apply for the parties and any communication channels as a group)\n"
        "-) No discrimination\n-) No religion\n-) No politics (including other countries)\n-) No spamming"
    )
    rude = [
        f"Say that one more time and I wont sell you my bath water again.", f"Fuck you {name}", 
        "Yeah right, says the halo 4 lover", "Watch Out, this one learned from Drawn Together...🤪🤪",
        "Oh no, what do I do now? 💥💥 ", "No, tu chinga tu madre. pinche perro aguado", 
        "Nice . . . ", "I guess I'll cry now. or not, maybe ill find you and eat your waffles",
        "Is this the kind of language we're expected to use? I could have been cursing all this time. "
    ]
    ftbb = [
        "Fuck that bottom bitch", "hahaha Are you the new guy?", 
        "Well, lets say you might need to be central time","Tunisia Basketball Federation",
        "You have to ask burrito about it", "You have to ask Man of War about it, fr",
        "Dont be noosy", f"What is {name}?"
    ]
    spanish = [
        "Si", "Sometimes", "Yeah, turns out my father is Mexican, Can You belive it? I guess not everyone is going up the border after all", 
        "Yes but please dont tell ICE", "Yes sir, I can order TexMex the right way", "👍 🤠"
    ]
    trees = [
        "IntangibleFancy, He is 50% Intangible and 50% Fancy", "Andrew Says Ni, and some times says, hell no!! 🔫🔫",
        "S O Tyrik", "BattlebornValor", "Dark Samurai112", "TheDuDEwithAGuN if we ever see him playing",
        "Hmmvvee98, S7 sniper here ❎", "Hidan while cursing on spanish", "K00PA00, just like the one on mario bros",
        "Burrito, whenever he is not a simp with Kama", 
        "JRush77, you know how they say men are killers but gay people slay! ",
        "Nut but after bowls time", 
        "snakemagic, driving us to the victory, but please dont get out of the turrret, He's got the reptile yuyu 🐍🧙",
        "Man Of War, Set the defense, with a Hammer please 💢🔨", "Kama At Me Bro, or Sister", "Sinoooooooova, it's a Sinova"
    ]

    # ===== Comandos exactos =====
    comandos = {
        "bot?": lambda: send_message(random.choice(hihi)),
        "back out": lambda: send_message("Bowls Time!"),
        "backout": lambda: send_message("Bowls Time!"),
        "good bot": lambda: send_message("🐶"),
        "do you speak spanish?": lambda: send_message(random.choice(spanish)),
        "bot do you speak spanish?": lambda: send_message(random.choice(spanish)),
        "rules!": lambda: send_message(rules_text if random.randint(1,10)<8 else f"You know, I like you {name}, have this:\n https://www.youtube.com/watch?v=GaAUS0GsG_M"),
        "fuck me": lambda: send_message("If you gave a chance I would take it 🎵🎵") if name == "Man Of War" else None,
        "thats it for me boys": lambda: send_message(random.choice(byebye)),
        "that's it for me boys": lambda: send_message(random.choice(byebye)),
        "bye bye": lambda: send_message(random.choice(byebye)),
        "settings!": lambda: send_message(
            '***SENSITIVITY AND ACCELERATION \nlook acceleration 3.5\nlook sensitivity horizontal 3.5\nlook sensitivity vertical 3.5\n'
            '***TRIGGER DEADZONE\nLeft Inner DeadZone 0%\nLeft outer DeadZone 55%\nRight inner DeadZone 0%\nRight outer DeadZone 55%\n'
            '***MOVE THUMSTICK\ncenter Dedzone 1\nMax Input threshold 0.0\nAxial deadzone 0.0\n'
            '***LOOK THUMSTICK\nCenter deadzone 0\nMax Input threshold 0\nAxial deadzone 0.0'
        ),
        "fuck you bot": lambda: send_message(random.choice(rude)),
        "who is the best at halo?": lambda: send_message(random.choice(trees)),
        "what does ftbb mean?": lambda: send_message(random.choice(ftbb)),
        "random!": lambda: cmd_random_image(),
        "snakemagic!": lambda: cmd_snakemagic(),
        "snake!": lambda: cmd_snakemagic(),
        "mystats!": lambda: cmd_mystats(sender_id),
        "wrapped!": lambda: cmd_wrapped(sender_id),
        "ggs": lambda: cmd_ggs(),
        "ggs!": lambda: cmd_ggs(),
        "wanted!": lambda: cmd_wanted(),
        "mostwanted!": lambda: cmd_wanted(),
        "butthole!": lambda: send_message("you have reached the butthole limit of the month"),
        "menu!": lambda: send_message(show_help()),
        "menu": lambda: send_message(show_help()),
        "help": lambda: send_message(show_help()),
    }

    # ===== Comandos con argumento (ej. "records! breaker") =====
    con_argumento = {
        "heavyrecords!": "heavies",
        "squadrecords!": "squad",
        "records!": "btb",
    }

    # Gallery manager login (login! 123456 / entrar! 123456) and uploads: upload!/subir!,
    # confirm!/cancel! and replies to the bot's summaries
    if not (name == "GroupMe" or data.get("system")):
        if portal.handle_login(data, send_message) or uploads.handle(data, send_message) \
                or xbox_clips.handle(data, send_message):
            still.ask(gallery=True)   # an upload may have changed a page
            return

    # Mensaje del sistema de GroupMe cuando alguien cambia su nombre
    if name == "GroupMe" and "changed name to" in originaldata:
        cmd_changed_name(originaldata)
    elif (name == "GroupMe" or data.get("system")) and joined_names(originaldata):
        cmd_welcome(originaldata)
    elif text.startswith("iam!"):
        cmd_iam(sender_id, name, originaldata.strip()[4:])
    elif text in comandos:
        comandos[text]()
    elif text.split(" ", 1)[0] in ("howto!", "how-to!", "guide!"):
        cmd_howto(text.split(" ", 1)[1] if " " in text else "")
    else:
        for prefix, kind in con_argumento.items():
            if text.startswith(prefix):
                cmd_records(kind, text[len(prefix):])
                break

# ==============================
# FIN DEL ARCHIVO
# ==============================
if __name__ == '__main__':
    app.run(debug=True)
