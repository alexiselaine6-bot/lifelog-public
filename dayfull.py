"""One day, as a story."""
import argparse, json, sqlite3, sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from html import escape
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import db

BORING = {"", "localhost", "127.0.0.1", "newtab", "about:blank", "duckduckgo.com", "www.bing.com", "bing.com", "www.google.com", "google.com", "search.yahoo.com", "www.yahoo.com", "search.brave.com", "www.ecosia.org", "ecosia.org"}
G = {"music": "\u266a", "web": "\u2192", "app": "\u25aa", "note": "\u270e", "place": "\u2302", "check": "\u2726", "dose": "\u25cd", "journal": "\u2710"}
C = {"dim": "\033[38;5;103m", "lav": "\033[38;5;183m", "sea": "\033[38;5;115m",
     "warm": "\033[38;5;180m", "bold": "\033[1m", "off": "\033[0m"}

def parse_day(s):
    if not s or s == "today": return date.today()
    if s == "yesterday": return date.today() - timedelta(days=1)
    try: return date.fromisoformat(s)
    except ValueError: sys.exit("can't read that as a date: " + s)

def load(conn, d):
    rows = conn.execute("""SELECT source,kind,payload,
        CAST(strftime('%H',datetime(ts_utc,'localtime')) AS INTEGER) hh,
        CAST(strftime('%M',datetime(ts_utc,'localtime')) AS INTEGER) mm
        FROM events WHERE date(ts_utc,'localtime')=? ORDER BY ts_utc""",
        (d.isoformat(),)).fetchall()
    out = []
    for r in rows:
        try: p = json.loads(r["payload"])
        except Exception: p = {}
        out.append((r["hh"] * 60 + r["mm"], r["kind"], p))
    return out

