"""Status page /status (status.py): GitHub token and workflow checks, database numbers, access."""

import datetime as dt

import app as bot
import db
import status
from test_portal import site  # noqa: F401  (fixture)

NOW = dt.datetime(2026, 12, 5, 18, 0, tzinfo=dt.timezone.utc)


class Resp:
    def __init__(self, code=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = code, payload or {}, headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        import requests
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")


class FakeGH:
    def __init__(self, runs=None, token_code=200, expires=None):
        self.runs, self.token_code, self.expires = runs or {}, token_code, expires

    def get(self, url, headers=None, params=None, timeout=None):
        if "/actions/workflows/" in url:
            wf = url.split("/actions/workflows/")[1].split("/")[0]
            return Resp(payload={"workflow_runs": self.runs.get(wf, [])})
        h = {"github-authentication-token-expiration": self.expires} if self.expires else {}
        return Resp(self.token_code, headers=h)


def run(hours_ago, conclusion="success", title=None):
    t = (NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"created_at": t, "conclusion": conclusion, "status": "completed",
            "display_title": title, "html_url": "https://github.com/x"}


def by_key(checks):
    return {c["key"]: c for c in checks}


# ==============================
# Pure (fake GitHub)
# ==============================
def test_token_checks():
    assert status.github_token("", now=NOW)["light"] == "bad"
    assert status.github_token("t", http=FakeGH(token_code=401), now=NOW)["light"] == "bad"
    assert status.github_token("t", http=FakeGH(), now=NOW)["light"] == "ok"
    soon = status.github_token("t", http=FakeGH(expires="2026-12-12 06:00:00 UTC"), now=NOW)
    assert soon["light"] == "warn" and "6 days" in soon["detail"]
    later = status.github_token("t", http=FakeGH(expires="2027-03-01 06:00:00 UTC"), now=NOW)
    assert later["light"] == "ok" and "2027-03-01" in later["detail"]
    gone = status.github_token("t", http=FakeGH(expires="2026-12-06 06:00:00 UTC"), now=NOW)
    assert gone["light"] == "bad"


def test_workflow_staleness():
    gh = FakeGH(runs={
        "ingest.yml": [run(3, title="Ingest matches (night)"), run(10)],
        "update-records.yml": [run(2, "failure"), run(50)],
        "xbox.yml": [run(1, "failure"), run(5)],
        "history.yml": [run(100)],
    })
    c = by_key(status.workflow_runs("t", http=gh, now=NOW))
    assert c["wf:ingest.yml"]["light"] == "ok" and "Ingest matches (night)" in c["wf:ingest.yml"]["detail"]
    assert c["wf:update-records.yml"]["light"] == "bad" and "26 h" in c["wf:update-records.yml"]["detail"]
    assert c["wf:xbox.yml"]["light"] == "bad"      # last run failed (scheduled workflow)
    assert c["wf:history.yml"]["light"] == "ok"    # no staleness limit
    assert c["wf:tests.yml"]["light"] == "off"     # never ran


def test_render_vars(monkeypatch):
    for name, _, _ in status.RENDER_VARS:
        monkeypatch.setenv(name, "x")
    check, rows = status.render_vars()
    assert check["light"] == "ok" and all(r["set"] for r in rows)
    monkeypatch.delenv("SESSION_SECRET")
    monkeypatch.delenv("CONTACT_EMAIL")
    check, _ = status.render_vars()
    assert check["light"] == "bad" and "SESSION_SECRET" in check["detail"]
    assert "CONTACT_EMAIL" not in check["detail"]
    assert all("x" not in str(r.get("set")) for r in rows)   # never values


def test_build_without_token_or_db(monkeypatch):
    monkeypatch.delenv("GH_DISPATCH_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    data = status.build(now=NOW)
    c = by_key(data["checks"])
    assert c["gh_token"]["light"] == "bad" and c["db"]["light"] == "bad"
    assert data["overall"] == "bad" and data["jobs"]


# ==============================
# With the database
# ==============================
def test_database_numbers(database):
    now = dt.datetime.now(dt.timezone.utc)
    c = by_key(status.database(now=now))
    assert c["db"]["light"] == "ok" and c["ingest"]["light"] == "warn"   # no runs yet
    rid = db.start_run("night")
    db.finish_run(rid, "ok", new_matches=4)
    db.save_snapshot("youtube_lock", {"video_id": "abc"})
    c = by_key(status.database(now=now))
    assert c["ingest"]["light"] == "ok" and "4 new matches" in c["ingest"]["detail"]
    assert c["yt_lock"]["light"] == "bad"
    later = by_key(status.database(now=now + dt.timedelta(hours=40)))
    assert later["ingest"]["light"] == "bad"
    db.save_snapshot("youtube_lock", {})
    assert "yt_lock" not in by_key(status.database(now=now))


def test_page_access(site, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GH_DISPATCH_TOKEN", raising=False)
    status.clear_cache()
    anon = bot.app.test_client()
    assert anon.get("/status").status_code == 401
    assert anon.get("/api/status").status_code == 401
    tree = site("222")                       # Dark Samurai112, not an admin
    assert tree.get("/status").status_code == 403
    assert tree.get("/api/status").status_code == 403
    admin = site("111")                      # Hidan MX
    page = admin.get("/status")
    assert page.status_code == 200 and b"Status" in page.data
    data = admin.get("/api/status").get_json()
    assert data["overall"] in ("ok", "warn", "bad") and by_key(data["checks"])["db"]["light"] == "ok"
