"""
Daily triggers for GitHub workflows, started by the bot itself.

Why: GitHub's cron starts jobs 8-12 hours late (the 01:47 "Ingest matches" of Nov 27 started
at 11:39 Mexico City). The bot stays awake thanks to the uptime monitor (ping every 5 minutes),
so on any request it checks, for each job:
  - is it already past its time today (UTC)?
  - has the workflow not run since then?
If both are true, it starts the workflow through the GitHub API (workflow_dispatch), with the
same GH_DISPATCH_TOKEN that "ggs" uses. The GitHub cron stays as a backup.

Jobs:
  daily  "Update Halo records"  DAILY_RUN_UTC  (default 06:17 UTC = 00:17 Mexico City).
         The workflow skips itself if it already ran today.
  night  "Ingest matches" with source=night, which then posts the Night awards
         NIGHT_RUN_UTC (default 08:47 UTC = 02:47 Mexico City; the group plays until ~2 am).
         Set NIGHT_RUN_UTC=off to turn it off. awards.py never posts the same night twice.
  morning "Ingest matches" with source=morning: a last ingestion, then the 6 am recap if
         nobody said ggs (morning_ggs.py, repository variable MORNING_GGS=1)
         MORNING_RUN_UTC (default 12:00 UTC = 06:00 Mexico City). "off" turns it off.
         morning_ggs.py never posts the same night twice.

  history-HHMM  "Full history" blocks (history.py), one job per time in HISTORY_RUN_UTC
         (any number of comma-separated HH:MM; default HISTORY_DEFAULT_UTC below = 04:23,
         07:23, 10:23, 13:23 and 15:23 Mexico City; "off" turns them off). Each block is
         dispatched with block=HH:MM, so its run is "Full history (HH:MM)" and only counts
         its own runs. The workflow itself only works while the repository variable
         HISTORY_BACKFILL is 1; otherwise the run is skipped in seconds.
         Times are chosen so a 45-minute block (+15 min margin) never meets daily (06:17),
         night (08:47) or morning (12:00) and stays out of quiet hours (00:00-10:00 UTC);
         tests/test_scheduler.py checks it.

night and morning start the same workflow, so each one only counts its own runs: the workflow's
run name says which ("Ingest matches (morning)"; run-name in ingest.yml).
"""

import datetime as dt
import os
import threading
import time

import requests

import alerts

GH_REPO = os.getenv("GH_REPO", "AlexVerboo/treebot")
CHECK_EVERY = 300  # seconds between checks against the GitHub API (per job)


def _off(value):
    return value.lower() in ("off", "0", "no", "false")


class Job:
    def __init__(self, name, workflow, at_utc, inputs=None, label=None, counts=None):
        self.name, self.workflow, self.at_utc = name, workflow, at_utc
        self.inputs = inputs or {}
        self.label = label or workflow
        # counts(run) -> does this earlier run already cover the job? (default: any run)
        self.counts = counts or (lambda run: True)
        self.done_date = None
        self.last_check = 0.0
        self.lock = threading.Lock()

    def target_for(self, now):
        hh, mm = (int(x) for x in self.at_utc.split(":"))
        return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


HISTORY_DEFAULT_UTC = "10:23,13:23,16:23,19:23,21:23"


def parse_times(value):
    """'10:23, 13:23,9:05' -> ['09:05', '10:23', '13:23'] (sorted, no repeats). Entries that are
    not a valid HH:MM are skipped with a log line; 'off' (or empty) -> []."""
    value = (value or "").strip()
    if not value or _off(value):
        return []
    out = set()
    for raw in value.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            hh, mm = (int(x) for x in raw.split(":"))
            if not (0 <= hh < 24 and 0 <= mm < 60):
                raise ValueError
        except ValueError:
            print(f"scheduler: ignoring '{raw}' in HISTORY_RUN_UTC (expected HH:MM)", flush=True)
            continue
        out.add(f"{hh:02d}:{mm:02d}")
    return sorted(out)