def summarize(events, slot):
    S = defaultdict(lambda: {"artists": Counter(), "hosts": Counter(),
                             "apps": Counter(), "notes": [], "places": [],
                             "tracks": Counter(), "checks": [], "doses": [], "journal": []})
    for minute, kind, p in events:
        s = S[minute // slot]
        if kind in ("scrobble", "play"):
            if p.get("artist"): s["artists"][p["artist"]] += 1
            if p.get("track"):
                s["tracks"][(p.get("artist") or "?") + " - " + p["track"]] += 1
        elif kind == "visit":
            h = (p.get("host") or "").lower()
            if h not in BORING: s["hosts"][h] += 1
        elif kind == "window":
            a = (p.get("app") or "").replace(".exe", "")
            if a: s["apps"][a] += p.get("seconds") or 0
        elif kind == "note_modified":
            n = Path(p.get("path") or "").stem
            if n and n not in s["notes"]: s["notes"].append(n)
        elif kind == "journal":
            if p.get("note"): s["journal"].append(p["note"])
        elif kind == "dose":
            s["doses"].append("%s %s%s" % (p.get("substance"), p.get("amount"), p.get("unit") or ""))
        elif kind == "checkin":
            b = "energy %s / sensory %s" % (p.get("energy"), p.get("sensory"))
            if p.get("note"): b += "  -  " + p["note"]
            s["checks"].append(b)
        elif kind in ("location", "place_visit", "geofence"):
            l = p.get("name") or p.get("region") or (
                "%.3f,%.3f" % (p["lat"], p["lon"]) if p.get("lat") else None)
            if l and l not in s["places"]: s["places"].append(l)
    return S

def lines_for(s, width=9999):
    out = []
    for j in s.get("journal", []):
        out.append(("note", j))
    for d in s.get("doses", []):
        out.append(("dose", d))
    for c in s.get("checks", []):
        out.append(("check", c))
    if s["apps"]:
        out.append(("app", ", ".join(
            "%s %.0fm" % (a, m / 60) if m >= 60 else a
            for a, m in s["apps"].most_common(99))))
    if s["hosts"]:
        top = s["hosts"].most_common(99)
        t = ", ".join(h for h, _ in top)
        if len(s["hosts"]) > len(top): t += " +%d more" % (len(s["hosts"]) - len(top))
        out.append(("web", t))
    if s["tracks"]:
        for name, c in s["tracks"].most_common(99):
            label = name + (" x%d" % c if c > 1 else "")
            out.append(("music", label))
    elif s["artists"]:
        n = sum(s["artists"].values())
        t = ", ".join(a for a, _ in s["artists"].most_common(99))
        out.append(("music", "%s  (%d track%s)" % (t, n, "" if n == 1 else "s")))
    if s["notes"]:
        t = ", ".join(s["notes"][:99])
        if len(s["notes"]) > 3: t += " +%d" % (len(s["notes"]) - 3)
        out.append(("note", t))
    if s["places"]:
        out.append(("place", ", ".join(s["places"][:99])))
    return [(k, v[:width] + ("\u2026" if len(v) > width else "")) for k, v in out]

def gap_label(mins):
    h, m = divmod(mins, 60)
    return ("%dh %dm" % (h, m)) if h else ("%dm" % m)

def render_text(d, S, slot, events):
    print("\n  %s%s%s" % (C["bold"], d.strftime("%A %d %B %Y"), C["off"]))
    if not events:
        print("  %snothing recorded%s\n" % (C["dim"], C["off"])); return
    print("  %s%d events%s\n" % (C["dim"], len(events), C["off"]))
    prev = None
    for k in sorted(S):
        body = lines_for(S[k])
        if not body: continue
        if prev is not None and (k - prev - 1) * slot >= 45:
            print("  %s      :  %s quiet%s" % (C["dim"], gap_label((k - prev - 1) * slot), C["off"]))
        prev = k
        stamp = "%02d:%02d" % ((k * slot) // 60, (k * slot) % 60)
        for i, (kind, text) in enumerate(body):
            left = ("%s%s%s" % (C["lav"], stamp, C["off"])) if i == 0 else "     "
            col = {"music": C["lav"], "web": C["sea"], "app": C["warm"],
                   "note": C["sea"], "place": C["warm"], "dose": C["warm"], "check": C["bold"]}.get(kind, C["dim"])
            print("  %s  %s%s%s  %s" % (left, col, G.get(kind, " "), C["off"], text))
        print()

CSS = """*{box-sizing:border-box}body{margin:0;padding:40px 24px 70px;background:#17131f;
color:#e8e0f5;font:14px/1.65 ui-monospace,SFMono-Regular,Menlo,monospace}
.wrap{max-width:820px;margin:0 auto}h1{font-weight:300;font-size:clamp(28px,6vw,48px);
margin:0 0 6px;letter-spacing:-.02em}.count{color:#8b7fa3;font-size:12px;margin-bottom:32px}
.slot{display:grid;grid-template-columns:64px 1fr;gap:14px;padding:9px 0;border-top:1px solid #2c2540}
time{color:#b9a5e3;font-size:12.5px}.ln{display:flex;gap:10px;padding:1px 0}
.ln i{font-style:normal;width:14px;flex:none}.music{color:#b9a5e3}.web{color:#7fd4c1}
.app{color:#d8c4a0}.note{color:#7fd4c1}.place{color:#d8c4a0}
.gap{color:#5d5470;font-size:11.5px;padding:12px 0 12px 78px;letter-spacing:.1em}"""

def render_html(d, S, slot, events, out):
    parts, prev = [], None
    for k in sorted(S):
        body = lines_for(S[k], 120)
        if not body: continue
        if prev is not None and (k - prev - 1) * slot >= 45:
            parts.append('<div class="gap">%s quiet</div>' % gap_label((k - prev - 1) * slot))
        prev = k
        inner = "".join('<div class="ln %s"><i>%s</i>%s</div>' % (kind, G.get(kind, " "), escape(t))
                        for kind, t in body)
        parts.append('<div class="slot"><time>%02d:%02d</time><div>%s</div></div>'
                     % ((k * slot) // 60, (k * slot) % 60, inner))
    label = d.strftime("%A %d %B %Y")
    Path(out).write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title><style>%s</style></head><body><div class='wrap'>"
        "<h1>%s</h1><div class='count'>%d events recorded</div>%s</div></body></html>"
        % (label, CSS, label, len(events), "".join(parts) or "<div class='gap'>nothing recorded</div>"),
        encoding="utf-8")
    print("  wrote %s" % out)
    print('  open it:  explorer.exe "$(wslpath -w %s)"' % out)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("day", nargs="?", default="today")
    ap.add_argument("--slot", type=int, default=1)
    ap.add_argument("--html", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    a = ap.parse_args()
    if not sys.stdout.isatty():
        for k in C: C[k] = ""
    d = parse_day(a.day)
    conn = sqlite3.connect("file:%s?mode=ro" % a.db, uri=True)
    conn.row_factory = sqlite3.Row
    events = load(conn, d); conn.close()
    S = summarize(events, a.slot)
    if a.html:
        render_html(d, S, a.slot, events, a.out or str(Path(a.db).parent / ("day-%s.html" % d)))
    else:
        render_text(d, S, a.slot, events)

if __name__ == "__main__":
    main()
