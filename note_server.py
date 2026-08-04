"""Notes -> events. Timestamped thoughts, inline with everything else."""
import argparse, json, sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
sys.path.insert(0, str(Path(__file__).resolve().parent))
import db

SOURCE = "journal"
DB_PATH = None

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>note</title><style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;padding:calc(env(safe-area-inset-top) + 26px) 18px 40px;
 background:#17131f;color:#e8e0f5;font:16px/1.5 ui-monospace,Menlo,monospace}
.wrap{max-width:560px;margin:0 auto}
h1{font-weight:300;font-size:30px;margin:0 0 4px;letter-spacing:-.02em}
.when{color:#8b7fa3;font-size:13px;margin-bottom:22px}
textarea{width:100%;background:#1e192a;border:1px solid #2c2540;color:#e8e0f5;
 border-radius:5px;padding:14px;font:16px/1.55 ui-monospace,monospace;resize:none;
 min-height:120px}
textarea:focus{outline:none;border-color:#b9a5e3}
.row{display:grid;grid-template-columns:1fr 96px;gap:10px;margin-top:12px}
button{appearance:none;height:48px;border-radius:4px;border:0;background:#b9a5e3;
 color:#17131f;font:500 15px ui-monospace,monospace;cursor:pointer}
button:active{transform:scale(.97)}
.msg{margin-top:18px;font-size:13px;color:#8b7fa3;min-height:20px}
.msg.ok{color:#7fd4c1}
h2{font-size:11.5px;color:#5d5470;letter-spacing:.14em;text-transform:uppercase;
 font-weight:400;margin:34px 0 12px}
.e{padding:11px 0;border-bottom:1px solid #221d31}
.e:last-child{border-bottom:0}
.e time{color:#b9a5e3;font-size:12px}
.e p{margin:5px 0 0;font-size:14px;color:#e8e0f5;white-space:pre-wrap;line-height:1.5}
</style></head><body><div class="wrap">
<h1>note</h1>
<div class="when" id="when"></div>
<textarea id="t" placeholder="whatever's on your mind" autofocus></textarea>
<div class="row"><div class="msg" id="msg"></div><button onclick="save()">save</button></div>
<h2>lately</h2><div id="recent"></div>
</div><script>
function save(){
  var t=document.getElementById('t'), msg=document.getElementById('msg');
  var v=t.value.trim(); if(!v) return;
  msg.className='msg'; msg.textContent='saving...';
  fetch('log',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({note:v})})
    .then(function(r){return r.json();})
    .then(function(d){msg.className='msg ok';msg.textContent='saved at '+d.time;
      t.value='';load();})
    .catch(function(){msg.className='msg';msg.textContent='could not save';});
}
function load(){
  fetch('recent').then(function(r){return r.json();}).then(function(rows){
    document.getElementById('recent').innerHTML = rows.length
      ? rows.map(function(r){return '<div class="e"><time>'+r.when+
          '</time><p>'+r.note.replace(/</g,'&lt;')+'</p></div>';}).join('')
      : '<div class="e"><p style="color:#5d5470">nothing yet</p></div>';
  });
}
document.getElementById('when').textContent =
  new Date().toLocaleString(undefined,{weekday:'long',hour:'2-digit',minute:'2-digit'}).toLowerCase();
load();
</script></body></html>"""

def recent(limit=15):
    import sqlite3
    try:
        c=sqlite3.connect("file:%s?mode=ro"%DB_PATH,uri=True);c.row_factory=sqlite3.Row
        rows=c.execute("SELECT payload, strftime('%m/%d %H:%M',datetime(ts_utc,'localtime')) w "
                       "FROM events WHERE kind='journal' ORDER BY ts_utc DESC LIMIT ?",
                       (limit,)).fetchall();c.close()
    except Exception: return []
    out=[]
    for r in rows:
        try: p=json.loads(r["payload"])
        except Exception: continue
        out.append({"when":r["w"],"note":p.get("note") or ""})
    return out

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def _s(self,code,body,ct="application/json"):
        if isinstance(body,str): body=body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type",ct+"; charset=utf-8")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store");self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        p=urlparse(self.path).path.rstrip("/") or "/"
        if p in ("/","/index.html"): self._s(200,PAGE,"text/html")
        elif p.endswith("/recent"): self._s(200,json.dumps(recent()))
        elif p.endswith("/health"): self._s(200,'{"ok":true}')
        else: self._s(404,"[]")
    def do_POST(self):
        if not urlparse(self.path).path.rstrip("/").endswith("/log"):
            self._s(404,"[]");return
        try:
            n=int(self.headers.get("Content-Length",0))
            b=json.loads(self.rfile.read(n) or b"{}")
            note=(b.get("note") or "").strip()[:2000]
        except Exception as e: self._s(400,json.dumps({"error":str(e)}));return
        if not note: self._s(400,json.dumps({"error":"empty"}));return
        now=datetime.now(timezone.utc)
        try:
            with db.store(DB_PATH) as conn:
                db.insert_many(conn,[(db.iso(now),SOURCE,"journal",
                    now.strftime("%Y-%m-%dT%H:%M:%S"),{"note":note})])
        except Exception as e: self._s(500,json.dumps({"error":str(e)}));return
        local=now.astimezone()
        print("  %s  %s"%(local.strftime("%H:%M"),note[:70]))
        self._s(200,json.dumps({"ok":True,"time":local.strftime("%H:%M")}))

def main():
    global DB_PATH
    ap=argparse.ArgumentParser()
    ap.add_argument("--port",type=int,default=3020)
    ap.add_argument("--host",default="127.0.0.1")
    ap.add_argument("--db",default=db.DEFAULT_DB)
    a=ap.parse_args();DB_PATH=a.db
    print("\n  notes on %s:%d\n"%(a.host,a.port))
    try: ThreadingHTTPServer((a.host,a.port),H).serve_forever()
    except KeyboardInterrupt: print("\n  stopped\n")

if __name__=="__main__": main()
