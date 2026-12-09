"""
Database backup to Cloudflare R2, and restore (plan B when Neon suspends the database).

Why: in December 2026 Neon suspended the project for the rest of the month (Free plan network
transfer used up) and there was no copy to start again elsewhere. Now a workflow
("Database backup") runs once a month (the 1st) and stores a compressed pg_dump in a PRIVATE
R2 bucket. Run it by hand too before anything risky (migrations, backfills):
    latest.dump            the newest copy (what restore uses by default)
    slot-<0..3>.dump       the last four months (month % 4), overwritten in turn
    latest.json            when and how big
Each backup reads the whole database once (~0.3 GB of the 5 GB monthly transfer in Dec 2026),
which is why it is monthly and not weekly.

Plan B (Neon suspended again):
  1. Neon: new project (or a branch with its own compute on a paid plan) -> copy its connection
     string into the GitHub secret NEON_RESTORE_URL.
  2. GitHub -> Actions -> "Database backup" -> Run workflow, action=restore.
  3. Point DATABASE_URL (Render) and NEON_PROD_POOLER (GitHub) at the new database.
  4. Run "Ingest matches" by hand with hours = days since the backup x 24.

    python backup.py dump                 # needs DATABASE_URL and R2_* (bucket: R2_BUCKET)
    python backup.py restore [key]        # needs RESTORE_DATABASE_URL; key default latest.dump

Writing into Neon does not count as network transfer; reading (the dump) does.
"""

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile

import r2

SLOTS = 4
LATEST = "latest.dump"


def log(msg):
    print(msg, flush=True)


def direct_url(url):
    """pg_dump/pg_restore need a direct connection: Neon's pooled host has '-pooler'."""
    return re.sub(r"-pooler(\.)", r"\1", url, count=1)


def slot_key(today=None):
    today = today or dt.date.today()
    return f"slot-{today.month % SLOTS}.dump"


def upload(key, data, content_type="application/octet-stream"):
    r = r2._request("PUT", key, data, content_type, timeout=600)
    if r.status_code >= 300:
        raise RuntimeError(f"R2 PUT {key} answered {r.status_code}: {r.text[:200]}")


def dump(run=subprocess.run, put=upload, today=None):
    url = os.environ["DATABASE_URL"]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "treebot.dump")
        run(["pg_dump", "--format=custom", "--compress=9", "--no-owner", "--no-privileges",
             "--file", path, direct_url(url)], check=True)
        with open(path, "rb") as f:
            data = f.read()
    size_mb = len(data) / 1e6
    when = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    slot = slot_key(today)
    put(slot, data)
    put(LATEST, data)
    put("latest.json", json.dumps({"at": when, "bytes": len(data), "slot": slot}).encode(),
        "application/json")
    log(f"Backup stored: {LATEST} and {slot}, {size_mb:.1f} MB ({when})")
    return len(data)


def restore(key=LATEST, run=subprocess.run, get=None):
    target = os.environ["RESTORE_DATABASE_URL"]
    get = get or r2.get
    found = get(key)
    if not found:
        raise SystemExit(f"No backup named {key} in the bucket")
    data = found[0]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "treebot.dump")
        with open(path, "wb") as f:
            f.write(data)
        run(["pg_restore", "--no-owner", "--no-privileges", "--clean", "--if-exists",
             "--exit-on-error", "--dbname", direct_url(target), path], check=True)
    log(f"Restored {key} ({len(data) / 1e6:.1f} MB) into the target database")


def main(argv):
    if not r2.configured():
        raise SystemExit("R2 is not configured (R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, "
                         "R2_SECRET_ACCESS_KEY, R2_BUCKET)")
    if not argv or argv[0] not in ("dump", "restore"):
        raise SystemExit("usage: backup.py dump | restore [key]")
    if argv[0] == "dump":
        dump()
    else:
        restore(argv[1] if len(argv) > 1 else LATEST)


if __name__ == "__main__":
    main(sys.argv[1:])
