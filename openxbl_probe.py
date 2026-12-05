"""Read-only probe: does OpenXBL (xbl.io) list Halo Infinite clips?

Xbox answers our own app's token with 403 / 10207 "GameMedia" for Halo
Infinite clips (see xbox_clips.py). OpenXBL signs people in with its own app,
so its answer may differ. This asks OpenXBL for the clips of the account that
owns the API key and prints a summary per game. It never prints the key,
download URLs or thumbnails, and changes nothing.

    OPENXBL_API_KEY=... python openxbl_probe.py

Database workflow task: openxbl-probe (secret OPENXBL_API_KEY).
"""

import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter

BASE = "https://xbl.io/api/v2"
PATHS = ["/dvr/gameclips", "/dvr/screenshots"]
HALO_INFINITE = "2043073184"


def clip_list(payload):
    """The list of clips in an OpenXBL answer, whatever key it comes under."""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in ("values", "gameClips", "screenshots", "items", "content", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            inner = clip_list(value)
            if inner:
                return inner
    return []


def summarize(items):
    """Lines describing the clips: count per game, newest date, Infinite yes/no."""
    games = Counter()
    newest = {}
    infinite = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("titleName") or item.get("contentTitle") or "?")
        when = str(item.get("dateRecorded") or item.get("captureDate")
                   or item.get("uploadDate") or "")[:10]
        games[title] += 1
        newest[title] = max(newest.get(title, ""), when)
        if str(item.get("titleId", "")) == HALO_INFINITE or "infinite" in title.lower():
            infinite += 1
    lines = [f"{n:4d}  {title}  (newest {newest[title] or '?'})"
             for title, n in games.most_common()]
    lines.append(f"Halo Infinite items: {infinite}")
    return lines


def get(path, key):
    req = urllib.request.Request(BASE + path, headers={
        "X-Authorization": key, "Accept": "application/json",
        "Accept-Language": "en-US", "User-Agent": "treebot-probe"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def main():
    key = os.environ.get("OPENXBL_API_KEY", "").strip()
    if not key:
        print("::error::Missing secret OPENXBL_API_KEY")
        return 1
    for path in PATHS:
        status, body = get(path, key)
        print(f"\n== GET {path} -> HTTP {status}")
        try:
            payload = json.loads(body or b"null")
        except ValueError:
            print(f"(not JSON, {len(body)} bytes)")
            continue
        if status != 200:
            text = json.dumps(payload)[:300]
            print(text.replace(key, "***"))
            continue
        items = clip_list(payload)
        top = list(payload.keys())[:10] if isinstance(payload, dict) else "list"
        print(f"top-level keys: {top}; items: {len(items)}")
        if items and isinstance(items[0], dict):
            print(f"item fields: {sorted(items[0].keys())[:25]}")
        for line in summarize(items):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
