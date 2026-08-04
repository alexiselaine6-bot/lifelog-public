# lifelog — phase 0 harvester

Pulls the life data you *already have* into one SQLite file. No new habits
required. Every importer is standalone, appends to one table, and is safe to
re-run — dedupe is enforced by a unique index, not by you remembering.

```
lifelog/
  db.py                  schema, connection, insert helpers, summary report
  importers/
    lastfm.py            full scrobble history via the Last.fm API
    browser.py           Chrome/Edge/Brave/Firefox history, auto-discovered
    takeout.py           Google Takeout: location, YouTube, search
    local.py             Obsidian vault, git commits, shell history
```

## the table

```sql
events(id, ts_utc, source, kind, ext_id, payload)
```

That's it. `payload` is JSON, queryable with SQLite's `json_extract`. Don't
add columns yet. When a query gets ugly enough that you actually want a typed
table, build a view over `events` instead — the raw layer never changes.

## setup

```bash
mkdir -p ~/lifelog && cd ~/lifelog
export LIFELOG_DB=~/lifelog/lifelog.db     # or just use the default
pip install ijson                          # optional, streams huge Records.json
```

`.env` next to `db.py`:

```
LASTFM_API_KEY=your_key
LASTFM_USER=your_username
```

Key from https://www.last.fm/api/account/create — no auth flow needed for
reading public scrobbles, just the key.

## run order

**Right now, before anything else:** request your Spotify Extended Streaming
History (Privacy Settings → Download your data → Extended streaming history).
It takes a few weeks to arrive. Ask today, forget about it, deal with it later.

```bash
python -m importers.lastfm --full
python -m importers.browser --list          # see what it found
python -m importers.browser
python -m importers.takeout ~/Takeout
python -m importers.local --vault /path/to/vault \
                          --git ~/projects --shell
python db.py                                # summary of everything
```

From WSL, Windows paths live under `/mnt/c/...`. The browser importer already
scans `/mnt/c/Users/*/AppData/Local` on its own, so you shouldn't need to
point it anywhere manually.

Chrome locks its history file while running. The importer copies it first, so
it works either way — you'll just miss the last few minutes if the browser is
open. Not worth caring about.

After the first full pull, `lastfm.py` with no flags only fetches what's new,
so it's cheap enough to cron nightly.

## starter queries

Scrobbles by hour of day, local time:

```sql
SELECT strftime('%H', datetime(ts_utc, 'localtime')) AS hour, COUNT(*) n
FROM events WHERE source='lastfm' GROUP BY hour ORDER BY hour;
```

Listening diversity per week — this is the burnout lead indicator worth
watching. Unique artists collapsing while play count stays flat means you're
on repeat, and on-repeat usually shows up before you consciously notice a
crash coming:

```sql
SELECT strftime('%Y-%W', ts_utc) week,
       COUNT(*) plays,
       COUNT(DISTINCT json_extract(payload,'$.artist')) artists,
       ROUND(COUNT(DISTINCT json_extract(payload,'$.artist')) * 1.0 / COUNT(*), 3) ratio
FROM events WHERE source='lastfm'
GROUP BY week ORDER BY week DESC LIMIT 30;
```

Days with no events at all — the gaps are data:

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
import sqlite3, pandas as pd
df = pd.read_sql("SELECT * FROM events", sqlite3.connect("lifelog.db"),
                 parse_dates=["ts_utc"])
df = df.join(pd.json_normalize(df.payload.map(json.loads)))
```

## what's next (phase 1)

- ActivityWatch on Windows + browser extension, pulled from its REST API on
  `localhost:5600` into `events`. This becomes the backbone — it's the only
  source with second-level resolution on what you were actually doing.
- OwnTracks → Mosquitto in Docker → subscriber writing `kind='location'`,
  same shape the Takeout importer already produces, so old and new location
  data live in one continuous series.
- Manual layer: three taps, twice a day, max. Energy, sensory load, one
  optional line. Missing days are signal, not failure.

## the thing worth remembering

This builds a permanently searchable record of every bad week you have. That's
either a useful mirror or a self-surveillance machine, and the difference is
entirely whether you're querying it to find patterns or to grade yourself.
Decide which one you're building before there's six months in here.
