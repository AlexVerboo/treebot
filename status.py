"""
Status page (/status, admins only): is everything alive?

One screen that answers "is something broken?" without opening Render, GitHub, Neon and
Cloudflare one by one. Each check is a light (ok / warn / bad / off) plus a short detail and,
when it is not ok, a hint of what to do. Never shows secret values: only whether they are set.

Checks:
  - Workflows (GitHub API with GH_DISPATCH_TOKEN): last run of each workflow, and whether the
    ones that should run every day/hours ran recently enough (STALE_HOURS).
  - GH_DISPATCH_TOKEN itself: valid, and how many days until it expires (fine-grained tokens send
    the date in the github-authentication-token-expiration header).
  - Database (Neon): answers, last ingestion and how it ended; full history progress.
  - Gallery: videos waiting for YouTube, failed uploads, the "forced private" lock; GroupMe
    uploads waiting for confirm!.
  - Render variables: which of the expected ones are set (names only).
  - The bot's own scheduler: which daily jobs it already started today.

The result is cached for CACHE_SECONDS so refreshing the page does not hammer the APIs.
Secrets map: docs/secrets.md.
"""

import datetime as dt
import os
import threading
import time

import requests

import db
import scheduler

CACHE_SECONDS = 60
GH_TIMEOUT = 8
WARN_TOKEN_DAYS = 14

# workflow file -> (label, hours without a successful run before it counts as stale; None = no limit)
WORKFLOWS = [
    ("ingest.yml", "Ingest matches", 26),
    ("update-records.yml", "Update Halo records", 26),
    ("xbox.yml", "Xbox clips", 14),
    ("youtube.yml", "Upload to YouTube", 14),
    ("history.yml", "Full history", None),
    ("ggs.yml", "GGs summary", None),
    ("database.yml", "Database", None),
    ("tests.yml", "Tests", None),
]

# Render variables the site expects (names only). (name, what breaks without it, required?)
RENDER_VARS = [
    ("GROUPME_BOT_ID", "the bot cannot post in GroupMe", True),
    ("DATABASE_URL", "no database: pages fall back to v1", True),
    ("GH_DISPATCH_TOKEN", "the bot cannot start workflows (ggs!, nightly jobs, YouTube)", True),
    ("SESSION_SECRET", "/manage login is off", True),
    ("R2_ACCOUNT_ID", "captures cannot be stored", True),
    ("R2_ACCESS_KEY_ID", "captures cannot be stored", True),
    ("R2_SECRET_ACCESS_KEY", "captures cannot be stored", True),
    ("R2_BUCKET", "captures cannot be stored", True),
    ("YOUTUBE_CHANNEL_ID", "TreesTV shows 'Coming soon'", True),
    ("GOOGLE_CREDENTIALS_JSON", "the Google Sheet cannot be read", True),
    ("WEBHOOK_TOKEN", "the GroupMe webhook is not protected", False),
    ("DISCORD_ALERT_WEBHOOK", "no alerts in #bot-alerts", False),
    ("MEDIA_ADMINS", "default admins are used", False),
    ("CONTACT_EMAIL", "/privacy has no contact address", False),
]

_cache = {"at": 0.0, "data": None}
_lock = threading.Lock()


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(v):
    if v is None:
        return None
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return str(v)


def _parse(ts):
    try:
        return dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _check(key, name, light, detail, hint="", group="", link=None):
    return {"key": key, "name": name, "light": light, "detail": detail, "hint": hint,
            "group": group, "link": link}


# ==============================
# GitHub
# ==============================
def _gh_headers(token):
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def github_token(token, http=requests, now=None):
    """Check of GH_DISPATCH_TOKEN: valid? days until it expires?"""
    if not token:
        return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", "bad", "Not set on Render.",
                      "Without it ggs!, the nightly jobs and the YouTube uploads do not start.",
                      group="GitHub")
    now = now or _now()
    try:
        r = http.get(f"https://api.github.com/repos/{scheduler.GH_REPO}",
                     headers=_gh_headers(token), timeout=GH_TIMEOUT)
    except requests.exceptions.RequestException as e:
        return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", "warn",
                      f"GitHub did not answer ({type(e).__name__}).", group="GitHub")
    if r.status_code in (401, 403):
        return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", "bad",
                      f"GitHub rejects it (HTTP {r.status_code}): expired or revoked.",
                      "Create a new fine-grained token (Actions: read and write on AlexVerboo/treebot) "
                      "and paste it in Render → Environment. See docs/secrets.md.", group="GitHub")
    if r.status_code >= 400:
        return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", "warn",
                      f"GitHub answered HTTP {r.status_code}.", group="GitHub")
    exp = (r.headers.get("github-authentication-token-expiration") or "").strip()
    if not exp:
        return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", "ok",
                      "Valid, no expiration date.", group="GitHub")
    when = None
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d"):
        try:
            when = dt.datetime.strptime(exp, fmt).replace(tzinfo=dt.timezone.utc)
            break
        except ValueError:
            continue
    if when is None:
        return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", "ok",
                      f"Valid, expires {exp}.", group="GitHub")
    days = (when - now).days
    light = "bad" if days < 3 else "warn" if days < WARN_TOKEN_DAYS else "ok"
    hint = ("Renew it before it expires (docs/secrets.md); GH_SECRETS_TOKEN in GitHub "
            "probably expires around the same date.") if light != "ok" else ""
    return _check("gh_token", "GitHub token (GH_DISPATCH_TOKEN)", light,
                  f"Valid, expires {when.date().isoformat()} ({days} days).", hint, group="GitHub")


