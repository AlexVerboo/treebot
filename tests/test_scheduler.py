import datetime as dt

import pytest
import requests

import scheduler

UTC = dt.timezone.utc


class FakeGitHub:
    def __init__(self, runs=None, fail=False):
        self.runs = runs or []
        self.fail = fail
        self.dispatched = 0

    def get(self, url, **kw):
        if self.fail:
            raise requests.exceptions.ConnectionError("down")
        return _Resp({"workflow_runs": self.runs})

    def post(self, url, **kw):
        self.dispatched += 1
        return _Resp({}, 204)


class _Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        return self._p

    def raise_for_status(self):
        pass


@pytest.fixture(autouse=True)
def _reset():
    scheduler.reset()
    yield
    scheduler.reset()


def at(h, m):
    return dt.datetime(2026, 11, 27, h, m, tzinfo=UTC)


def test_no_token_does_nothing():
    assert scheduler.maybe_run(at(7, 0), token="") == "no-token"


def test_not_due_before_target():
    gh = FakeGitHub()
    assert scheduler.maybe_run(at(6, 0), token="t", http=gh) == "not-due"
    assert gh.dispatched == 0


def test_dispatches_once_per_day():
    gh = FakeGitHub()
    assert scheduler.maybe_run(at(6, 20), token="t", http=gh, clock=lambda: 1000) == "dispatched"
    assert scheduler.maybe_run(at(6, 30), token="t", http=gh, clock=lambda: 2000) == "done"
    assert gh.dispatched == 1


def test_skips_if_already_ran():
    gh = FakeGitHub(runs=[{"id": 1, "conclusion": "success"}])
    assert scheduler.maybe_run(at(9, 0), token="t", http=gh) == "already-ran"
    assert gh.dispatched == 0


def test_cancelled_runs_do_not_count():
    gh = FakeGitHub(runs=[{"id": 1, "conclusion": "cancelled"}])
    assert scheduler.maybe_run(at(9, 0), token="t", http=gh) == "dispatched"


def test_api_error_alerts_and_waits(sent_alerts):
    gh = FakeGitHub(fail=True)
    assert scheduler.maybe_run(at(9, 0), token="t", http=gh, clock=lambda: 1000) == "error"
    assert sent_alerts and sent_alerts[0][1] == "scheduler-daily"
    # Does not hammer the API: waits CHECK_EVERY seconds before trying again
    assert scheduler.maybe_run(at(9, 1), token="t", http=gh, clock=lambda: 1060) == "wait"


def test_new_day_runs_again():
    gh = FakeGitHub()
    scheduler.maybe_run(at(6, 20), token="t", http=gh, clock=lambda: 1000)
    next_day = at(6, 20) + dt.timedelta(days=1)
    assert scheduler.maybe_run(next_day, token="t", http=gh, clock=lambda: 90000) == "dispatched"
    assert gh.dispatched == 2


# ---------- night job (Phase 3) ----------
class RecordingGitHub(FakeGitHub):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.urls, self.bodies = [], []

    def get(self, url, **kw):
        self.urls.append(url)
        return super().get(url, **kw)

    def post(self, url, **kw):
        self.urls.append(url)
        self.bodies.append(kw.get("json"))
        return super().post(url, **kw)


def test_night_job_dispatches_ingest_with_source_night():
    gh = RecordingGitHub()
    assert scheduler.JOBS["night"].at_utc == "08:47"         # 02:47 Mexico City
    assert scheduler.maybe_run(at(8, 40), token="t", http=gh, job="night") == "not-due"
    assert scheduler.maybe_run(at(8, 50), token="t", http=gh, job="night",
                               clock=lambda: 1000) == "dispatched"
    assert gh.urls[-1].endswith("/workflows/ingest.yml/dispatches")
    assert gh.bodies[-1] == {"ref": "master", "inputs": {"source": "night"}}


