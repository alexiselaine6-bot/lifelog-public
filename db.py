"""
Core event store for the lifelog.

One table. Everything is an event with a UTC timestamp, a source, a kind,
and a JSON payload. Do not normalize yet. Normalize in pandas, later,
once you know what you actually query.

    ts_utc   ISO8601 with 'Z', always UTC, always sortable as text
    source   where it came from: lastfm, chrome, firefox, takeout, fs, git
    kind     what happened: scrobble, visit, location, watch, file_touch, commit
    ext_id   stable dedupe key from the source. Re-running an importer is a no-op.
    payload  raw-ish JSON. Keep more than you think you need.
"""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = os.environ.get("LIFELOG_DB", str(Path.home() / "lifelog" / "lifelog.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY,
    ts_utc  TEXT NOT NULL,
    source  TEXT NOT NULL,
    kind    TEXT NOT NULL,
    ext_id  TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_events_dedupe
    ON events (source, kind, ext_id);

CREATE INDEX IF NOT EXISTS idx_events_ts     ON events (ts_utc);
CREATE INDEX IF NOT EXISTS idx_events_source ON events (source, ts_utc);

-- Bookkeeping so incremental imports know where they left off.
CREATE TABLE IF NOT EXISTS import_state (
    source     TEXT PRIMARY KEY,
    last_ts    TEXT,
    last_run   TEXT,
    note       TEXT
);
"""


def connect(db_path=DEFAULT_DB):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def store(db_path=DEFAULT_DB):
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def iso(dt):
    """Any datetime -> canonical UTC ISO8601 string."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_unix(seconds):
    return iso(datetime.fromtimestamp(float(seconds), tz=timezone.utc))


def insert_many(conn, rows, batch=2000):
    """
    rows: iterable of (ts_utc, source, kind, ext_id, payload_dict)
    Returns (seen, inserted). Duplicates are silently ignored.
    """
    seen = 0
    inserted = 0
    buf = []

    def flush():
        nonlocal inserted, buf
        if not buf:
            return
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO events (ts_utc, source, kind, ext_id, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            buf,
        )
        inserted += conn.total_changes - before
        buf = []

    for ts, source, kind, ext_id, payload in rows:
        seen += 1
        buf.append((ts, source, kind, str(ext_id), json.dumps(payload, ensure_ascii=False)))
        if len(buf) >= batch:
            flush()
    flush()
    conn.commit()
    return seen, inserted


def mark_run(conn, source, last_ts=None, note=None):
    conn.execute(
        "INSERT INTO import_state (source, last_ts, last_run, note) VALUES (?,?,?,?) "
        "ON CONFLICT(source) DO UPDATE SET "
        "  last_ts=COALESCE(excluded.last_ts, import_state.last_ts), "
        "  last_run=excluded.last_run, note=excluded.note",
        (source, last_ts, iso(datetime.now(timezone.utc)), note),
    )
    conn.commit()


def last_ts(conn, source):
    row = conn.execute(
        "SELECT last_ts FROM import_state WHERE source = ?", (source,)
    ).fetchone()
    return row["last_ts"] if row else None


def report(conn):
    rows = conn.execute(
        "SELECT source, kind, COUNT(*) n, MIN(ts_utc) first, MAX(ts_utc) last "
        "FROM events GROUP BY source, kind ORDER BY n DESC"
    ).fetchall()
    if not rows:
        print("(empty)")
        return
    w = max(len(f"{r['source']}/{r['kind']}") for r in rows)
    total = 0
    for r in rows:
        total += r["n"]
        label = f"{r['source']}/{r['kind']}"
        print(f"  {label:<{w}}  {r['n']:>9,}   {r['first'][:10]} -> {r['last'][:10]}")
    print(f"  {'TOTAL':<{w}}  {total:>9,}")


if __name__ == "__main__":
    with store() as conn:
        print(f"db: {DEFAULT_DB}")
        report(conn)