def workflow_runs(token, http=requests, now=None):
    """One check per workflow: last run and, for the scheduled ones, whether it is stale."""
    now = now or _now()
    out = []
    for wf, label, stale_h in WORKFLOWS:
        url = f"https://api.github.com/repos/{scheduler.GH_REPO}/actions/workflows/{wf}/runs"
        link = f"https://github.com/{scheduler.GH_REPO}/actions/workflows/{wf}"
        try:
            r = http.get(url, headers=_gh_headers(token), params={"per_page": 15},
                         timeout=GH_TIMEOUT)
            r.raise_for_status()
            runs = r.json().get("workflow_runs", [])
        except (requests.exceptions.RequestException, ValueError) as e:
            out.append(_check(f"wf:{wf}", label, "warn", f"Could not read its runs ({type(e).__name__}).",
                              group="Workflows", link=link))
            continue
        runs = [x for x in runs if x.get("conclusion") not in ("cancelled", "skipped")]
        if not runs:
            out.append(_check(f"wf:{wf}", label, "off", "No runs yet.", group="Workflows", link=link))
            continue
        last = runs[0]
        when = _parse(last.get("created_at"))
        ago = _ago(now, when)
        title = last.get("display_title") or label
        state = last.get("conclusion") or last.get("status") or "?"
        ok_runs = [x for x in runs if x.get("conclusion") == "success"]
        last_ok = _parse(ok_runs[0].get("created_at")) if ok_runs else None
        detail = f"Last: {title} · {state} · {ago}."
        light, hint = "ok", ""
        if state == "failure":
            light = "bad" if stale_h else "warn"
            hint = "Open the run to see the error; #bot-alerts usually has it too."
        elif state in ("in_progress", "queued", "waiting", "pending"):
            light = "ok"
        if stale_h and (last_ok is None or (now - last_ok).total_seconds() > stale_h * 3600):
            light = "bad"
            detail += f" No successful run in {stale_h} h" + (f" (last success {_ago(now, last_ok)})." if last_ok else ".")
            hint = hint or "Start it by hand in GitHub → Actions; if it keeps failing, check its secrets."
        elif last_ok and state != "success":
            detail += f" Last success {_ago(now, last_ok)}."
        out.append(_check(f"wf:{wf}", label, light, detail, hint, group="Workflows",
                          link=last.get("html_url") or link))
    return out


