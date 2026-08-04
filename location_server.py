"""OwnTracks -> events."""
import argparse, base64, json, sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import db

SOURCE = "owntracks"
TRIG = {"p": "timer", "c": "region", "b": "beacon", "r": "response", "u": "manual",
        "t": "timer_move", "v": "monitoring", "l": "location", "a": "automatic"}
TOKEN = None
DB_PATH = None

def to_events(m):
    t = m.get("_type")
    if t == "location":
        tst = m.get("tst")
        if tst is None or m.get("lat") is None: return
        yield (db.from_unix(tst), SOURCE, "location", "%s:%s" % (tst, m.get("tid", "")), {
            "lat": round(float(m["lat"]), 6), "lon": round(float(m["lon"]), 6),
            "accuracy_m": m.get("acc"), "altitude_m": m.get("alt"),
            "speed_kmh": m.get("vel"), "course": m.get("cog"),
            "battery": m.get("batt"), "charging": m.get("bs"),
            "connection": m.get("conn"), "trigger": TRIG.get(m.get("t"), m.get("t")),
            "device": m.get("tid")})
    elif t == "transition":
        tst = m.get("tst")
        if tst is None: return
        yield (db.from_unix(tst), SOURCE, "geofence",
               "%s:%s:%s" % (tst, m.get("desc", ""), m.get("event", "")), {
                   "event": m.get("event"), "region": m.get("desc"),
                   "lat": m.get("lat"), "lon": m.get("lon"),
                   "accuracy_m": m.get("acc"),
                   "trigger": TRIG.get(m.get("t"), m.get("t"))})

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _reply(self, code=200, body=b"[]"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply(200, b'{"ok":true}') if self.path.startswith("/health") else self._reply(404)

    def do_POST(self):
        if TOKEN:
            auth = self.headers.get("Authorization", "")
            ok = False
            if auth.startswith("Basic "):
                try:
                    _, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
                    ok = pw == TOKEN
                except Exception:
                    ok = False
            if not ok:
                self._reply(401); return
        try:
            n = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(n) or b"{}")
        except Exception as e:
            print("  bad request: %s" % e); self._reply(400); return

        rows = list(to_events(msg))
        if rows:
            try:
                with db.store(DB_PATH) as conn:
                    seen, new = db.insert_many(conn, rows)
                stamp = datetime.now().strftime("%H:%M:%S")
                for ts, _, kind, _, p in rows:
                    if kind == "location":
                        print("  %s  %.5f,%.5f  +/-%sm  %s  batt %s%%%s" % (
                            stamp, p["lat"], p["lon"], p.get("accuracy_m") or "?",
                            p.get("trigger") or "", p.get("battery") or "?",
                            "" if new else "  (dup)"))
                    else:
                        print("  %s  %s: %s %s" % (stamp, kind, p.get("event"), p.get("region")))
            except Exception as e:
                print("  write failed: %s" % e); self._reply(500); return
        self._reply()

def main():
    global TOKEN, DB_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3015)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--token")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    a = ap.parse_args()
    TOKEN, DB_PATH = a.token, a.db
    with db.store(a.db) as conn:
        n = conn.execute("SELECT COUNT(*) c FROM events WHERE source=?", (SOURCE,)).fetchone()["c"]
    print("\n  listening on %s:%d" % (a.host, a.port))
    print("  post to      http://<tailscale-ip>:%d/pub" % a.port)
    print("  auth         %s" % ("password required" if TOKEN else "none"))
    print("  database     %s  (%d location events so far)" % (a.db, n))
    print("  ctrl-c to stop\n")
    try:
        ThreadingHTTPServer((a.host, a.port), H).serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped\n")

if __name__ == "__main__":
    main()
