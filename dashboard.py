"""
lifelog -> dashboard.html

Reads the event store and writes one self-contained HTML file. No server, no
Docker, no JS libraries, no network. Regenerate whenever you want fresh
numbers:

    python3 dashboard.py
    python3 dashboard.py --open        # also print the Windows path to open it

Everything is computed in SQL and drawn as inline SVG, so the output is a
single file you can open, move, email, or drop into Homepage as an iframe.
"""

import argparse
import sqlite3
import sys
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import db  # noqa: E402
import dayfull as day  # noqa: E402

# aubergine base, lavender primary, seaglass accent — music reads lavender,
# everything else reads seaglass, so the strip encodes source and volume at once
INK = "#17131f"
PANEL = "#1e192a"
LINE = "#2c2540"
LAVENDER = "#b9a5e3"
SEAGLASS = "#7fd4c1"
TEXT = "#e8e0f5"
MUTED = "#8b7fa3"

STRIP_ROW = 5      # px per day
STRIP_CELL = 26    # px per hour column
CW = STRIP_CELL - 1
RH = STRIP_ROW - 1.2
BUCKETS = 5


# ---------------------------------------------------------------- data

def q(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()


def overview(conn):
    r = q(conn, "SELECT COUNT(*) n, MIN(ts_utc) a, MAX(ts_utc) b FROM events")[0]
    if not r["n"]:
        return None
    days = q(conn, "SELECT COUNT(DISTINCT date(ts_utc,'localtime')) d FROM events")[0]["d"]
    return {
        "total": r["n"],
        "first": r["a"][:10],
        "last": r["b"][:10],
        "days": days,
        "span": (datetime.fromisoformat(r["b"][:10]) - datetime.fromisoformat(r["a"][:10])).days + 1,
    }


def sources(conn):
    return q(conn, """
        SELECT source, COUNT(*) n, MIN(ts_utc) a, MAX(ts_utc) b
        FROM events GROUP BY source ORDER BY n DESC
    """)


def strip_data(conn):
    """One cell per (day, hour): total events and whether music dominated."""
    rows = q(conn, """
        SELECT date(ts_utc,'localtime') d,
               CAST(strftime('%H', datetime(ts_utc,'localtime')) AS INTEGER) h,
               COUNT(*) n,
               SUM(source='lastfm' OR source='spotify') music
        FROM events GROUP BY d, h
    """)
    return {(r["d"], r["h"]): (r["n"], r["music"]) for r in rows}


def weekly_music(conn):
    return q(conn, """
        SELECT strftime('%Y-%W', ts_utc) wk,
               MIN(date(ts_utc,'localtime')) start,
               COUNT(*) plays,
               COUNT(DISTINCT json_extract(payload,'$.track')) tracks,
               COUNT(DISTINCT json_extract(payload,'$.artist')) artists
        FROM events WHERE source IN ('lastfm','spotify')
        GROUP BY wk HAVING plays >= 20 ORDER BY wk
    """)


def hour_profile(conn):
    rows = q(conn, """
        SELECT CAST(strftime('%H', datetime(ts_utc,'localtime')) AS INTEGER) h,
               COUNT(*) n,
               COUNT(DISTINCT date(ts_utc,'localtime')) days
        FROM events GROUP BY h ORDER BY h
    """)
    return [(r["h"], r["n"] / max(r["days"], 1)) for r in rows]


def top_artists(conn, limit=12):
    return q(conn, """
        SELECT json_extract(payload,'$.artist') a, COUNT(*) n
        FROM events WHERE source IN ('lastfm','spotify')
          AND json_extract(payload,'$.artist') IS NOT NULL
        GROUP BY a ORDER BY n DESC LIMIT ?
    """, (limit,))


def top_hosts(conn, limit=12):
    return q(conn, """
        SELECT json_extract(payload,'$.host') h, COUNT(*) n
        FROM events WHERE kind='visit'
          AND json_extract(payload,'$.host') IS NOT NULL
          AND json_extract(payload,'$.host') != ''
        GROUP BY h ORDER BY n DESC LIMIT ?
    """, (limit,))


# ---------------------------------------------------------------- drawing

def bucket(n, scale):
    if n <= 0:
        return 0
    frac = min(n / scale, 1.0) ** 0.5
    return max(1, min(BUCKETS, round(frac * BUCKETS)))


def svg_strip(cells, first, last):
    """One row per day, 24 columns. Brightness is normalised within each day,
    so a quiet day still shows its own shape instead of vanishing next to a
    heavy browsing day. The dark band is sleep."""
    if not cells:
        return "<p class='empty'>No events yet.</p>"

    d0 = date.fromisoformat(first)
    d1 = date.fromisoformat(last)
    ndays = (d1 - d0).days + 1

    day_max = {}
    for (iso, _), (n, _) in cells.items():
        if n > day_max.get(iso, 0):
            day_max[iso] = n

    pad_l, pad_t = 62, 26
    grid_w = 24 * STRIP_CELL
    w = pad_l + grid_w + 14
    h = pad_t + ndays * STRIP_ROW + 16

    out = [f'<svg class="strip" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
           f'role="img" aria-label="Daily activity by hour of day">']

    for hr in range(0, 24, 6):
        x = pad_l + hr * STRIP_CELL
        out.append(f'<text class="ax" x="{x}" y="16">{hr:02d}</text>')
        out.append(f'<line class="vgrid" x1="{x - 1}" y1="{pad_t - 4}" '
                   f'x2="{x - 1}" y2="{pad_t + ndays * STRIP_ROW}"/>')
    out.append(f'<line class="vgrid" x1="{pad_l + grid_w}" y1="{pad_t - 4}" '
               f'x2="{pad_l + grid_w}" y2="{pad_t + ndays * STRIP_ROW}"/>')

    seen = set()
    for i in range(ndays):
        day = d0 + timedelta(days=i)
        y = pad_t + i * STRIP_ROW
        key = (day.year, day.month)
        if key not in seen:
            seen.add(key)
            jan = day.month == 1 or not seen - {key}
            label = day.strftime("%b").lower()
            if jan:
                label = day.strftime("%b %Y").lower()
            out.append(f'<text class="ax{" yr" if jan else ""}" x="6" y="{y + 5}">{label}</text>')
            out.append(f'<line class="rule{" yr" if jan else ""}" x1="{pad_l}" y1="{y}" '
                       f'x2="{pad_l + grid_w}" y2="{y}"/>')

        iso = day.isoformat()
        scale = max(day_max.get(iso, 0), 8)
        for hr in range(24):
            hit = cells.get((iso, hr))
            if not hit:
                continue
            n, music = hit
            b = bucket(n, scale)
            tone = "m" if music * 2 >= n else "w"
            x = pad_l + hr * STRIP_CELL
            out.append(f'<rect class="{tone}{b}" x="{x}" y="{y}" '
                       f'width="{CW}" height="{RH}"/>')

    out.append("</svg>")
    return "".join(out)


def svg_lines(rows):
    """Track and artist diversity per week."""
    if len(rows) < 3:
        return "<p class='empty'>Not enough weeks of music yet.</p>"

    w, h = 900, 240
    pad = {"l": 40, "r": 14, "t": 16, "b": 30}
    iw = w - pad["l"] - pad["r"]
    ih = h - pad["t"] - pad["b"]
    n = len(rows)

    def pt(i, v):
        x = pad["l"] + (iw * i / max(n - 1, 1))
        y = pad["t"] + ih * (1 - v)
        return f"{x:.1f},{y:.1f}"

    track = " ".join(pt(i, r["tracks"] / r["plays"]) for i, r in enumerate(rows))
    artist = " ".join(pt(i, r["artists"] / r["plays"]) for i, r in enumerate(rows))

    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" '
           f'aria-label="Weekly listening diversity">']
    for g in (0, 0.25, 0.5, 0.75, 1.0):
        y = pad["t"] + ih * (1 - g)
        out.append(f'<line class="grid" x1="{pad["l"]}" y1="{y:.1f}" x2="{w - pad["r"]}" y2="{y:.1f}"/>')
        out.append(f'<text class="ax" x="6" y="{y + 4:.1f}">{g:.2f}</text>')

    step = max(1, n // 8)
    for i in range(0, n, step):
        x = pad["l"] + (iw * i / max(n - 1, 1))
        lab = date.fromisoformat(rows[i]["start"]).strftime("%b %y").lower()
        out.append(f'<text class="ax mid" x="{x:.1f}" y="{h - 8}">{lab}</text>')

    out.append(f'<polyline class="ln lav" points="{track}"/>')
    out.append(f'<polyline class="ln sea" points="{artist}"/>')
    out.append("</svg>")
    return "".join(out)


def svg_hours(profile):
    if not profile:
        return ""
    w, h = 420, 150
    pad_b, pad_t = 24, 8
    top = max(v for _, v in profile) or 1
    bw = w / 24
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" '
           f'aria-label="Average events per hour of day">']
    for hr, v in profile:
        bh = (h - pad_b - pad_t) * (v / top)
        x = hr * bw
        y = h - pad_b - bh
        out.append(f'<rect class="bar" x="{x + 1.5:.1f}" y="{y:.1f}" '
                   f'width="{bw - 3:.1f}" height="{max(bh, 0.6):.1f}"/>')
        if hr % 6 == 0:
            out.append(f'<text class="ax mid" x="{x + bw / 2:.1f}" y="{h - 8}">{hr:02d}</text>')
    out.append("</svg>")
    return "".join(out)