def _ago(now, when):
    if when is None:
        return "never"
    s = int((now - when).total_seconds())
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{s // 60} min ago"
    if s < 172800:
        return f"{s // 3600} h ago"
    return f"{s // 86400} days ago"


# ==============================
# Database and gallery
# ==============================
def database(now=None):
    now = now or _now()
    if not db.enabled():
        return [_check("db", "Database (Neon)", "bad", "DATABASE_URL is not set.", group="Data")]
    try:
        info = db.status_overview()
    except Exception as e:
        return [_check("db", "Database (Neon)", "bad", f"Does not answer ({type(e).__name__}).",
                       "Neon may be waking up (try again in a minute) or over its free quota: "
                       "check console.neon.tech.", group="Data")]
    out = [_check("db", "Database (Neon)", "ok", "Answers.", group="Data")]

    runs = info["ingest_runs"]
    if not runs:
        out.append(_check("ingest", "Last ingestion", "warn", "No ingestion runs saved yet.", group="Data"))
    else:
        last = runs[0]
        started = last["started_at"]
        light = {"ok": "ok", "partial": "warn", "running": "ok", "failed": "bad"}.get(last["status"], "warn")
        if last["status"] == "running" and started and (now - started).total_seconds() > 3 * 3600:
            light, last["status"] = "warn", "stuck in running"
        okrun = next((r for r in runs if r["status"] == "ok"), None)
        detail = (f"{last['source']} · {last['status']} · {_ago(now, started)} · "
                  f"{last['new_matches']} new matches.")
        hint = ""
        if okrun is None or (now - okrun["started_at"]).total_seconds() > 30 * 3600:
            light = "bad"
            detail += " No good ingestion in 30 h."
            hint = ("Usually the Halo login: run 'Ingest matches' by hand and read the error. "
                    "If it says the refresh token is invalid, follow docs/secrets.md → HALO_REFRESH_TOKEN.")
        out.append(_check("ingest", "Last ingestion (Halo API)", light, detail, hint, group="Data"))

    m = info["media"]
    lock = m.get("yt_lock")
    if lock:
        out.append(_check("yt_lock", "YouTube uploads", "bad",
                          "Stopped: YouTube forced a video to private (API project not audited yet).",
                          "Wait for the audit; then: python yt_upload.py unlock (Database workflow).",
                          group="Gallery"))
    waiting, failed = m.get("yt_waiting", 0), m.get("yt_failed", 0)
    oldest = m.get("yt_oldest")
    light = "ok"
    detail = f"{waiting} video(s) waiting for YouTube, {failed} gave up."
    if waiting and oldest and (now - oldest).total_seconds() > 24 * 3600:
        light = "warn"
        detail += f" Oldest waiting since {_ago(now, oldest)}."
    if failed:
        light = "warn"
    hint = ("Check the 'Upload to YouTube' runs. Failed ones can be retried from /manage."
            if light != "ok" else "")
    out.append(_check("yt_queue", "YouTube queue", light, detail, hint, group="Gallery"))
    out.append(_check("media", "Gallery content", "ok",
                      f"{m.get('videos', 0)} clips · {m.get('images', 0)} captures · "
                      f"{m.get('hidden', 0)} hidden · {m.get('awaiting', 0)} waiting for confirm!.",
                      group="Gallery"))

    h = info.get("history")
    if h:
        pend = h.get("pending", 0)
        out.append(_check("history", "Full history", "ok" if not h.get("failed") else "warn",
                          f"{h.get('scanned', 0)}/{h.get('members', 0)} members scanned · "
                          f"{h.get('done', 0)} matches filled · {pend} pending · {h.get('failed', 0)} failed.",
                          group="Data"))
    return out


# ==============================
# Render variables and scheduler
# ==============================
def render_vars():
    missing_req = [n for n, _, req in RENDER_VARS if req and not (os.getenv(n) or "").strip()]
    missing_opt = [n for n, _, req in RENDER_VARS if not req and not (os.getenv(n) or "").strip()]
    rows = [{"name": n, "set": bool((os.getenv(n) or "").strip()), "why": why, "required": req}
            for n, why, req in RENDER_VARS]
    if missing_req:
        light, detail = "bad", "Missing: " + ", ".join(missing_req) + "."
    elif missing_opt:
        light, detail = "ok", "All required ones set. Optional not set: " + ", ".join(missing_opt) + "."
    else:
        light, detail = "ok", "All set."
    return _check("env", "Render variables", light, detail,
                  "Render → treebot → Environment." if missing_req else "", group="Render"), rows


def scheduler_jobs():
    today = _now().date()
    rows = []
    for name, j in scheduler.JOBS.items():
        rows.append({"job": name, "label": j.label, "at_utc": j.at_utc,
                     "done_today": j.done_date == today})
    return rows


# ==============================
# Everything
# ==============================
def build(http=requests, now=None):
    now = now or _now()
    token = (os.getenv("GH_DISPATCH_TOKEN") or "").strip()
    checks = [github_token(token, http=http, now=now)]
    if token:
        checks += workflow_runs(token, http=http, now=now)
    else:
        checks.append(_check("wf", "Workflows", "off", "Needs GH_DISPATCH_TOKEN to read them.",
                             group="Workflows"))
    checks += database(now=now)
    env_check, env_rows = render_vars()
    checks.append(env_check)
    order = {"bad": 0, "warn": 1, "ok": 2, "off": 3}
    worst = min((c["light"] for c in checks if c["light"] != "off"), key=order.get, default="ok")
    return {
        "overall": worst,
        "counts": {k: sum(c["light"] == k for c in checks) for k in order},
        "checks": checks,
        "env": env_rows,
        "jobs": scheduler_jobs(),
        "checked_at": now.isoformat(timespec="seconds"),
    }


def cached(force=False, **kw):
    with _lock:
        if not force and _cache["data"] and time.time() - _cache["at"] < CACHE_SECONDS:
            return _cache["data"]
    data = build(**kw)
    with _lock:
        _cache.update(at=time.time(), data=data)
    return data


def clear_cache():
    _cache.update(at=0.0, data=None)
