"""
Last step of every GitHub job that writes to the database: tells the site to renew its saved
copies (still.py) now, while the database is still awake. That way page visits do not have to
read the database to show new data.

    python publish.py            # the site renews the copies if the data changed
    python publish.py --force    # also when only the Google Sheet changed

The request is signed with DISCORD_ALERT_WEBHOOK, a secret that GitHub and Render already share,
so nobody else can trigger it. Never stops the job: if it fails, the daily copy still runs.
"""

import hashlib
import hmac
import os
import sys
import time

WINDOW = 300          # seconds a signature is good for


def _secret():
    return (os.getenv("DISCORD_ALERT_WEBHOOK") or "").strip().encode()


def sign(stamp, force=False):
    return hmac.new(_secret(), f"publish:{stamp}:{int(force)}".encode(), hashlib.sha256).hexdigest()


def verify(stamp, force, signature, now=None):
    if not _secret() or not str(stamp).isascii() or not str(stamp).isdigit():
        return False
    if abs((now or time.time()) - int(stamp)) > WINDOW:
        return False
    return hmac.compare_digest(sign(stamp, force).encode(), str(signature).encode())


def main(argv=None, http=None):
    import requests
    force = "--force" in (sys.argv[1:] if argv is None else argv)
    if not _secret():
        print("publish: DISCORD_ALERT_WEBHOOK not set, skipped")
        return 0
    base = (os.getenv("PUBLIC_URL") or "https://treesinspace.net").strip().rstrip("/")
    stamp = str(int(time.time()))
    try:
        r = (http or requests).post(f"{base}/publish", timeout=90, headers={
            "User-Agent": "treebot-publish", "X-Publish-Time": stamp,
            "X-Publish-Force": str(int(force)), "X-Publish-Signature": sign(stamp, force)})
        print(f"publish: the site answered {r.status_code}")
    except requests.RequestException as e:
        print(f"publish: could not reach the site ({type(e).__name__})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