def ranked(rows, key, label):
    if not rows:
        return "<p class='empty'>Nothing here yet.</p>"
    top = rows[0]["n"] or 1
    out = ['<ol class="rank">']
    for r in rows:
        pct = 100 * r["n"] / top
        name = escape(str(r[key] or "—"))
        out.append(
            f'<li><span class="rn">{name}</span>'
            f'<span class="rb"><i style="width:{pct:.1f}%"></i></span>'
            f'<span class="rv">{r["n"]:,}</span></li>'
        )
    out.append("</ol>")
    return "".join(out)


def today_section(conn, slot=30):
    """Today, as a timeline. Same shape as day.py, rendered into the page."""
    from datetime import date as _date
    d = _date.today()
    events = day.load(conn, d)
    if not events:
        return ""

    S = day.summarize(events, slot)
    parts, prev = [], None
    for k in sorted(S):
        body = day.lines_for(S[k], 9999)
        if not body:
            continue
        if prev is not None and (k - prev - 1) * slot >= 45:
            parts.append(f'<div class="tgap">{day.gap_label((k - prev - 1) * slot)} quiet</div>')
        prev = k
        inner = "".join(
            f'<div class="tln t-{kind}"><i>{day.G.get(kind, " ")}</i>{escape(t)}</div>'
            for kind, t in body)
        parts.append(f'<div class="tslot"><time>{(k*slot)//60:02d}:{(k*slot)%60:02d}</time>'
                     f'<div>{inner}</div></div>')

    return f"""<section>
  <h2>Today so far</h2>
  <p class="sub">{d.strftime('%A %-d %B')} — {len(events):,} events, every source merged
  in order. Quiet stretches over 45 minutes are collapsed.</p>
  <div class="panel today">{''.join(parts)}</div>
</section>"""


