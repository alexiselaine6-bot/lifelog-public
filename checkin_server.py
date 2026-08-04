"""
Check-in -> events

The manual layer. Two taps: energy, sensory load. Optional line of text.
Everything else in the lifelog is passive; this is the part no sensor can
infer, which makes it the most valuable data in the database.

    python3 checkin_server.py                # port 3017

Then expose it alongside the dashboard:

    tailscale serve --bg --https=443 --set-path=/in http://localhost:3017

and open https://<your-tailnet>/in/ on your phone. Add to home screen.

Design rules, deliberately:
  - Two taps to log. It saves the moment you pick the second value.
  - No streaks, no counters, no "you missed a day". Gaps are data, and the
    days you don't log are usually the interesting ones. Nothing here should
    make a missed day feel like a failure, because that's what kills these.
  - Scales are unlabelled at the extremes on purpose — you're comparing
    yourself to yourself, not to a clinical standard.

Writes kind='checkin' with {energy, sensory, note}.
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db  # noqa: E402

SOURCE = "checkin"
DB_PATH = None

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>check in</title><style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;padding:calc(env(safe-area-inset-top) + 28px) 20px 40px;
 background:#17131f;color:#e8e0f5;
 font:16px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
.wrap{max-width:520px;margin:0 auto}
h1{font-weight:300;font-size:30px;margin:0 0 4px;letter-spacing:-.02em}
.when{color:#8b7fa3;font-size:13px;margin-bottom:34px}
fieldset{border:0;margin:0 0 30px;padding:0}
legend{font-size:13px;color:#b9a5e3;letter-spacing:.12em;text-transform:uppercase;
 padding:0;margin-bottom:12px}
.row{display:grid;grid-template-columns:repeat(5,1fr);gap:9px}
button.v{appearance:none;background:#1e192a;border:1px solid #2c2540;color:#e8e0f5;
 border-radius:4px;height:62px;font:500 19px ui-monospace,monospace;cursor:pointer;
 transition:background .12s,border-color .12s,transform .06s}
button.v:active{transform:scale(.96)}
button.v[aria-pressed="true"]{background:#b9a5e3;border-color:#b9a5e3;color:#17131f}
fieldset.sensory button.v[aria-pressed="true"]{background:#7fd4c1;border-color:#7fd4c1}
.ends{display:flex;justify-content:space-between;color:#5d5470;font-size:11.5px;
 margin-top:8px;letter-spacing:.06em}
textarea{width:100%;background:#1e192a;border:1px solid #2c2540;color:#e8e0f5;
 border-radius:4px;padding:12px;font:15px/1.5 ui-monospace,monospace;resize:none;
 min-height:74px}
textarea:focus{outline:none;border-color:#b9a5e3}
.msg{margin-top:26px;padding:15px;border-radius:4px;background:#1e192a;
 border:1px solid #2c2540;font-size:14px;color:#8b7fa3;min-height:52px}
.msg.ok{color:#7fd4c1;border-color:#7fd4c1}
.msg.err{color:#e0a0a0;border-color:#6b4a4a}
.recent{margin-top:40px;border-top:1px solid #2c2540;padding-top:18px}
.recent h2{font-size:11.5px;color:#5d5470;letter-spacing:.14em;text-transform:uppercase;
 font-weight:400;margin:0 0 12px}
.entry{display:grid;grid-template-columns:88px 1fr;gap:12px;font-size:13px;
 padding:7px 0;border-bottom:1px solid #221d31;color:#8b7fa3}
.entry:last-child{border-bottom:0}
.entry b{color:#b9a5e3;font-weight:400}
.entry .s{color:#7fd4c1}
.note{color:#8b7fa3;font-size:12.5px}
</style></head><body><div class="wrap">

<h1>check in</h1>
<div class="when" id="when"></div>

<fieldset class="energy"><legend>energy</legend>
  <div class="row" id="energy"></div>
  <div class="ends"><span>empty</span><span>full</span></div>
</fieldset>

<fieldset class="sensory"><legend>sensory load</legend>
  <div class="row" id="sensory"></div>
  <div class="ends"><span>calm</span><span>too much</span></div>
</fieldset>

<fieldset><legend>anything else (optional)</legend>
  <textarea id="note" placeholder="one line, or nothing at all"></textarea>
</fieldset>

<div class="msg" id="msg">pick both and it saves on its own.</div>

<div class="recent"><h2>recently</h2><div id="recent"></div></div>

</div><script>
var state = {energy:null, sensory:null, saved:false};

function build(id){
  var box = document.getElementById(id);
  for (var i=1;i<=5;i++){
    var b = document.createElement('button');
    b.className='v'; b.type='button'; b.textContent=i;
    b.setAttribute('aria-pressed','false');
    b.setAttribute('aria-label', id+' '+i+' of 5');
    b.onclick = (function(v,which){ return function(){ pick(which, v); }; })(i,id);
    box.appendChild(b);
  }
}

function pick(which, v){
  state[which] = v;
  var box = document.getElementById(which);
  for (var i=0;i<box.children.length;i++)
    box.children[i].setAttribute('aria-pressed', (i+1)===v ? 'true':'false');
  if (state.energy && state.sensory && !state.saved) save();
}

function save(){
  state.saved = true;
  var msg = document.getElementById('msg');
  msg.className='msg'; msg.textContent='saving...';
  fetch('log', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({energy:state.energy, sensory:state.sensory,
                          note:document.getElementById('note').value})})
    .then(function(r){ return r.json(); })
    .then(function(d){
      msg.className='msg ok';
      msg.textContent='logged at '+d.time+'. close whenever.';
      load();
    })
    .catch(function(){
      msg.className='msg err';
      msg.textContent='could not save. still here when you retry.';
      state.saved=false;
    });
}

document.getElementById('note').addEventListener('blur', function(){
  if (state.saved && this.value) {
    state.saved = false; save();
  }
});

function load(){
  fetch('recent').then(function(r){ return r.json(); }).then(function(rows){
    var el = document.getElementById('recent');
    if (!rows.length){ el.innerHTML='<div class="entry">nothing yet</div>'; return; }
    el.innerHTML = rows.map(function(r){
      return '<div class="entry"><span>'+r.when+'</span><span>energy <b>'+r.energy+
        '</b>  sensory <span class="s">'+r.sensory+'</span>'+
        (r.note ? '<div class="note">'+r.note.replace(/</g,'&lt;')+'</div>' : '')+
        '</span></div>';
    }).join('');
  });
}

document.getElementById('when').textContent =
  new Date().toLocaleString(undefined,{weekday:'long', hour:'2-digit', minute:'2-digit'}).toLowerCase();
build('energy'); build('sensory'); load();
</script></body></html>"""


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
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html")
        elif path.endswith("/recent"):
            self._send(200, json.dumps(recent()))
        elif path.endswith("/health"):
            self._send(200, '{"ok":true}')
        else:
            self._send(404, "[]")

    def do_POST(self):
        if not urlparse(self.path).path.rstrip("/").endswith("/log"):
            self._send(404, "[]")
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            energy = int(body.get("energy"))
            sensory = int(body.get("sensory"))
        except Exception as e:
            self._send(400, json.dumps({"error": str(e)}))
            return
        if not (1 <= energy <= 5 and 1 <= sensory <= 5):
            self._send(400, json.dumps({"error": "out of range"}))
            return

        now = datetime.now(timezone.utc)
        note = (body.get("note") or "").strip()[:500]
        ext = now.strftime("%Y-%m-%dT%H:%M")
        payload = {"energy": energy, "sensory": sensory, "note": note or None}
        try:
            with db.store(DB_PATH) as conn:
                # Upsert rather than plain insert: adding a note after the taps,
                # or correcting a value within the same minute, should revise the
                # entry instead of being silently swallowed by dedupe.
                conn.execute(
                    "INSERT INTO events (ts_utc, source, kind, ext_id, payload) "
                    "VALUES (?,?,?,?,?) "
                    "ON CONFLICT(source, kind, ext_id) DO UPDATE SET "
                    "  payload=excluded.payload, ts_utc=excluded.ts_utc",
                    (db.iso(now), SOURCE, "checkin", ext,
                     json.dumps(payload, ensure_ascii=False)))
        except Exception as e:
            self._send(500, json.dumps({"error": str(e)}))
            return

        local = now.astimezone()
        print("  %s  energy %d  sensory %d  %s" % (
            local.strftime("%H:%M"), energy, sensory, note[:60]))
        self._send(200, json.dumps({"ok": True, "time": local.strftime("%H:%M")}))


def recent(limit=8):
    import sqlite3
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT ts_utc, payload, "
            "  strftime('%m/%d %H:%M', datetime(ts_utc,'localtime')) w "
            "FROM events WHERE kind='checkin' ORDER BY ts_utc DESC LIMIT ?",
            (limit,)).fetchall()
        conn.close()
    except Exception:
        return []
    out = []
    for r in rows:
        try:
            p = json.loads(r["payload"])
        except Exception:
            continue
        out.append({"when": r["w"], "energy": p.get("energy"),
                    "sensory": p.get("sensory"), "note": p.get("note") or ""})
    return out


def main():
    global DB_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3017)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    a = ap.parse_args()
    DB_PATH = a.db

    with db.store(a.db) as conn:
        n = conn.execute("SELECT COUNT(*) c FROM events WHERE kind='checkin'"
                         ).fetchone()["c"]
    print("\n  check-in on %s:%d  (%d entries so far)" % (a.host, a.port, n))
    print("  expose with: tailscale serve --bg --https=443 "
          "--set-path=/in http://localhost:%d\n" % a.port)
    try:
        ThreadingHTTPServer((a.host, a.port), H).serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped\n")


if __name__ == "__main__":
    main()
