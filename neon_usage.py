"""
Neon usage check: warns in #bot-alerts before the Free plan's monthly limits stop the database.

In December 2026 the project used its 5 GB of network transfer (egress) in 8 days and Neon
suspended the database until the next month: every workflow and the site's database pages
failed. This script reads the project's usage for the current billing month from the Neon API
(project details: data_transfer_bytes and compute_time_seconds, available on every plan) and
sends a Discord alert when a limit crosses WARN_AT (50 %, 75 % and 90 %).

It does not touch the database, so it also works while Neon has the project suspended.
Runs as the first step of "Ingest matches" (several times a day) and never fails the run.

Environment: NEON_API_KEY (Neon Console > Account settings > API keys; GitHub secret),
NEON_PROJECT_ID (default lively-art-27046255, the "treebot" project),
NEON_TRANSFER_LIMIT_GB (default 5), NEON_COMPUTE_LIMIT_CUH (default 100).
"""

import os
import sys

import requests

API = "https://console.neon.tech/api/v2"
DEFAULT_PROJECT = "lively-art-27046255"
WARN_AT = (90, 75, 50)


def log(msg):
    print(msg, flush=True)


def limits():
    gb = float(os.getenv("NEON_TRANSFER_LIMIT_GB") or 5)
    cuh = float(os.getenv("NEON_COMPUTE_LIMIT_CUH") or 100)
    return gb * 1e9, cuh * 3600


def fetch(key, project, http=requests):
    r = http.get(f"{API}/projects/{project}", timeout=15,
                 headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    r.raise_for_status()
    return r.json()["project"]


def report(project):
    """[(name, used, limit, percent, text)] for network transfer and compute."""
    transfer_limit, compute_limit = limits()
    transfer = int(project.get("data_transfer_bytes") or 0)
    compute = int(project.get("compute_time_seconds") or 0)
    rows = []
    for name, used, limit, text in (
            ("transfer", transfer, transfer_limit,
             f"network transfer {transfer / 1e9:.2f} of {transfer_limit / 1e9:g} GB"),
            ("compute", compute, compute_limit,
             f"compute {compute / 3600:.1f} of {compute_limit / 3600:g} CU-h")):
        pct = 100.0 * used / limit if limit else 0.0
        rows.append((name, used, limit, pct, text))
    return rows


def level(pct):
    """The highest WARN_AT step reached, or None."""
    return next((w for w in WARN_AT if pct >= w), None)


def main(http=requests, send=None):
    key = os.getenv("NEON_API_KEY", "").strip()
    if not key:
        log("Neon usage: NEON_API_KEY not set, skipped")
        return 0
    project_id = os.getenv("NEON_PROJECT_ID", "").strip() or DEFAULT_PROJECT
    try:
        project = fetch(key, project_id, http)
    except Exception as e:
        log(f"Neon usage: could not read the project ({type(e).__name__})")
        return 0
    if send is None:
        import alerts
        send = alerts.send
    month = (project.get("consumption_period_start") or "")[:7]
    for name, _used, _limit, pct, text in report(project):
        log(f"Neon usage: {text} ({pct:.0f} %)")
        step = level(pct)
        if step:
            what = "The database stops until next month at 100 %" if pct < 100 else \
                "Limit reached: Neon suspended the database until next month (or upgrade the plan)"
            send(f"Neon {text} ({pct:.0f} %). {what}.", key=f"neon-{name}-{step}-{month}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