# ---------------------------------------------------------------- page

CSS = f"""
@import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,300;9..144,600&family=IBM+Plex+Mono:wght@400;500&display=swap');
*{{box-sizing:border-box}}
html{{background:{INK}}}
body{{margin:0;padding:38px 30px 70px;background:{INK};color:{TEXT};
  font:15px/1.6 "IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,monospace;
  -webkit-font-smoothing:antialiased}}
.wrap{{max-width:1120px;margin:0 auto}}
.eyebrow{{font-size:11px;letter-spacing:.22em;text-transform:uppercase;color:{MUTED};
  display:flex;justify-content:space-between;border-bottom:1px solid {LINE};padding-bottom:10px}}
h1{{font-family:Fraunces,Georgia,serif;font-weight:300;font-size:clamp(38px,7vw,70px);
  line-height:.98;margin:26px 0 0;letter-spacing:-.02em;font-variation-settings:'SOFT' 40,'WONK' 1}}
h1 em{{font-style:italic;font-weight:600;color:{LAVENDER}}}
.lede{{color:{MUTED};max-width:60ch;margin:16px 0 0;font-size:14px}}
.lede b{{color:{TEXT};font-weight:500}}
h2{{font-family:Fraunces,Georgia,serif;font-weight:600;font-size:22px;margin:0;
  letter-spacing:-.01em;font-variation-settings:'SOFT' 40}}
.sub{{color:{MUTED};font-size:12.5px;margin:5px 0 18px;max-width:62ch}}
section{{margin-top:52px}}
.panel{{background:{PANEL};border:1px solid {LINE};border-radius:3px;padding:22px 24px}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}
.scroll{{max-height:760px;overflow:auto;border:1px solid {LINE};border-radius:3px;
  background:{PANEL};padding:10px 4px}}
.scroll::-webkit-scrollbar{{width:9px}}
.scroll::-webkit-scrollbar-thumb{{background:{LINE};border-radius:9px}}
svg{{display:block;max-width:100%;height:auto}}
.m1{{fill:{LAVENDER};opacity:.3}} .m2{{fill:{LAVENDER};opacity:.48}}
.m3{{fill:{LAVENDER};opacity:.66}} .m4{{fill:{LAVENDER};opacity:.78}}
.m5{{fill:{LAVENDER};opacity:1}}
.w1{{fill:{SEAGLASS};opacity:.28}} .w2{{fill:{SEAGLASS};opacity:.46}}
.w3{{fill:{SEAGLASS};opacity:.64}} .w4{{fill:{SEAGLASS};opacity:.72}}
.w5{{fill:{SEAGLASS};opacity:.95}}
.ax{{fill:{MUTED};font:10px "IBM Plex Mono",monospace;letter-spacing:.05em}}
.mid{{text-anchor:middle}}
.rule{{stroke:{LINE};stroke-width:1}}
.rule.yr{{stroke:{MUTED};stroke-width:1}}
.vgrid{{stroke:{LINE};stroke-width:1;opacity:.55}}
.ax.yr{{fill:{TEXT}}}
.grid{{stroke:{LINE};stroke-width:1}}
.ln{{fill:none;stroke-width:1.6;stroke-linejoin:round;stroke-linecap:round}}
.lav{{stroke:{LAVENDER}}} .sea{{stroke:{SEAGLASS}}}
.bar{{fill:{LAVENDER};opacity:.72}}
.key{{display:flex;gap:20px;flex-wrap:wrap;font-size:11.5px;color:{MUTED};margin-top:14px}}
.key i{{display:inline-block;width:9px;height:9px;margin-right:7px;vertical-align:1px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th{{text-align:left;font-weight:500;color:{MUTED};font-size:10.5px;letter-spacing:.14em;
  text-transform:uppercase;padding:0 0 9px;border-bottom:1px solid {LINE}}}
td{{padding:9px 0;border-bottom:1px solid {LINE}}}
td.num{{text-align:right;color:{LAVENDER}}}
td.dim{{color:{MUTED};font-size:12px}}
.rank{{list-style:none;margin:0;padding:0;counter-reset:r}}
.rank li{{display:grid;grid-template-columns:1fr 90px 62px;align-items:center;gap:12px;
  padding:6px 0;font-size:13px;border-bottom:1px solid {LINE}}}
.rank li:last-child{{border-bottom:0}}
.rn{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.rb{{background:{LINE};height:3px;border-radius:2px}}
.rb i{{display:block;height:3px;border-radius:2px;background:{LAVENDER}}}
.rv{{text-align:right;color:{MUTED};font-size:12px}}
.today{{max-height:520px;overflow:auto}}
.today::-webkit-scrollbar{{width:9px}}
.today::-webkit-scrollbar-thumb{{background:{LINE};border-radius:9px}}
.tslot{{display:grid;grid-template-columns:58px 1fr;gap:12px;padding:7px 0;
  border-top:1px solid {LINE}}}
.tslot:first-child{{border-top:0}}
.tslot time{{color:{LAVENDER};font-size:12px}}
.tln{{display:flex;gap:9px;padding:1px 0;font-size:12.5px}}
.tln i{{font-style:normal;width:13px;flex:none;opacity:.85}}
.t-music{{color:{LAVENDER}}} .t-web{{color:{SEAGLASS}}} .t-app{{color:#d8c4a0}}
.t-note{{color:{SEAGLASS}}} .t-place{{color:#d8c4a0}}
.tgap{{color:#5d5470;font-size:11px;padding:9px 0 9px 70px;letter-spacing:.1em}}
.nav{{display:flex;gap:10px;margin:22px 0 0;flex-wrap:wrap}}
.nav a{{display:inline-block;padding:9px 16px;border:1px solid {LINE};
  border-radius:3px;color:{TEXT};text-decoration:none;font-size:13px;
  background:{PANEL};transition:border-color .15s,color .15s}}
.nav a:hover{{border-color:{LAVENDER};color:{LAVENDER}}}
.nav a.sea:hover{{border-color:{SEAGLASS};color:{SEAGLASS}}}
.nav a i{{font-style:normal;opacity:.75;margin-right:8px}}
#npBox{{display:none;align-items:center;gap:11px;margin:20px 0 0;padding:11px 15px;
  border:1px solid {LINE};border-radius:3px;background:{PANEL};max-width:520px}}
#npBox.on{{display:flex}}
#npDot{{width:7px;height:7px;border-radius:50%;background:{LAVENDER};flex:none;
  animation:npPulse 2s ease-in-out infinite}}
@keyframes npPulse{{0%,100%{{opacity:1}}50%{{opacity:.25}}}}
#npText{{font-size:13px;color:{TEXT};overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}}
#npText b{{color:{LAVENDER};font-weight:400}}
.search{{display:grid;grid-template-columns:1fr 88px;gap:9px;margin:22px 0 0;
  max-width:520px}}
.search input{{background:{PANEL};border:1px solid {LINE};color:{TEXT};
  border-radius:3px;padding:0 13px;height:42px;width:100%;
  font:14px "IBM Plex Mono",ui-monospace,monospace}}
.search input:focus{{outline:none;border-color:{LAVENDER}}}
.search button{{appearance:none;height:42px;border-radius:3px;border:0;
  background:{LAVENDER};color:{INK};cursor:pointer;
  font:500 13px "IBM Plex Mono",ui-monospace,monospace}}
.search button:active{{transform:scale(.97)}}
.empty{{color:{MUTED};font-size:13px;margin:0}}
footer{{margin-top:64px;padding-top:18px;border-top:1px solid {LINE};
  color:{MUTED};font-size:11.5px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}}
@media (max-width:820px){{.grid2{{grid-template-columns:1fr}}body{{padding:26px 16px 50px}}}}
@media (prefers-reduced-motion:no-preference){{
  section,h1,.lede{{animation:rise .5s ease both}}
  section:nth-of-type(2){{animation-delay:.05s}}
  section:nth-of-type(3){{animation-delay:.1s}}
  @keyframes rise{{from{{opacity:0;transform:translateY(8px)}}to{{opacity:1;transform:none}}}}
}}
"""


