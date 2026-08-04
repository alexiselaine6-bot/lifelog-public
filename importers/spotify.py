"""
Spotify streaming history -> events

Handles both things Spotify will hand you:

  Extended streaming history   Streaming_History_Audio_2015-2017_0.json
                               ts, ms_played, skipped, shuffle, reason_start/end,
                               platform, offline. The good one.

  Account data (1 year only)   StreamingHistory0.json
                               endTime, artistName, trackName, msPlayed. Thin,
                               but imported anyway if it's what you've got.

Point it at the unzipped folder OR straight at the .zip — no need to extract:

    python -m importers.spotify ~/Downloads/my_spotify_data.zip
    python -m importers.spotify ~/Downloads/Spotify\\ Extended\\ Streaming\\ History/

Podcasts and audiobooks are imported as separate kinds so they don't pollute
music stats. Filter with kind='play'.

Privacy: the export contains your IP address and user agent per play. Those are
dropped by default — pass --keep-ip if you actually want them, which you don't.
"""

import argparse
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db  # noqa: E402

SOURCE = "spotify"

# Below this, a play is a skip-through rather than listening. 30s is also
# Spotify's own royalty threshold and roughly what Last.fm scrobbles at.
SCROBBLE_MS = 30_000


def parse_ts(value):
    if not value:
        return None
    s = str(value).strip().replace("Z", "+00:00")
    if len(s) == 16 and " " in s:  # basic export: "2023-01-01 14:23"
        s += ":00+00:00"
    elif " " in s and "+" not in s:
        s = s.replace(" ", "T") + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def extended_row(r, keep_ip):
    ts = parse_ts(r.get("ts"))
    if not ts:
        return None

    track = r.get("master_metadata_track_name")
    episode = r.get("episode_name")
    book = r.get("audiobook_title") or r.get("audiobook_chapter_title")

    if track:
        kind = "play"
        name = track
        uri = r.get("spotify_track_uri")
        payload = {
            "track": track,
            "artist": r.get("master_metadata_album_artist_name"),
            "album": r.get("master_metadata_album_album_name"),
            "uri": uri,
        }
    elif episode:
        kind = "podcast_play"
        name = episode
        uri = r.get("spotify_episode_uri")
        payload = {"episode": episode, "show": r.get("episode_show_name"), "uri": uri}
    elif book:
        kind = "audiobook_play"
        name = book
        uri = r.get("audiobook_uri")
        payload = {"title": book, "chapter": r.get("audiobook_chapter_title"), "uri": uri}
    else:
        return None  # anonymous/unknown row, Spotify emits a few

    ms = r.get("ms_played") or 0
    payload.update({
        "ms_played": ms,
        "seconds": round(ms / 1000, 1),
        "counts_as_listen": ms >= SCROBBLE_MS,
        "skipped": r.get("skipped"),
        "shuffle": r.get("shuffle"),
        "offline": r.get("offline"),
        "incognito": r.get("incognito_mode"),
        "reason_start": r.get("reason_start"),
        "reason_end": r.get("reason_end"),
        "platform": r.get("platform"),
        "country": r.get("conn_country"),
    })
    if keep_ip:
        payload["ip"] = r.get("ip_addr") or r.get("ip_addr_decrypted")
        payload["user_agent"] = r.get("user_agent_decrypted")

    ext = f"{db.iso(ts)}:{(uri or name)[:60]}:{ms}"
    return (db.iso(ts), SOURCE, kind, ext, payload)


def basic_row(r):
    """Account-data export. endTime is the END of the play, in local time."""
    ts = parse_ts(r.get("endTime"))
    if not ts:
        return None
    ms = r.get("msPlayed") or 0
    track = r.get("trackName")
    if not track:
        return None
    return (
        db.iso(ts), SOURCE, "play",
        f"{db.iso(ts)}:{track[:60]}:{ms}",
        {
            "track": track,
            "artist": r.get("artistName"),
            "ms_played": ms,
            "seconds": round(ms / 1000, 1),
            "counts_as_listen": ms >= SCROBBLE_MS,
            "export": "basic",
            "ts_is_end": True,
        },
    )


def rows_from(data, keep_ip):
    if not isinstance(data, list):
        return
    for r in data:
        if not isinstance(r, dict):
            continue
        out = extended_row(r, keep_ip) if "ts" in r else basic_row(r)
        if out:
            yield out


def sources(path):
    """Yield (label, parsed_json) from a zip or a directory."""
    path = Path(path).expanduser()

    if path.is_file() and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist()
                     if n.lower().endswith(".json")
                     and ("streaming_history_audio" in n.lower()
                          or Path(n).name.lower().startswith("streaminghistory"))]
            if not names:
                sys.exit("no streaming history JSON inside that zip")
            for n in sorted(names):
                with z.open(n) as f:
                    yield Path(n).name, json.load(f)
        return

    if path.is_file():
        yield path.name, json.loads(path.read_text(encoding="utf-8"))
        return

    files = sorted(
        p for p in path.rglob("*.json")
        if "streaming_history_audio" in p.name.lower()
        or p.name.lower().startswith("streaminghistory")
    )
    if not files:
        sys.exit(f"no streaming history JSON under {path}")
    for p in files:
        yield p.name, json.loads(p.read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="the .zip, the unzipped folder, or one .json")
    ap.add_argument("--keep-ip", action="store_true", help="retain IP + user agent")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    total_seen = total_new = 0
    with db.store(args.db) as conn:
        for label, data in sources(args.path):
            seen, new = db.insert_many(conn, rows_from(data, args.keep_ip))
            total_seen += seen
            total_new += new
            print(f"  {label:<45} {seen:>7,} seen  {new:>7,} new")
        db.mark_run(conn, SOURCE)

        print(f"\n  {'TOTAL':<45} {total_seen:>7,} seen  {total_new:>7,} new")
        row = conn.execute(
            "SELECT MIN(ts_utc) a, MAX(ts_utc) b, "
            "  SUM(json_extract(payload,'$.ms_played')) ms, "
            "  SUM(json_extract(payload,'$.counts_as_listen')) real_plays "
            "FROM events WHERE source=? AND kind='play'", (SOURCE,)
        ).fetchone()
        if row and row["a"]:
            hours = (row["ms"] or 0) / 3.6e6
            print(f"  {row['a'][:10]} -> {row['b'][:10]}, "
                  f"{hours:,.0f} hours, {row['real_plays'] or 0:,} plays over 30s")


if __name__ == "__main__":
    main()
