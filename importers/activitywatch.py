"""ActivityWatch -> events"""
import argparse, json, subprocess, sys, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db

SOURCE = "activitywatch"
PORT = 5600
PAGE = 5000
MIN_SECONDS = 3.0

def gateway():
    try:
        out = subprocess.run(["ip","route"], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            if line.startswith("default"):
                return line.split()[2]
    except Exception:
        pass
    return None

def resolv_nameserver():
    try:
        for line in Path("/etc/resolv.conf").read_text().splitlines():
            if line.startswith("nameserver"):
                return line.split()[1]
    except Exception:
        pass
    return None

def candidates(explicit=None):
    import os
    seen = []
    for h in (explicit, os.environ.get("AW_HOST"), "localhost", gateway(), resolv_nameserver()):
        if h and h not in seen:
            seen.append(h)
    return seen

def get(host, path, timeout=10):
    url = f"http://{host}:{PORT}/api/0{path}"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())

def find_server(explicit=None):
    tried = []
    for host in candidates(explicit):
        try:
            return host, get(host, "/info", timeout=4)
        except Exception as e:
            tried.append(f"{host} ({type(e).__name__})")
    print("  could not reach ActivityWatch. tried: " + ", ".join(tried))
    sys.exit(1)

def classify(bucket):
    t = (bucket.get("type") or "").lower()
    bid = bucket["id"].lower()
    if "afk" in t or "afk" in bid: return "afk"
    if "web" in t or "web" in bid or "browser" in bid: return "web"
    if "window" in t or "currentwindow" in t: return "window"
    return None

def fetch(host, bucket_id, start=None, limit=PAGE):
    path = f"/buckets/{quote(bucket_id, safe='')}/events?limit={limit}"
    if start:
        path += f"&start={quote(start)}"
    return get(host, path)

def to_rows(bucket_id, kind, events, min_seconds):
    for e in events:
        dur = float(e.get("duration") or 0)
        if kind != "afk" and dur < min_seconds:
            continue
        ts = e.get("timestamp")
        if not ts:
            continue
        try:
            dt = datetime.fromisoformat(ts.replace("Z","+00:00"))
        except ValueError:
            continue
        d = e.get("data") or {}
        payload = {"seconds": round(dur,1), "bucket": bucket_id}
        if kind == "window":
            payload["app"] = d.get("app"); payload["title"] = d.get("title")
        elif kind == "afk":
            payload["status"] = d.get("status")
            payload["at_keyboard"] = d.get("status") == "not-afk"
        elif kind == "web":
            url = d.get("url") or ""
            payload["url"] = url
            payload["host"] = urlparse(url).netloc or None
            payload["title"] = d.get("title")
            payload["audible"] = d.get("audible")
            payload["incognito"] = d.get("incognito")
        yield (db.iso(dt), SOURCE, kind, f"{bucket_id}:{e.get('id')}", payload)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--buckets", action="store_true")
    ap.add_argument("--host")
    ap.add_argument("--min", type=float, default=MIN_SECONDS)
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    host, info = find_server(args.host)
    print(f"  connected to {host}:{PORT} ({info.get('version','?')})")

    buckets = get(host, "/buckets/")
    if args.buckets:
        for bid, b in sorted(buckets.items()):
            print(f"    {classify(b) or '-':<7} {bid}")
            print(f"            type={b.get('type')} last={(b.get('last_updated') or '')[:19]}")
        return

    total_new = 0
    with db.store(args.db) as conn:
        for bid, b in sorted(buckets.items()):
            kind = classify(b)
            if kind is None:
                continue
            state_key = f"aw:{bid}"
            cursor = None
            if not args.full:
                prev = db.last_ts(conn, state_key)
                if prev:
                    dt = datetime.strptime(prev, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    cursor = (dt - timedelta(seconds=1)).isoformat()
            seen = new = 0
            newest = None
            while True:
                try:
                    batch = fetch(host, bid, cursor)
                except urllib.error.HTTPError as e:
                    print(f"    {bid}: HTTP {e.code}, skipped"); break
                if not batch:
                    break
                s, n = db.insert_many(conn, list(to_rows(bid, kind, batch, args.min)))
                seen += len(batch); new += n
                stamps = [e["timestamp"] for e in batch if e.get("timestamp")]
                if stamps:
                    newest = max(stamps)
                if len(batch) < PAGE:
                    break
                cursor = max(stamps)
            if newest:
                dt = datetime.fromisoformat(newest.replace("Z","+00:00"))
                db.mark_run(conn, state_key, last_ts=db.iso(dt))
            total_new += new
            print(f"    {kind:<7} {bid[:46]:<46} {seen:>7,} seen {new:>7,} new")
    print(f"  {total_new:,} new events")

if __name__ == "__main__":
    main()
