"""
Google Takeout -> events

Point it at an unzipped Takeout folder and it walks for the files it knows:

    Records.json / location-history.json   -> location pings and timeline segments
    Semantic Location History/*.json       -> place visits and activity segments
    watch-history.json                     -> youtube watches
    MyActivity.json (Search)               -> search queries

    python -m importers.takeout ~/Takeout

Records.json can be several hundred MB. If ijson is installed it streams;
otherwise it loads the whole thing into memory, which works but will make
your laptop think about its choices for a minute.
    pip install ijson
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db  # noqa: E402

SOURCE = "takeout"

try:
    import ijson
    HAVE_IJSON = True
except ImportError:
    HAVE_IJSON = False


def parse_ts(value):
    """Google has used ~5 timestamp formats. Accept all of them."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    s = str(value).strip()
    if s.isdigit():  # timestampMs
        return datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc)
    s = s.replace("Z", "+00:00")
    # Python only takes 3 or 6 fractional digits; Google emits whatever it feels like.
    s = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), s)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def geo_from_string(s):
    """New-format geo strings look like 'geo:37.123456,-122.123456'."""
    if not isinstance(s, str) or "," not in s:
        return None, None
    try:
        lat, lon = s.replace("geo:", "").split(",")[:2]
        return round(float(lat), 6), round(float(lon), 6)
    except ValueError:
        return None, None


def location_records(path):
    """Old Takeout format: Location History/Records.json"""
    def emit(rec):
        ts = parse_ts(rec.get("timestamp") or rec.get("timestampMs"))
        if not ts:
            return None
        lat = rec.get("latitudeE7")
        lon = rec.get("longitudeE7")
        if lat is None or lon is None:
            return None
        lat, lon = round(lat / 1e7, 6), round(lon / 1e7, 6)
        return (
            db.iso(ts), SOURCE, "location", f"rec:{db.iso(ts)}:{lat},{lon}",
            {
                "lat": lat, "lon": lon,
                "accuracy_m": rec.get("accuracy"),
                "altitude_m": rec.get("altitude"),
                "source": rec.get("source"),
                "device": rec.get("deviceTag"),
            },
        )

    if HAVE_IJSON:
        with open(path, "rb") as f:
            for rec in ijson.items(f, "locations.item"):
                out = emit(rec)
                if out:
                    yield out
    else:
        print("    (no ijson — loading whole file, this may take a while)")
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for rec in data.get("locations", []):
            out = emit(rec)
            if out:
                yield out