def build(conn):
    ov = overview(conn)
    if not ov:
        return "<!doctype html><meta charset=utf-8><body>Database is empty. Run an importer first."

    cells = strip_data(conn)
    weeks = weekly_music(conn)
    srcs = sources(conn)
    now = datetime.now().strftime("%d %b %Y, %H:%M").lower()
    coverage = 100 * ov["days"] / max(ov["span"], 1)

    src_rows = "".join(
        f"<tr><td>{escape(r['source'])}</td>"
        f"<td class='dim'>{r['a'][:10]} → {r['b'][:10]}</td>"
        f"<td class='num'>{r['n']:,}</td></tr>"
        for r in srcs
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>lifelog</title><style>{CSS}</style></head>
<body><div class="wrap">

<div class="eyebrow"><span>lifelog</span><span>generated {now}</span></div>

<h1>{ov['span']:,} days,<br><em>{ov['total']:,} moments</em></h1>
<p class="lede">Everything recorded between <b>{ov['first']}</b> and <b>{ov['last']}</b>,
drawn from music, browsing, and whatever else has been wired in. Some days are
missing — <b>{ov['days']:,}</b> of {ov['span']:,} have any record at all,
about <b>{coverage:.0f}%</b> coverage. The gaps are data too.</p>

<form class="search" method="get" action="https://your-server.example.com/browse/">
  <input name="q" placeholder="search everything you've ever done"
         autocapitalize="none" autocorrect="off">
  <button type="submit">find</button>
</form>

<div id="npBox"><span id="npDot"></span><span id="npText"></span></div>

<div class="nav">
  <a href="https://your-server.example.com/browse/"><i>&#9776;</i>browse days</a>
  <a href="https://your-server.example.com/note/"><i>&#10000;</i>note</a>
  <a href="https://your-server.example.com/in/"><i>&#10022;</i>check in</a>
  <a class="sea" href="https://your-server.example.com/dose/"><i>&#9677;</i>log a dose</a>
</div>

{today_section(conn)}

<section>
  <h2>Every hour you've been awake</h2>
  <p class="sub">One row per day, midnight on the left. Lavender means music, seaglass
  means everything else. Brightness is scaled within each day, so quiet days
  still show their shape. The dark channel is sleep — watch where it drifts.</p>
  <div class="scroll">{svg_strip(cells, ov['first'], ov['last'])}</div>
  <div class="key">
    <span><i style="background:{LAVENDER}"></i>mostly music</span>
    <span><i style="background:{SEAGLASS}"></i>mostly browsing</span>
    <span><i style="background:{LINE}"></i>nothing recorded</span>
  </div>
</section>

<section>
  <h2>How wide the music got</h2>
  <p class="sub">Unique tracks and unique artists as a share of total plays, by week.
  Both lines dropping together means you were looping. Only the artist line dropping
  means you went deep on one person, which is a different thing entirely.</p>
  <div class="panel">{svg_lines(weeks)}
    <div class="key">
      <span><i style="background:{LAVENDER}"></i>unique tracks / plays</span>
      <span><i style="background:{SEAGLASS}"></i>unique artists / plays</span>
    </div>
  </div>
</section>

<section class="grid2">
  <div>
    <h2>A day, averaged</h2>
    <p class="sub">Events per hour, divided by days of coverage.</p>
    <div class="panel">{svg_hours(hour_profile(conn))}</div>
  </div>
  <div>
    <h2>What's feeding this</h2>
    <p class="sub">Each source and how far back it reaches.</p>
    <div class="panel"><table>
      <tr><th>source</th><th>span</th><th style="text-align:right">events</th></tr>
      {src_rows}
    </table></div>
  </div>
</section>

<section class="grid2">
  <div>
    <h2>On repeat</h2>
    <p class="sub">Most-played artists across everything.</p>
    <div class="panel">{ranked(top_artists(conn), 'a', 'artist')}</div>
  </div>
  <div>
    <h2>Where you go</h2>
    <p class="sub">Most-visited hosts.</p>
    <div class="panel">{ranked(top_hosts(conn), 'h', 'host')}</div>
  </div>
</section>

<footer><span>{ov['total']:,} events · {len(srcs)} sources</span>
<span>regenerate with <b>python3 dashboard.py</b></span></footer>

<script>
(function(){{
  var U = "https://your-server.example.com/browse/nowplaying";
  function esc(x){{ return String(x||"").replace(/</g,"&lt;"); }}
  function tick(){{
    fetch(U, {{cache:"no-store"}})
      .then(function(r){{ return r.json(); }})
      .then(function(d){{
        var b = document.getElementById("npBox");
        var t = document.getElementById("npText");
        if (d && d.playing) {{
          t.innerHTML = "<b>" + esc(d.artist) + "</b> &middot; " + esc(d.track);
          b.className = "on";
        }} else {{ b.className = ""; }}
      }})
      .catch(function(){{ document.getElementById("npBox").className = ""; }});
  }}
  tick(); setInterval(tick, 30000);
}})();
</script>
</div></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=db.DEFAULT_DB)
    ap.add_argument("--out", default=str(Path(db.DEFAULT_DB).parent / "dashboard.html"))
    args = ap.parse_args()

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    html = build(conn)
    conn.close()

    out = Path(args.out)
    out.write_text(html, encoding="utf-8")
    size = out.stat().st_size / 1024
    print(f"  wrote {out}  ({size:,.0f} KB)")
    print(f"  open it:  explorer.exe \"$(wslpath -w {out})\"")


if __name__ == "__main__":
    main()