def _jobs():
    jobs = [Job("daily", os.getenv("DAILY_WORKFLOW", "update-records.yml"),
                os.getenv("DAILY_RUN_UTC", "06:17"), label="Update Halo records")]
    ingest = os.getenv("NIGHT_WORKFLOW", "ingest.yml")
    night = (os.getenv("NIGHT_RUN_UTC") or "08:47").strip()
    if not _off(night):
        jobs.append(Job("night", ingest, night, inputs={"source": "night"},
                        label="Ingest matches (night)",
                        counts=lambda run: not is_morning_run(run)))
    morning = (os.getenv("MORNING_RUN_UTC") or "12:00").strip()
    if not _off(morning):
        jobs.append(Job("morning", ingest, morning, inputs={"source": "morning"},
                        label="Ingest matches (morning)", counts=is_morning_run))
    workflow = os.getenv("HISTORY_WORKFLOW", "history.yml")
    for at in parse_times(os.getenv("HISTORY_RUN_UTC") or HISTORY_DEFAULT_UTC):
        jobs.append(Job(f"history-{at.replace(':', '')}", workflow, at,
                        inputs={"block": at, "source": "scheduler"},
                        label=f"Full history ({at})",
                        counts=lambda run, tag=f"({at})": tag in _title(run)))
    return {j.name: j for j in jobs}


def _title(run):
    return run.get("display_title") or run.get("name") or ""


def is_morning_run(run):
    return "(morning)" in (run.get("display_title") or run.get("name") or "")


JOBS = _jobs()

# Kept for older callers/tests
WORKFLOW = JOBS["daily"].workflow
DAILY_RUN_UTC = JOBS["daily"].at_utc


def _log(msg):
    print(msg, flush=True)


def target_for(now, job="daily"):
    """Today's scheduled time (UTC) for `now`."""
    return JOBS[job].target_for(now)


def _headers(token):
    return {"Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def runs_since(token, since, http=requests, workflow=None):
    """Runs of the workflow created since `since` (any trigger), not counting cancelled ones."""
    workflow = workflow or JOBS["daily"].workflow
    url = f"https://api.github.com/repos/{GH_REPO}/actions/workflows/{workflow}/runs"
    r = http.get(url, headers=_headers(token), timeout=10,
                 params={"created": ">=" + since.strftime("%Y-%m-%dT%H:%M:%SZ"), "per_page": 10})
    r.raise_for_status()
    return [run for run in r.json().get("workflow_runs", [])
            if run.get("conclusion") != "cancelled"]


def dispatch(token, http=requests, workflow=None, inputs=None):
    workflow = workflow or JOBS["daily"].workflow
    url = f"https://api.github.com/repos/{GH_REPO}/actions/workflows/{workflow}/dispatches"
    body = {"ref": "master"}
    if inputs:
        body["inputs"] = inputs
    r = http.post(url, headers=_headers(token), json=body, timeout=10)
    r.raise_for_status()


def maybe_run(now=None, token=None, http=requests, clock=time.time, job="daily"):
    """Starts one job's workflow if it is due and has not run. Returns what it did
    (useful for tests and logs). Never raises."""
    j = JOBS.get(job)
    if j is None:
        return "no-job"
    token = (token if token is not None else os.getenv("GH_DISPATCH_TOKEN") or "").strip()
    if not token:
        return "no-token"
    now = now or dt.datetime.now(dt.timezone.utc)
    if not j.lock.acquire(blocking=False):
        return "busy"
    try:
        if j.done_date == now.date():
            return "done"
        target = j.target_for(now)
        if now < target:
            return "not-due"
        if clock() - j.last_check < CHECK_EVERY:
            return "wait"
        j.last_check = clock()
        try:
            if any(j.counts(r) for r in runs_since(token, target, http=http,
                                                    workflow=j.workflow)):
                j.done_date = now.date()
                return "already-ran"
            dispatch(token, http=http, workflow=j.workflow, inputs=j.inputs)
        except requests.exceptions.RequestException as e:
            _log(f"scheduler: GitHub API error ({j.name}): {e!r}")
            alerts.send(f"Could not start '{j.label}' from the bot ({type(e).__name__}). "
                        "GitHub's cron will still try later.", key=f"scheduler-{j.name}")
            return "error"
        j.done_date = now.date()
        _log(f"scheduler: started '{j.label}'")
        return "dispatched"
    finally:
        j.lock.release()


def maybe_run_all(**kwargs):
    """Checks every job. {job name: result}."""
    return {name: maybe_run(job=name, **kwargs) for name in JOBS}


def reset():
    """Only for tests."""
    global JOBS
    JOBS = _jobs()