def timeline_json(path):
    """Newer on-device export: a flat list of visit / activity / path segments."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("semanticSegments") or data.get("timelineObjects") or []

    for seg in data:
        start = parse_ts(seg.get("startTime") or seg.get("startTimestamp"))
        end = parse_ts(seg.get("endTime") or seg.get("endTimestamp"))
        if not start:
            continue

        if "visit" in seg:
            v = seg["visit"]
            tp = (v.get("topCandidate") or {})
            lat, lon = geo_from_string(tp.get("placeLocation"))
            yield (
                db.iso(start), SOURCE, "place_visit", f"visit:{db.iso(start)}",
                {
                    "lat": lat, "lon": lon,
                    "place_id": tp.get("placeId"),
                    "semantic_type": tp.get("semanticType"),
                    "probability": v.get("probability"),
                    "end": db.iso(end) if end else None,
                    "duration_min": round((end - start).total_seconds() / 60, 1) if end else None,
                },
            )
        elif "activity" in seg:
            a = seg["activity"]
            slat, slon = geo_from_string(a.get("start"))
            elat, elon = geo_from_string(a.get("end"))
            yield (
                db.iso(start), SOURCE, "activity", f"act:{db.iso(start)}",
                {
                    "mode": (a.get("topCandidate") or {}).get("type"),
                    "distance_m": a.get("distanceMeters"),
                    "start_lat": slat, "start_lon": slon,
                    "end_lat": elat, "end_lon": elon,
                    "end": db.iso(end) if end else None,
                },
            )


def semantic_history(path):
    """Older Semantic Location History/<year>/<year>_<MONTH>.json"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for obj in data.get("timelineObjects", []):
        if "placeVisit" in obj:
            pv = obj["placeVisit"]
            loc = pv.get("location", {})
            dur = pv.get("duration", {})
            start = parse_ts(dur.get("startTimestamp") or dur.get("startTimestampMs"))
            end = parse_ts(dur.get("endTimestamp") or dur.get("endTimestampMs"))
            if not start:
                continue
            lat = loc.get("latitudeE7")
            lon = loc.get("longitudeE7")
            yield (
                db.iso(start), SOURCE, "place_visit", f"visit:{db.iso(start)}",
                {
                    "lat": round(lat / 1e7, 6) if lat else None,
                    "lon": round(lon / 1e7, 6) if lon else None,
                    "name": loc.get("name"),
                    "address": loc.get("address"),
                    "place_id": loc.get("placeId"),
                    "end": db.iso(end) if end else None,
                    "duration_min": round((end - start).total_seconds() / 60, 1) if end else None,
                },
            )
        elif "activitySegment" in obj:
            a = obj["activitySegment"]
            dur = a.get("duration", {})
            start = parse_ts(dur.get("startTimestamp") or dur.get("startTimestampMs"))
            end = parse_ts(dur.get("endTimestamp") or dur.get("endTimestampMs"))
            if not start:
                continue
            yield (
                db.iso(start), SOURCE, "activity", f"act:{db.iso(start)}",
                {
                    "mode": a.get("activityType"),
                    "distance_m": a.get("distance"),
                    "end": db.iso(end) if end else None,
                },
            )


def my_activity(path, kind, product):
    """watch-history.json and Search/MyActivity.json share a shape."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for item in data:
        ts = parse_ts(item.get("time"))
        if not ts:
            continue
        title = item.get("title", "")
        subs = item.get("subtitles") or []
        yield (
            db.iso(ts), SOURCE, kind, f"{kind}:{db.iso(ts)}:{title[:60]}",
            {
                "title": title,
                "url": item.get("titleUrl"),
                "channel": subs[0].get("name") if subs else None,
                "channel_url": subs[0].get("url") if subs else None,
                "product": product,
                "header": item.get("header"),
            },
        )


def discover(root):
    """Walk the Takeout tree and match files to handlers."""
    root = Path(root).expanduser()
    jobs = []
    for p in root.rglob("*.json"):
        name = p.name.lower()
        parts = [x.lower() for x in p.parts]
        if name == "records.json":
            jobs.append((p, location_records, "location records"))
        elif name in ("location-history.json", "timeline.json"):
            jobs.append((p, timeline_json, "timeline"))
        elif "semantic location history" in " ".join(parts):
            jobs.append((p, semantic_history, "semantic history"))
        elif name == "watch-history.json":
            jobs.append((p, lambda x: my_activity(x, "youtube_watch", "youtube"), "youtube"))
        elif name == "myactivity.json" and "search" in " ".join(parts):
            jobs.append((p, lambda x: my_activity(x, "search", "search"), "search"))
    return jobs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("takeout", help="path to unzipped Takeout folder")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    jobs = discover(args.takeout)
    if not jobs:
        sys.exit(f"nothing recognizable under {args.takeout}")

    with db.store(args.db) as conn:
        for path, handler, label in jobs:
            size = path.stat().st_size / 1e6
            print(f"  {label}: {path.name} ({size:.1f} MB)")
            try:
                seen, inserted = db.insert_many(conn, handler(path))
                print(f"    {seen:,} seen, {inserted:,} new")
            except Exception as e:
                print(f"    failed: {type(e).__name__}: {e}")
        db.mark_run(conn, SOURCE, note=f"{len(jobs)} files")


if __name__ == "__main__":
    main()
