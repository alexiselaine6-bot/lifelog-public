"""Browse the archive: any day, plus search. python3 browse_server.py"""
import argparse, json, os, sqlite3, time, urllib.parse, urllib.request, sys
from datetime import date, timedelta
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
sys.path.insert(0, str(Path(__file__).resolve().parent))
import db
try:
    import dayfull as dm
except ImportError:
    import day as dm

DB = None
FIELDS = ["track","artist","album","title","host","url","path","app",
          "substance","note","region","name"]

def ro():
    c = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    c.row_factory = sqlite3.Row
    return c

CSS = """*{box-sizing:border-box}body{margin:0;padding:26px 16px 60px;background:#17131f;
color:#e8e0f5;font:14px/1.6 ui-monospace,Menlo,monospace}.w{max-width:840px;margin:0 auto}
h1{font-weight:300;font-size:27px;margin:0 0 18px;letter-spacing:-.02em}
input{background:#1e192a;border:1px solid #2c2540;color:#e8e0f5;border-radius:4px;
padding:0 12px;height:46px;font:15px ui-monospace,monospace;width:100%}
input:focus{outline:none;border-color:#b9a5e3}input[type=date]{color-scheme:dark;text-align:center}
.bar{display:grid;grid-template-columns:48px 1fr 48px;gap:8px;margin-bottom:10px}
.bar2{display:grid;grid-template-columns:1fr 74px;gap:8px;margin-bottom:22px}
a.b,button{display:flex;align-items:center;justify-content:center;height:46px;
border-radius:4px;border:1px solid #2c2540;background:#241f33;color:#e8e0f5;
font:500 16px ui-monospace,monospace;text-decoration:none;cursor:pointer}
button{background:#b9a5e3;border-color:#b9a5e3;color:#17131f;font-size:14px}
.slot{display:grid;grid-template-columns:58px 1fr;gap:12px;padding:7px 0;
border-top:1px solid #2c2540}time{color:#b9a5e3;font-size:12.5px}
.ln{display:flex;gap:9px}.ln i{font-style:normal;width:14px;flex:none}
.music{color:#b9a5e3}.web{color:#7fd4c1}.app{color:#d8c4a0}.note{color:#7fd4c1}
.place{color:#d8c4a0}.dose{color:#d8c4a0}.check{color:#e8e0f5}
.gap{color:#5d5470;font-size:11.5px;padding:10px 0 10px 70px;letter-spacing:.1em}
.none{color:#5d5470;padding:20px 0}
.hit{display:block;padding:10px 0;border-bottom:1px solid #221d31;text-decoration:none;color:#e8e0f5}
.hit .d{color:#b9a5e3;font-size:13px}.hit .s{color:#8b7fa3;font-size:12.5px}
.f{margin-top:34px;padding-top:14px;border-top:1px solid #2c2540;display:flex;gap:14px}
.f a{color:#8b7fa3;font-size:12.5px;text-decoration:none}"""

def shell(body, title):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s</title><style>%s</style></head><body><div class="w">%s'
            '<div class="f"><a href="../dash/">dashboard</a><a href="../in/">check in</a>'
            '<a href="../dose/">doses</a></div></div></body></html>'
            % (escape(title), CSS, body))

