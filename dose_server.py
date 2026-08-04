"""
Doses -> events

A substance and medication log. Tap what you took, adjust the amount, log it.

    python3 dose_server.py                 # port 3018
    tailscale serve --bg --https=443 --set-path=/dose http://localhost:3018

What it's actually for: the two things that are hard to reconstruct from memory
and that matter most are (1) exact timing, which is what half-lives and
interactions hinge on, and (2) honest daily totals over weeks, which is what a
taper is. Both are trivial to capture at the moment and impossible to
reconstruct later.

The substance list lives in ~/lifelog/substances.json so you control it. It's
created with a starter set on first run and you edit it freely — this file is
the only place names, units, and defaults are defined.

Writes kind='dose' with {substance, amount, unit, note}.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db  # noqa: E402

SOURCE = "dose"
DB_PATH = None
CONFIG = None

STARTER = {
    "substances": [
        {"name": "Wellbutrin", "unit": "mg", "default": 150, "step": 75,
         "kind": "rx"},
        {"name": "Prozac", "unit": "mg", "default": 20, "step": 10,
         "kind": "rx"},
        {"name": "Gabapentin", "unit": "mg", "default": 300, "step": 100,
         "kind": "rx"},
        {"name": "Phenibut FAA", "unit": "g", "default": 0.75, "step": 0.25,
         "kind": "taper"},
        {"name": "Caffeine", "unit": "mg", "default": 100, "step": 50,
         "kind": "other"},
        {"name": "THC", "unit": "mg", "default": 5, "step": 2.5,
         "kind": "other"}
    ]
}


def load_config(path):
    p = Path(path)
    if not p.exists():
        p.write_text(json.dumps(STARTER, indent=2), encoding="utf-8")
        print("  wrote starter list to %s — edit it freely" % p)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        print("  bad substances.json (%s), using starter list" % e)
        return STARTER


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>doses</title><style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;padding:calc(env(safe-area-inset-top) + 26px) 18px 40px;
 background:#17131f;color:#e8e0f5;font:16px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
.wrap{max-width:560px;margin:0 auto}
h1{font-weight:300;font-size:30px;margin:0 0 4px;letter-spacing:-.02em}
.when{color:#8b7fa3;font-size:13px;margin-bottom:26px}
h2{font-size:11.5px;color:#5d5470;letter-spacing:.14em;text-transform:uppercase;
 font-weight:400;margin:30px 0 12px}
.card{background:#1e192a;border:1px solid #2c2540;border-radius:5px;
 padding:13px 14px;margin-bottom:10px}
.card.taper{border-color:#4a3f63}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.nm{font-size:16px}
.since{font-size:12px;color:#8b7fa3;white-space:nowrap}
.since.none{color:#5d5470}
.ctl{display:grid;grid-template-columns:54px 1fr 54px 86px;gap:8px;margin-top:11px}
button{appearance:none;border-radius:4px;border:1px solid #2c2540;background:#241f33;
 color:#e8e0f5;font:500 17px ui-monospace,monospace;height:50px;cursor:pointer;
 transition:transform .06s,background .12s}
button:active{transform:scale(.95)}
button.go{background:#b9a5e3;border-color:#b9a5e3;color:#17131f;font-size:14px}
.card.taper button.go{background:#7fd4c1;border-color:#7fd4c1}
.amt{display:flex;align-items:center;justify-content:center;background:#17131f;
 border:1px solid #2c2540;border-radius:4px;font-size:17px;color:#b9a5e3}
.amt input{background:transparent;border:0;color:inherit;text-align:right;
 font:17px ui-monospace,monospace;width:76px;padding:0;height:auto;border-radius:0}
.amt input:focus{outline:none;box-shadow:none}
.amt span{margin-left:6px;font-size:14px;opacity:.65}
.card.taper .amt{color:#7fd4c1}
.today{font-size:12px;color:#5d5470;margin-top:9px}
.msg{margin:18px 0;padding:13px;border-radius:4px;background:#1e192a;
 border:1px solid #2c2540;font-size:13.5px;color:#8b7fa3;min-height:46px}
.msg.ok{color:#7fd4c1;border-color:#7fd4c1}
.msg.err{color:#e0a0a0;border-color:#6b4a4a}
.entry{display:grid;grid-template-columns:62px 1fr;gap:11px;font-size:13px;
 padding:7px 0;border-bottom:1px solid #221d31;color:#8b7fa3}
.entry:last-child{border-bottom:0}
.entry b{color:#b9a5e3;font-weight:400}
.free{display:grid;grid-template-columns:1fr 92px 78px;gap:8px;margin-top:6px}
input{background:#1e192a;border:1px solid #2c2540;color:#e8e0f5;border-radius:4px;
 padding:0 11px;height:50px;font:15px ui-monospace,monospace;width:100%}
input:focus{outline:none;border-color:#b9a5e3}
.hint{color:#5d5470;font-size:11.5px;margin-top:9px;line-height:1.5}
</style></head><body><div class="wrap">

<h1>doses</h1>
<div class="when" id="when"></div>

<div id="cards"></div>

<h2>something else</h2>
<div class="free">
  <input id="fname" placeholder="name" autocapitalize="words">
  <input id="famt" placeholder="amount" inputmode="decimal">
  <button class="go" onclick="freeLog()">log</button>
</div>
<div class="hint">Edit ~/lifelog/substances.json to change what appears above.</div>

<div class="msg" id="msg">tap an amount, then log.</div>

<h2>today</h2>
<div id="today"></div>

</div><script>
var SUBS = [], amounts = {};

function fmt(n){ return (Math.round(n*100)/100).toString(); }

function since(iso){
  if(!iso) return null;
  var mins = Math.floor((Date.now() - new Date(iso).getTime())/60000);
  if (mins < 60) return mins + 'm ago';
  var h = Math.floor(mins/60), m = mins%60;
  if (h < 24) return h + 'h ' + (m?m+'m ':'') + 'ago';
  return Math.floor(h/24) + 'd ago';
}

function render(){
  var box = document.getElementById('cards');
  box.innerHTML = SUBS.map(function(s, i){
    var a = amounts[s.name] !== undefined ? amounts[s.name] : s.default;
    var sc = since(s.last);
    var tot = s.today ? fmt(s.today) + ' ' + s.unit + ' today' : 'none today';
    return '<div class="card ' + (s.kind==='taper'?'taper':'') + '">' +
      '<div class="top"><span class="nm">' + s.name + '</span>' +
      '<span class="since' + (sc?'':' none') + '">' + (sc || 'no record') + '</span></div>' +
      '<div class="ctl">' +
        '<button onclick="bump(' + i + ',-1)">-</button>' +
        '<div class="amt"><input type="text" inputmode="decimal" id="a' + i +
          '" value="' + fmt(a) + '" onfocus="this.select()" oninput="setAmt(' + i +
          ',this.value)"><span>' + s.unit + '</span></div>' +
        '<button onclick="bump(' + i + ',1)">+</button>' +
        '<button class="go" onclick="log(' + i + ')">log</button>' +
      '</div><div class="today">' + tot + '</div></div>';
  }).join('');
}

function setAmt(i, v){
  var n = parseFloat(v);
  if (!isNaN(n) && n >= 0) amounts[SUBS[i].name] = n;
}

function bump(i, dir){
  var s = SUBS[i];
  var a = amounts[s.name] !== undefined ? amounts[s.name] : s.default;
  a = Math.max(0, Math.round((a + dir*s.step)*1000)/1000);
  amounts[s.name] = a;
  render();
}

function post(body){
  var msg = document.getElementById('msg');
  msg.className='msg'; msg.textContent='saving...';
  return fetch('log', {method:'POST', headers:{'Content-Type':'application/json'},
                       body: JSON.stringify(body)})
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (d.error) throw new Error(d.error);
      msg.className='msg ok';
      msg.textContent = d.substance + ' ' + d.amount + ' ' + d.unit + ' at ' + d.time;
      load();
    })
    .catch(function(e){
      msg.className='msg err';
      msg.textContent='could not save. try again.';
    });
}

function log(i){
  var s = SUBS[i];
  var el = document.getElementById('a' + i);
  var a = el ? parseFloat(el.value) : NaN;
  if (isNaN(a) || a < 0)
    a = amounts[s.name] !== undefined ? amounts[s.name] : s.default;
  amounts[s.name] = a;
  post({substance:s.name, amount:a, unit:s.unit});
}

function freeLog(){
  var n = document.getElementById('fname').value.trim();
  var a = parseFloat(document.getElementById('famt').value);
  if(!n || isNaN(a)){
    var msg=document.getElementById('msg');
    msg.className='msg err'; msg.textContent='needs a name and a number.'; return;
  }
  post({substance:n, amount:a, unit:''}).then(function(){
    document.getElementById('fname').value='';
    document.getElementById('famt').value='';
  });
}

function load(){
  fetch('state').then(function(r){ return r.json(); }).then(function(d){
    SUBS = d.substances; render();
    var el = document.getElementById('today');
    el.innerHTML = d.today.length
      ? d.today.map(function(r){
          return '<div class="entry"><span>' + r.time + '</span><span><b>' +
            r.substance + '</b> ' + r.amount + ' ' + r.unit + '</span></div>';
        }).join('')
      : '<div class="entry"><span></span><span>nothing logged yet</span></div>';
  });
}

document.getElementById('when').textContent =
  new Date().toLocaleString(undefined,{weekday:'long', hour:'2-digit', minute:'2-digit'}).toLowerCase();
load();
</script></body></html>"""


