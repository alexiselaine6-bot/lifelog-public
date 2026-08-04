"""
Browser history -> events

Handles Chromium-family (Chrome, Edge, Brave) and Firefox. Auto-discovers
profiles on Windows (including from inside WSL via /mnt/c) and on Linux.

The live history file is locked while the browser runs, so every profile is
copied to a temp file first. Close the browser if you want the last few
minutes; otherwise just run it and don't care.

    python -m importers.browser              # auto-discover everything
    python -m importers.browser --list       # show what it found, import nothing
    python -m importers.browser --path /mnt/c/.../History
"""

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db  # noqa: E402

# Chromium counts microseconds since 1601-01-01. Firefox uses microseconds
# since the Unix epoch. Neither of them is going to explain that to you.
CHROME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


def safe_isdir(p):
    """Windows has system accounts WSL can't read. Treat those as absent."""
    try:
        return p.is_dir()
    except OSError:
        return False


def safe_iterdir(p):
    try:
        return list(p.iterdir())
    except OSError:
        return []

CHROMIUM_DIRS = [
    "Google/Chrome/User Data",
    "Microsoft/Edge/User Data",
    "BraveSoftware/Brave-Browser/User Data",
    "Chromium/User Data",
]

TRANSITIONS = {
    0: "link", 1: "typed", 2: "auto_bookmark", 3: "auto_subframe",
    4: "manual_subframe", 5: "generated", 6: "start_page", 7: "form_submit",
    8: "reload", 9: "keyword", 10: "keyword_generated",
}


def windows_roots():
    """Local AppData roots for every Windows user we can see, WSL included."""
    roots = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local))
    users = Path("/mnt/c/Users")
    if safe_isdir(users):
        for u in safe_iterdir(users):
            if u.name.lower() in {"public", "default", "default user", "all users"}:
                continue
            p = u / "AppData/Local"
            if safe_isdir(p):
                roots.append(p)
    return roots


def find_chromium():
    found = []
    for root in windows_roots() + [Path.home() / ".config"]:
        for sub in CHROMIUM_DIRS + [d.split("/", 1)[-1] for d in CHROMIUM_DIRS]:
            base = root / sub
            if not safe_isdir(base):
                continue
            for prof in safe_iterdir(base):
                hist = prof / "History"
                if safe_isdir(prof) and hist.is_file():
                    found.append(("chromium", prof.parent.parent.name.lower() or "chrome",
                                  prof.name, hist))
    return found


def find_firefox():
    found = []
    candidates = [r.parent / "Roaming/Mozilla/Firefox/Profiles" for r in windows_roots()]
    candidates += [Path.home() / ".mozilla/firefox"]
    for base in candidates:
        if not safe_isdir(base):
            continue
        for prof in safe_iterdir(base):
            places = prof / "places.sqlite"
            if places.is_file():
                found.append(("firefox", "firefox", prof.name, places))
    return found


def open_copy(path):
    """Copy the (possibly locked) db somewhere we can read it."""
    tmp = Path(tempfile.mkdtemp()) / "hist.sqlite"
    shutil.copy2(path, tmp)
    for side in ("-wal", "-shm"):
        s = Path(str(path) + side)
        if s.exists():
            shutil.copy2(s, str(tmp) + side)
    conn = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn, tmp.parent


def read_chromium(path, browser, profile):
    conn, tmpdir = open_copy(path)
    try:
        q = """
            SELECT v.id, v.visit_time, v.transition, u.url, u.title
            FROM visits v JOIN urls u ON u.id = v.url
            ORDER BY v.visit_time
        """
        for r in conn.execute(q):
            ts = CHROME_EPOCH + timedelta(microseconds=r["visit_time"])
            if not (2000 < ts.year < 2100):
                continue
            yield (
                db.iso(ts), browser, "visit",
                f"{profile}:{r['id']}",
                {
                    "url": r["url"],
                    "host": urlparse(r["url"]).netloc,
                    "title": r["title"],
                    "profile": profile,
                    "transition": TRANSITIONS.get(r["transition"] & 0xFF, "other"),
                },
            )
    finally:
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def read_firefox(path, browser, profile):
    conn, tmpdir = open_copy(path)
    try:
        q = """
            SELECT h.id, h.visit_date, h.visit_type, p.url, p.title
            FROM moz_historyvisits h JOIN moz_places p ON p.id = h.place_id
            ORDER BY h.visit_date
        """
        for r in conn.execute(q):
            if not r["visit_date"]:
                continue
            ts = datetime.fromtimestamp(r["visit_date"] / 1_000_000, tz=timezone.utc)
            if not (2000 < ts.year < 2100):
                continue
            yield (
                db.iso(ts), browser, "visit",
                f"{profile}:{r['id']}",
                {
                    "url": r["url"],
                    "host": urlparse(r["url"]).netloc,
                    "title": r["title"],
                    "profile": profile,
                    "visit_type": r["visit_type"],
                },
            )
    finally:
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="show discovered profiles only")
    ap.add_argument("--path", help="import one specific history file")
    ap.add_argument("--kind", choices=["chromium", "firefox"], help="with --path")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    if args.path:
        kind = args.kind or ("firefox" if "places" in args.path else "chromium")
        targets = [(kind, kind, "manual", Path(args.path))]
    else:
        targets = find_chromium() + find_firefox()

    if not targets:
        sys.exit("no browser profiles found — pass --path to point at one directly")

    if args.list:
        for kind, browser, profile, path in targets:
            print(f"  {browser:<10} {profile:<20} {path}")
        return

    with db.store(args.db) as conn:
        for kind, browser, profile, path in targets:
            print(f"  {browser}/{profile}")
            reader = read_chromium if kind == "chromium" else read_firefox
            try:
                seen, inserted = db.insert_many(conn, reader(path, browser, profile))
                print(f"    {seen:,} seen, {inserted:,} new")
            except sqlite3.DatabaseError as e:
                print(f"    skipped ({e})")
        db.mark_run(conn, "browser", note=f"{len(targets)} profiles")


if __name__ == "__main__":
    main()