def test_jobs_are_independent():
    gh = FakeGitHub()
    later = {name: "not-due" for name in scheduler.JOBS if name.startswith("history")}
    res = scheduler.maybe_run_all(now=at(8, 50), token="t", http=gh, clock=lambda: 1000)
    assert res == {"daily": "dispatched", "night": "dispatched", "morning": "not-due", **later}
    res = scheduler.maybe_run_all(now=at(9, 0), token="t", http=gh, clock=lambda: 2000)
    assert res == {"daily": "done", "night": "done", "morning": "not-due", **later}
    res = scheduler.maybe_run_all(now=at(12, 1), token="t", http=gh, clock=lambda: 3000)
    assert res == {"daily": "done", "night": "done", "morning": "dispatched",
                   **later, "history-1023": "dispatched"}
    assert gh.dispatched == 4


def test_night_job_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("NIGHT_RUN_UTC", "off")
    scheduler.reset()
    assert list(scheduler.JOBS) == ["daily", "morning", "history-1023", "history-1323",
                                    "history-1623", "history-1923", "history-2123"]
    assert scheduler.maybe_run(at(8, 0), token="t", http=FakeGitHub(), job="night") == "no-job"


# ---------- morning job (Phase 3.5) ----------
def test_morning_job_dispatches_ingest_with_source_morning():
    gh = RecordingGitHub()
    assert scheduler.JOBS["morning"].at_utc == "12:00"       # 06:00 Mexico City
    assert scheduler.maybe_run(at(11, 59), token="t", http=gh, job="morning") == "not-due"
    assert scheduler.maybe_run(at(12, 0), token="t", http=gh, job="morning",
                               clock=lambda: 1000) == "dispatched"
    assert gh.urls[-1].endswith("/workflows/ingest.yml/dispatches")
    assert gh.bodies[-1] == {"ref": "master", "inputs": {"source": "morning"}}


def test_night_and_morning_runs_do_not_count_for_each_other():
    """Both jobs start ingest.yml: a late night run must not hide the morning one (and back)."""
    night_run = {"display_title": "Ingest matches (night)", "conclusion": "success"}
    morning_run = {"display_title": "Ingest matches (morning)", "conclusion": "success"}
    gh = FakeGitHub(runs=[night_run])
    assert scheduler.maybe_run(at(12, 5), token="t", http=gh, job="morning",
                               clock=lambda: 1000) == "dispatched"
    scheduler.reset()
    gh = FakeGitHub(runs=[morning_run])
    assert scheduler.maybe_run(at(12, 5), token="t", http=gh, job="night",
                               clock=lambda: 1000) == "dispatched"
    scheduler.reset()
    gh = FakeGitHub(runs=[morning_run])
    assert scheduler.maybe_run(at(12, 5), token="t", http=gh, job="morning",
                               clock=lambda: 1000) == "already-ran"
    assert gh.dispatched == 0


def test_morning_job_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("MORNING_RUN_UTC", "off")
    scheduler.reset()
    assert "morning" not in scheduler.JOBS


# ---------- full history blocks ----------
def test_history_blocks_dispatch_with_their_time():
    gh = RecordingGitHub()
    assert [j.at_utc for n, j in scheduler.JOBS.items() if n.startswith("history")] == \
        ["10:23", "13:23", "16:23", "19:23", "21:23"]
    assert scheduler.maybe_run(at(10, 22), token="t", http=gh, job="history-1023") == "not-due"
    assert scheduler.maybe_run(at(16, 30), token="t", http=gh, job="history-1623",
                               clock=lambda: 1000) == "dispatched"
    assert gh.urls[-1].endswith("/workflows/history.yml/dispatches")
    assert gh.bodies[-1] == {"ref": "master",
                             "inputs": {"block": "16:23", "source": "scheduler"}}
    assert scheduler.JOBS["history-1623"].label == "Full history (16:23)"


