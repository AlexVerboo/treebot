"""Halo 5 API probe: pure helpers, rate limit / backoff and the report (no network)."""

import json
from datetime import datetime, timezone

import pytest

import halo5_probe as h5


# ---------- helpers ----------
def test_iso_hours():
    assert h5.iso_hours("P3DT4H30M") == pytest.approx(76.5)
    assert h5.iso_hours("PT36M") == pytest.approx(0.6)
    assert h5.iso_hours("PT1H0M3.6S") == pytest.approx(1.001)
    assert h5.iso_hours("") == 0 and h5.iso_hours(None) == 0 and h5.iso_hours("junk") == 0


def test_batches_and_gamertags():
    assert h5.batches(list(range(70))) == [list(range(32)), list(range(32, 64)), list(range(64, 70))]
    assert h5.h5_gamertag("Lt PooperNooper#1234") == "Lt PooperNooper"
    assert h5.h5_gamertag(" Hidan MX ") == "Hidan MX"


def test_summarize_record():
    entry = {"Id": "hidan mx", "ResultCode": 0, "Result": {
        "PlayerId": {"Gamertag": "Hidan MX"}, "SpartanRank": 152, "Xp": 10,
        "ArenaStats": {"TotalGamesCompleted": 200, "TotalGamesWon": 120, "TotalKills": 3000,
                       "TotalDeaths": 2000, "TotalAssists": 900, "TotalTimePlayed": "P2DT6H",
                       "WeaponWithMostKills": {"WeaponId": {"StockId": 42}, "TotalKills": 900},
                       "MedalAwards": [{"MedalId": 1, "Count": 5}, {"MedalId": 2, "Count": 50}]}}}
    r = h5.summarize_record(entry, {"42": "Assault Rifle"}, {"2": "Double Kill"})
    assert r["found"] and r["gamertag"] == "Hidan MX" and r["spartan_rank"] == 152
    s = r["stats"]
    assert (s["games"], s["win_pct"], s["kd"], s["hours"]) == (200, 60.0, 1.5, 54.0)
    assert s["top_weapon"] == {"id": "42", "name": "Assault Rifle", "kills": 900}
    assert s["top_medals"][0] == {"id": "2", "name": "Double Kill", "count": 50}
    assert h5.summarize_record({"Id": "nobody", "ResultCode": 1, "Result": None}) == \
        {"query": "nobody", "found": False, "code": 1}


def test_history_summary():
    d = lambda y, m: datetime(y, m, 1, tzinfo=timezone.utc)
    s = h5.history_summary([d(2016, 1), d(2017, 5), d(2017, 6), None],
                           ["m1", "m1", "m2", "m1"], ["a", "b", "b", "b"], {"m1": "Truth"})
    assert s["matches"] == 3 and s["per_year"] == {2016: 1, 2017: 2}
    assert s["oldest"].startswith("2016-01-01") and s["newest"].startswith("2017-06-01")
    assert s["top_maps"][0] == {"id": "m1", "name": "Truth", "matches": 3}
    assert s["top_modes"][0]["id"] == "b"


# ---------- client ----------
class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, answers):
        self.headers, self.answers, self.calls = {}, list(answers), []

    def get(self, url, params=None, timeout=None, allow_redirects=True):
        self.calls.append((url, params))
        return self.answers.pop(0)


class Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_rate_limit_keeps_ten_per_ten_seconds():
    clock = Clock()
    api = h5.Halo5("k", session=FakeSession([Resp(body=[])] * 25), sleep=clock.sleep, clock=clock)
    for _ in range(25):
        api.json("/x")
    assert api.calls == 25
    assert clock.t >= 20  # calls 11-20 wait for the first window, 21-25 for the second


def test_backoff_on_429_and_5xx_then_success():
    clock = Clock()
    s = FakeSession([Resp(429, headers={"Retry-After": "7"}), Resp(503), Resp(body={"ok": 1})])
    api = h5.Halo5("secret-key", session=s, sleep=clock.sleep, clock=clock)
    assert api.json("/x") == {"ok": 1}
    assert (api.calls, api.throttled, api.retries) == (3, 1, 2)
    assert 7 in clock.slept and s.headers["Ocp-Apim-Subscription-Key"] == "secret-key"


def test_gives_up_after_max_tries():
    clock = Clock()
    api = h5.Halo5("k", session=FakeSession([Resp(429)] * 3), max_tries=3,
                   sleep=clock.sleep, clock=clock)
    with pytest.raises(RuntimeError, match="HTTP 429 after 3 tries"):
        api.json("/x")


def test_error_shows_api_message_without_the_key():
    clock = Clock()
    bad = Resp(401, body={"statusCode": 401, "message": "Access denied: key secret-key is not valid for this API"})
    api = h5.Halo5("secret-key", session=FakeSession([bad]), sleep=clock.sleep, clock=clock)
    with pytest.raises(RuntimeError) as e:
        api.json("/metadata/h5/metadata/maps")
    assert "HTTP 401" in str(e.value) and "not valid for this API" in str(e.value)
    assert "secret-key" not in str(e.value)


def test_missing_key_stops():
    with pytest.raises(SystemExit):
        h5.Halo5("")


# ---------- whole probe with a fake API ----------
class FakeApi:
    calls = throttled = retries = 0

    def json(self, path, params=None):
        self.calls += 1
        if path.endswith("/weapons"):
            return [{"id": 42, "name": "Assault Rifle"}]
        if "/metadata/" in path:
            return []
        if "servicerecords" in path:
            key = "ArenaStats" if path.endswith("arena") else "WarzoneStat"
            out = []
            for gt in params["players"].split(","):
                if gt == "Ghost":
                    out.append({"Id": gt, "ResultCode": 1})
                else:
                    out.append({"Id": gt.lower(), "ResultCode": 0, "Result": {
                        "PlayerId": {"Gamertag": gt}, "SpartanRank": 100,
                        key: {"TotalGamesCompleted": 10, "TotalGamesWon": 6, "TotalKills": 50,
                              "TotalDeaths": 25, "TotalTimePlayed": "PT5H"}}})
            return {"Results": out}
        if "/matches" in path:
            start = params["start"]
            n = 25 if start == 0 else 3
            return {"Results": [{"MapId": "m", "GameBaseVariantId": "g",
                                 "MatchCompletedDate": {"ISO8601Date": f"201{6 + bool(start)}-01-0{i % 9 + 1}T00:00:00Z"}}
                                for i in range(n)]}
        raise AssertionError(path)

    def get(self, path, params=None, redirects=True):
        self.calls += 1
        return Resp(302, headers={"Location": "https://img.example/x.png"})


def test_run_report(monkeypatch):
    img = Resp(200, headers={"Content-Type": "image/png"})
    img.content = b"x" * 2048
    monkeypatch.setattr(h5.requests, "get", lambda url, timeout=None: img)
    args = h5.parse_args(["--gamertags", "Verlock,Ghost,hidan mx#12", "--profiles", "2"])
    rep = h5.run(args, api=FakeApi())
    assert rep["queried"] == ["Hidan MX", "Verlock", "Ghost"]
    assert rep["found"] == ["Hidan MX", "Verlock"] and rep["missing"] == ["Ghost"]
    assert rep["history"]["matches"] == 28 and rep["history"]["end_reached"]
    assert rep["history"]["per_year"] == {2016: 25, 2017: 3}
    assert rep["profiles"]["Hidan MX"]["spartan"]["content_type"] == "image/png"
    md = h5.md_report(rep)
    assert "| Ghost | — not found —" in md and "28 matches in 2 pages" in md
    json.dumps(rep, default=str)
