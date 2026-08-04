# lifelog

Pulls the data you *already generate* — listening history, browser history,
location, notes, git activity — into one queryable SQLite file. No new habits
required. Every importer is standalone, appends to one table, and is safe to
re-run: dedupe is enforced by a unique index, not by you remembering.

<p>
  <img alt="Python" src="https://img.shields.io/badge/python-3.12+-blue.svg">
  <img alt="SQLite" src="https://img.shields.io/badge/store-SQLite-044a64.svg">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green.svg">
</p>

## the table

Everything lands in one place:

```sql
events(id, ts_utc, source, kind, ext_id, payload)
```

That's it. `payload` is JSON, queryable with SQLite's `json_extract`. Don't add
columns. When a query gets ugly enough that you actually want a typed table,
build a **view** over `events` instead — the raw layer never changes shape.

That one decision is the whole design. Five very different sources — scrobbles,
browser history, GPS, notes, git — all live in one continuous, queryable series
because none of them get their own schema. Dedupe by unique index means every
importer is safe to re-run and cheap to cron: pull the same history twice, get
the same table.

## layout

```
lifelog/
  db.py                  schema, connection, insert helpers, summary report
  importers/
    lastfm.py            full scrobble history via the Last.fm API
    browser.py           Chrome/Edge/Brave/Firefox history, auto-discovered
    takeout.py           Google Takeout: location, YouTube, search
    local.py             Obsidian vault, git commits, shell history
    spotify.py           Spotify extended streaming history
    activitywatch.py     ActivityWatch REST API (second-level activity)
```

Each importer is independent and emits rows in the shared shape. Adding a source
is writing one file — nothing else in the system needs to know it exists.

## setup

```bash
git clone https://github.com/alexiselaine6-bot/lifelog-public.git
cd lifelog-public
pip install ijson            # optional, streams huge exports like Records.json
cp .env.example .env         # then fill in your keys
```

`.env` next to `db.py`:

```
LASTFM_API_KEY=your_key
LASTFM_USER=your_username
```

Key from https://www.last.fm/api/account/create — no auth flow needed for
reading public scrobbles, just the key.

## run order

If you want Spotify data, **request it first** — Privacy Settings → Download your
data → Extended streaming history. It takes a few weeks to arrive. Ask today,
forget about it, deal with it later.

```bash
python -m importers.lastfm --full
python -m importers.browser --list          # see what it found
python -m importers.browser
python -m importers.takeout ~/Takeout
python -m importers.local --vault /path/to/vault \
                          --git ~/projects --shell
python db.py                                # summary of everything
```

After the first full pull, `lastfm.py` with no flags only fetches what's new,
so it's cheap enough to cron nightly.

## starter queries

Everything's one table, so cross-source questions are just SQL.

Scrobbles by hour of day, local time:

```sql
SELECT strftime('%H', datetime(ts_utc, 'localtime')) AS hour, COUNT(*) n
FROM events WHERE source='lastfm' GROUP BY hour ORDER BY hour;
```

Listening diversity per week — unique artists over total plays:

```sql
SELECT strftime('%Y-%W', ts_utc) week,
       COUNT(*) plays,
       COUNT(DISTINCT json_extract(payload,'$.artist')) artists,
       ROUND(COUNT(DISTINCT json_extract(payload,'$.artist')) * 1.0 / COUNT(*), 3) ratio
FROM events WHERE source='lastfm'
GROUP BY week ORDER BY week DESC LIMIT 30;
```

Days with no events at all — the gaps are data too:

```sql
WITH days AS (SELECT DISTINCT date(ts_utc,'localtime') d FROM events)
SELECT d, julianday(LEAD(d) OVER (ORDER BY d)) - julianday(d) - 1 AS gap_days
FROM days ORDER BY gap_days DESC LIMIT 20;
```

Everything that happened on one specific day, all sources interleaved:

```sql
SELECT time(ts_utc,'localtime') t, source, kind,
       COALESCE(json_extract(payload,'$.track'),
                json_extract(payload,'$.title'),
                json_extract(payload,'$.host'),
                json_extract(payload,'$.path'),
                json_extract(payload,'$.subject')) what
FROM events WHERE date(ts_utc,'localtime') = '2026-03-14'
ORDER BY ts_utc;
```

Into pandas:

```python
import sqlite3, json, pandas as pd
df = pd.read_sql("SELECT * FROM events", sqlite3.connect("lifelog.db"),
                 parse_dates=["ts_utc"])
df = df.join(pd.json_normalize(df.payload.map(json.loads)))
```

## notes

- **WSL:** Windows paths live under `/mnt/c/...`. The browser importer already
  scans `/mnt/c/Users/*/AppData/Local` on its own, so you shouldn't need to
  point it anywhere manually.
- Chrome locks its history file while running. The importer copies it first, so
  it works either way — you'll just miss the last few minutes if the browser's
  open. Not worth caring about.
- All credentials come from the environment. Your database and `.env` are
  gitignored and never leave the machine.

## where it's headed

- **ActivityWatch** as the backbone — it's the only source with second-level
  resolution on what you were actually doing, pulled from its REST API on
  `localhost:5600` into `events`.
- **OwnTracks → MQTT → subscriber** writing `kind='location'`, same shape the
  Takeout importer already produces, so old and new location data live in one
  continuous series rather than two disconnected exports.
- A thin **manual layer** for the things no API captures — a couple of taps a
  day, no more. Missing days are signal, not failure.

The point is never to add a source for its own sake. It's to keep everything in
one shape so the interesting queries stay one line of SQL instead of a join
across five schemas that don't agree on what a timestamp is.

## license

MIT