def test_history_blocks_count_only_their_own_runs():
    gh = FakeGitHub(runs=[{"display_title": "Full history (16:23)", "conclusion": "success"}])
    assert scheduler.maybe_run(at(21, 30), token="t", http=gh, job="history-2123",
                               clock=lambda: 1000) == "dispatched"
    scheduler.reset()
    gh = FakeGitHub(runs=[{"display_title": "Full history (21:23)", "conclusion": "skipped"}])
    assert scheduler.maybe_run(at(21, 40), token="t", http=gh, job="history-2123",
                               clock=lambda: 9000) == "already-ran"
    scheduler.reset()
    gh = FakeGitHub(runs=[{"display_title": "Full history (a)", "conclusion": "success"}])
    assert scheduler.maybe_run(at(10, 30), token="t", http=gh, job="history-1023",
                               clock=lambda: 1000) == "dispatched"   # old letters don't count


def test_parse_history_times():
    assert scheduler.parse_times("16:23") == ["16:23"]
    assert scheduler.parse_times(" 21:23, 9:05 ,13:23,,13:23") == ["09:05", "13:23", "21:23"]
    assert scheduler.parse_times("10:23,25:00,abc,7:60,8:15") == ["08:15", "10:23"]
    assert scheduler.parse_times("off") == scheduler.parse_times("") == []
    assert len(scheduler.parse_times(",".join(f"{h}:05" for h in range(10, 22)))) == 12


def test_history_blocks_can_be_changed_or_turned_off(monkeypatch):
    monkeypatch.setenv("HISTORY_RUN_UTC", "15:00")
    scheduler.reset()
    assert [j for j in scheduler.JOBS if j.startswith("history")] == ["history-1500"]
    monkeypatch.setenv("HISTORY_RUN_UTC", "11:00,14:30,17:45")
    scheduler.reset()
    assert [j for j in scheduler.JOBS if j.startswith("history")] == \
        ["history-1100", "history-1430", "history-1745"]
    monkeypatch.setenv("HISTORY_RUN_UTC", "off")
    scheduler.reset()
    assert not [j for j in scheduler.JOBS if j.startswith("history")]


def _minutes(hhmm):
    hh, mm = (int(x) for x in hhmm.split(":"))
    return hh * 60 + mm


def test_default_history_blocks_avoid_other_jobs_and_quiet_hours():
    """45-minute blocks + 15 min margin (setup, nights recompute) never meet daily, night or
    morning (each counted as 45 min), never overlap each other, and stay between 04:00 and
    18:00 Mexico City (10:00-24:00 UTC)."""
    block = 45 + 15
    others = {name: scheduler.JOBS[name].at_utc for name in ("daily", "night", "morning")}
    assert others == {"daily": "06:17", "night": "08:47", "morning": "12:00"}
    blocks = sorted(_minutes(t) for t in scheduler.parse_times(scheduler.HISTORY_DEFAULT_UTC))
    assert len(blocks) == 5
    for start in blocks:
        for other in others.values():
            o = _minutes(other)
            assert start + block <= o or o + 45 <= start, (start, other)
        assert 10 * 60 <= start and start + block <= 24 * 60      # outside 18:00-04:00 CDMX
    assert all(b - a >= block for a, b in zip(blocks, blocks[1:]))


def test_history_cron_backup_matches_default_times():
    import os
    import re
    path = os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", "history.yml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    crons = re.findall(r'- cron: "(\d+) (\d+) \* \* \*"', text)
    as_times = sorted(f"{int(h):02d}:{int(m):02d}" for m, h in crons)
    assert as_times == scheduler.parse_times(scheduler.HISTORY_DEFAULT_UTC)
    for m, h in crons:                                         # each cron names its block
        assert f"'{m} {h} * * *' && '{int(h):02d}:{int(m):02d}'" in text
    timeout = int(re.search(r"timeout-minutes: (\d+)", text).group(1))
    assert timeout >= 45 + 15
    assert re.search(r"concurrency:\n  group: history\n  cancel-in-progress: false", text)