def state():
    import sqlite3
    subs = [dict(s) for s in CONFIG.get("substances", [])]
    today = []
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
        conn.row_factory = sqlite3.Row

        for s in subs:
            r = conn.execute(
                "SELECT MAX(ts_utc) m FROM events WHERE kind='dose' "
                "AND json_extract(payload,'$.substance') = ?", (s["name"],)
            ).fetchone()
            s["last"] = r["m"] if r and r["m"] else None
            r = conn.execute(
                "SELECT SUM(json_extract(payload,'$.amount')) t FROM events "
                "WHERE kind='dose' AND json_extract(payload,'$.substance') = ? "
                "AND date(ts_utc,'localtime') = date('now','localtime')",
                (s["name"],)).fetchone()
            s["today"] = r["t"] or 0

        rows = conn.execute(
            "SELECT time(ts_utc,'localtime') t, payload FROM events "
            "WHERE kind='dose' AND date(ts_utc,'localtime') = date('now','localtime') "
            "ORDER BY ts_utc DESC").fetchall()
        conn.close()
        for r in rows:
            p = json.loads(r["payload"])
            today.append({"time": r["t"][:5], "substance": p.get("substance"),
                          "amount": p.get("amount"), "unit": p.get("unit") or ""})
    except Exception:
        pass
    return {"substances": subs, "today": today}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urlparse(self.path).path.rstrip("/") or "/"
        if p in ("/", "/index.html"):
            self._send(200, PAGE, "text/html")
        elif p.endswith("/state"):
            self._send(200, json.dumps(state()))
        elif p.endswith("/health"):
            self._send(200, '{"ok":true}')
        else:
            self._send(404, "[]")

    def do_POST(self):
        if not urlparse(self.path).path.rstrip("/").endswith("/log"):
            self._send(404, "[]")
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            b = json.loads(self.rfile.read(n) or b"{}")
            name = str(b.get("substance", "")).strip()[:80]
            amount = float(b.get("amount"))
            unit = str(b.get("unit", "")).strip()[:12]
        except Exception as e:
            self._send(400, json.dumps({"error": str(e)}))
            return
        if not name or amount < 0:
            self._send(400, json.dumps({"error": "need a name and a positive amount"}))
            return

        now = datetime.now(timezone.utc)
        payload = {"substance": name, "amount": amount, "unit": unit or None,
                   "note": (b.get("note") or "").strip()[:300] or None}
        try:
            with db.store(DB_PATH) as conn:
                db.insert_many(conn, [(
                    db.iso(now), SOURCE, "dose",
                    "%s:%s" % (now.strftime("%Y-%m-%dT%H:%M:%S"), name),
                    payload)])
        except Exception as e:
            self._send(500, json.dumps({"error": str(e)}))
            return

        local = now.astimezone()
        print("  %s  %s %s %s" % (local.strftime("%H:%M"), name, amount, unit))
        self._send(200, json.dumps({
            "ok": True, "time": local.strftime("%H:%M"),
            "substance": name, "amount": amount, "unit": unit}))


def main():
    global DB_PATH, CONFIG
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3018)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    ap.add_argument("--config",
                    default=str(Path(db.DEFAULT_DB).parent / "substances.json"))
    a = ap.parse_args()
    DB_PATH = a.db
    CONFIG = load_config(a.config)

    with db.store(a.db) as conn:
        n = conn.execute("SELECT COUNT(*) c FROM events WHERE kind='dose'"
                         ).fetchone()["c"]
    print("\n  doses on %s:%d  (%d logged so far)" % (a.host, a.port, n))
    print("  list: %s  (%d substances)" % (a.config, len(CONFIG.get("substances", []))))
    print("  expose with: tailscale serve --bg --https=443 "
          "--set-path=/dose http://localhost:%d\n" % a.port)
    try:
        ThreadingHTTPServer((a.host, a.port), H).serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped\n")


if __name__ == "__main__":
    main()
