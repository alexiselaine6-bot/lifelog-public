"""
Last.fm -> events

Pulls your entire scrobble history via user.getRecentTracks, 200 at a time,
oldest-first so an interrupted run resumes cleanly instead of restarting.

Needs, in .env or the environment:
    LASTFM_API_KEY=...
    LASTFM_USER=...

    python -m importers.lastfm            # incremental (since last run)
    python -m importers.lastfm --full     # everything, from the beginning
"""

import argparse
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db  # noqa: E402

API = "https://ws.audioscrobbler.com/2.0/"
SOURCE = "lastfm"
PAGE_SIZE = 200


def load_env():
    """Read a .env sitting next to the package, without adding a dependency."""
    envfile = Path(__file__).resolve().parent.parent / ".env"
    if envfile.exists():
        for line in envfile.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def call(params, retries=4):
    url = API + "?" + urllib.parse.urlencode(params)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                import json
                return json.loads(r.read().decode())
        except Exception as e:
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt
            print(f"    retry in {wait}s ({e})", file=sys.stderr)
            time.sleep(wait)


def scrobbles(user, api_key, since_uts=None):
    base = {
        "method": "user.getrecenttracks",
        "user": user,
        "api_key": api_key,
        "format": "json",
        "limit": PAGE_SIZE,
    }
    if since_uts:
        base["from"] = int(since_uts)

    first = call({**base, "page": 1})
    attr = first["recenttracks"]["@attr"]
    total_pages = int(attr["totalPages"]) or 1
    total = int(attr["total"])
    print(f"  {total:,} scrobbles across {total_pages} pages")

    # Walk backwards through pages so we emit oldest-first.
    for page in range(total_pages, 0, -1):
        data = first if page == 1 and total_pages == 1 else call({**base, "page": page})
        tracks = data["recenttracks"].get("track", [])
        if isinstance(tracks, dict):
            tracks = [tracks]
        for t in reversed(tracks):
            # A currently-playing track has no date. Skip it; it'll land next run.
            if "date" not in t:
                continue
            uts = int(t["date"]["uts"])
            yield (
                db.from_unix(uts),
                SOURCE,
                "scrobble",
                f"{uts}:{t.get('mbid') or ''}:{t['name']}",
                {
                    "artist": t["artist"].get("#text"),
                    "artist_mbid": t["artist"].get("mbid") or None,
                    "album": (t.get("album") or {}).get("#text") or None,
                    "track": t["name"],
                    "mbid": t.get("mbid") or None,
                    "url": t.get("url"),
                    "loved": t.get("loved") == "1",
                },
            )
        if page % 10 == 0 or page == 1:
            print(f"    page {page}/{total_pages}")
        time.sleep(0.25)  # be polite


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="ignore saved position")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    key = os.environ.get("LASTFM_API_KEY")
    user = os.environ.get("LASTFM_USER")
    if not key or not user:
        sys.exit("set LASTFM_API_KEY and LASTFM_USER (in .env or the environment)")

    with db.store(args.db) as conn:
        since = None
        if not args.full:
            prev = db.last_ts(conn, SOURCE)
            if prev:
                dt = datetime.strptime(prev, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                since = int(dt.timestamp()) + 1
                print(f"  resuming from {prev}")

        seen, inserted = db.insert_many(conn, scrobbles(user, key, since))
        newest = conn.execute(
            "SELECT MAX(ts_utc) m FROM events WHERE source = ?", (SOURCE,)
        ).fetchone()["m"]
        db.mark_run(conn, SOURCE, last_ts=newest)
        print(f"  {SOURCE}: {seen:,} seen, {inserted:,} new")


if __name__ == "__main__":
    main()