def day_html(d):
    c = ro(); events = dm.load(c, d); c.close()
    if not events:
        return '<div class="none">nothing recorded</div>', 0
    S = dm.summarize(events, 30)
    out, prev = [], None
    for k in sorted(S):
        body = dm.lines_for(S[k], 9999)
        if not body: continue
        if prev is not None and (k - prev - 1) * 30 >= 45:
            out.append('<div class="gap">%s quiet</div>' % dm.gap_label((k-prev-1)*30))
        prev = k
        inner = "".join('<div class="ln %s"><i>%s</i>%s</div>'
                        % (kd, dm.G.get(kd," "), escape(str(t))) for kd, t in body)
        out.append('<div class="slot"><time>%02d:%02d</time><div>%s</div></div>'
                   % ((k*30)//60, (k*30)%60, inner))
    return "".join(out), len(events)

def day_page(d):
    html, n = day_html(d)
    return shell(
      '<h1>%s</h1>'
      '<form method="get"><div class="bar">'
      '<a class="b" href="?d=%s">&larr;</a>'
      '<input type="date" name="d" value="%s" onchange="this.form.submit()">'
      '<a class="b" href="?d=%s">&rarr;</a></div></form>'
      '<form method="get"><div class="bar2">'
      '<input name="q" placeholder="search everything" autocapitalize="none">'
      '<button type="submit">find</button></div></form>'
      '<div class="none" style="padding:0 0 14px">%d events</div>%s'
      % (d.strftime("%A %d %B %Y"), (d-timedelta(days=1)).isoformat(),
         d.isoformat(), (d+timedelta(days=1)).isoformat(), n, html),
      d.isoformat())

def search_page(term):
    term = term.strip()
    days = {}
    if len(term) >= 2:
        like = "%" + term.replace("%","").replace("_","") + "%"
        where = " OR ".join("json_extract(payload,'$.%s') LIKE ?" % f for f in FIELDS)
        try:
            c = ro()
            rows = c.execute("SELECT date(ts_utc,'localtime') d, payload FROM events "
                             "WHERE %s ORDER BY ts_utc DESC LIMIT 400" % where,
                             tuple([like]*len(FIELDS))).fetchall()
            c.close()
        except Exception:
            rows = []
        for r in rows:
            d = r["d"]
            if d not in days: days[d] = {"n":0, "s":""}
            days[d]["n"] += 1
            if not days[d]["s"]:
                try: p = json.loads(r["payload"])
                except Exception: p = {}
                for f in FIELDS:
                    v = p.get(f)
                    if v and term.lower() in str(v).lower():
                        pre = (p.get("artist")+" - ") if f=="track" and p.get("artist") else ""
                        days[d]["s"] = pre + str(v)[:110]; break
    if not days:
        body = '<div class="none">nothing matches</div>'
    else:
        body = "".join('<a class="hit" href="?d=%s"><span class="d">%s</span> '
                       '<span class="s">&middot; %d</span><div class="s">%s</div></a>'
                       % (d, d, days[d]["n"], escape(days[d]["s"]))
                       for d in sorted(days, reverse=True))
    return shell('<h1>%s</h1>'
      '<form method="get"><div class="bar2">'
      '<input name="q" value="%s" autocapitalize="none">'
      '<button type="submit">find</button></div></form>'
      '<div class="none" style="padding:0 0 12px">%d day(s)</div>%s'
      % (escape(term), escape(term), len(days), body), "search")


def feed(n=12):
    """Recent events across every source, newest first, as JSON."""
    try:
        c = ro()
        rows = c.execute(
            "SELECT time(ts_utc,'localtime') t, date(ts_utc,'localtime') d, "
            "       source, kind, payload FROM events "
            "ORDER BY ts_utc DESC LIMIT ?", (n,)).fetchall()
        c.close()
    except Exception:
        return "[]"
    out = []
    for r in rows:
        try:
            p = json.loads(r["payload"])
        except Exception:
            p = {}
        if p.get("track"):
            what = "%s - %s" % (p.get("artist") or "?", p["track"])
        elif p.get("substance"):
            what = "%s %s%s" % (p["substance"], p.get("amount"), p.get("unit") or "")
        elif r["kind"] == "checkin":
            what = "energy %s / sensory %s" % (p.get("energy"), p.get("sensory"))
        elif p.get("lat") is not None:
            what = "%.4f,%.4f" % (p["lat"], p["lon"])
        else:
            what = (p.get("host") or p.get("app") or p.get("path")
                    or p.get("title") or r["kind"])
        out.append({"t": r["t"][:5], "d": r["d"], "kind": r["kind"],
                    "what": str(what)[:70]})
    return json.dumps(out)



_NP_CACHE = {"t": 0, "data": {"playing": False}}


def _lastfm_creds():
    key = os.environ.get("LASTFM_API_KEY")
    user = os.environ.get("LASTFM_USER")
    if key and user:
        return key, user
    envp = Path(__file__).resolve().parent / ".env"
    if envp.exists():
        for line in envp.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if k.strip() == "LASTFM_API_KEY" and not key:
                key = v
            elif k.strip() == "LASTFM_USER" and not user:
                user = v
    return key, user


def parse_nowplaying(data):
    try:
        tracks = data.get("recenttracks", {}).get("track", [])
    except AttributeError:
        return {"playing": False}
    if isinstance(tracks, dict):
        tracks = [tracks]
    for t in tracks:
        attr = t.get("@attr") or {}
        if str(attr.get("nowplaying", "")).lower() == "true":
            return {"playing": True,
                    "artist": (t.get("artist") or {}).get("#text") or "",
                    "track": t.get("name") or "",
                    "album": (t.get("album") or {}).get("#text") or ""}
    return {"playing": False}


def nowplaying():
    now = time.time()
    if now - _NP_CACHE["t"] < 20:
        return _NP_CACHE["data"]
    key, user = _lastfm_creds()
    if not key or not user:
        return {"playing": False, "error": "no credentials"}
    url = ("https://ws.audioscrobbler.com/2.0/?method=user.getrecenttracks"
           "&user=%s&api_key=%s&format=json&limit=1"
           % (urllib.parse.quote(user), urllib.parse.quote(key)))
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            data = json.loads(r.read().decode("utf-8"))
        out = parse_nowplaying(data)
    except Exception:
        out = _NP_CACHE["data"]
    _NP_CACHE["t"] = now
    _NP_CACHE["data"] = out
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urlparse(self.path); qs = parse_qs(u.query)
        if u.path.rstrip("/").endswith("/nowplaying"):
            b = json.dumps(nowplaying()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(b); return
        if u.path.rstrip("/").endswith("/health"):
            b = b'{"ok":true}'
        elif u.path.rstrip("/").endswith("/feed"):
            try:
                n = min(int(qs.get("n", ["12"])[0]), 60)
            except ValueError:
                n = 12
            b = feed(n).encode("utf-8")
        elif "q" in qs:
            b = search_page(qs["q"][0][:120]).encode("utf-8")
        else:
            raw = qs.get("d", [""])[0]
            try: d = date.fromisoformat(raw) if raw else date.today()
            except ValueError: d = date.today()
            b = day_page(d).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(b)

def main():
    global DB
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3019)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    a = ap.parse_args(); DB = a.db
    print("\n  browse on %s:%d\n" % (a.host, a.port))
    try:
        ThreadingHTTPServer((a.host, a.port), H).serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped\n")

if __name__ == "__main__":
    main()
