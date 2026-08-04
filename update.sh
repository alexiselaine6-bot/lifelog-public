#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$0")" || exit 1

DB="${LIFELOG_DB:-$HOME/lifelog/lifelog.db}"
LOG="$HOME/lifelog/update.log"
VAULT="/path/to/your/vault"
QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1

say() { [ "$QUIET" = 0 ] && echo "$@"; echo "$(date '+%F %T') $*" >> "$LOG"; }

say "-- update $(date '+%F %H:%M') --"

if [ -f .env ]; then
  say "last.fm"
  python3 -m importers.lastfm >>"$LOG" 2>&1 || say "  last.fm failed (see log)"
else
  say "last.fm skipped -- no .env"
fi

say "browsers"
timeout 600 python3 -m importers.browser >>"$LOG" 2>&1 || say "  browsers failed (see log)"

if [ -d "$VAULT" ]; then
  say "obsidian"
  timeout 300 python3 -m importers.local --vault "$VAULT" >>"$LOG" 2>&1 || say "  obsidian failed"
fi

# Pruning MUST run after every import: deleting a row doesn't stop the next
# import re-adding it, because dedupe only blocks rows that still exist.
say "pruning"
sqlite3 "$DB" <<'SQL' 2>>"$LOG"
-- Brave->Firefox history migration, 2026-04-06. ~5,900 rows written in 16
-- minutes carrying import timestamps, not real visit times.
DELETE FROM events
 WHERE kind='visit'
   AND ts_utc BETWEEN '2026-04-06T19:00:00Z' AND '2026-04-06T19:30:00Z';

-- TrackMeNot click-through was on until 2026-07-21. Browser history before
-- that date contains fabricated visits to real domains.
-- (TMN rule disabled: keeping pre-July visits. Timestamps are real even
-- where the domains are fabricated. Filter in queries instead.)
SQL

say "dashboard"
python3 dashboard.py >>"$LOG" 2>&1 || { say "  dashboard failed"; exit 1; }

TOTAL=$(sqlite3 "$DB" "SELECT COUNT(*) FROM events;")
say "done -- $TOTAL events"

# ---- auto-import dropped exports ------------------------------------------
DL="$HOME/Downloads"
SEEN="$HOME/lifelog/.imported"
touch "$SEEN"

import_once() {
  local key
  key="$(basename "$1")"
  if grep -Fxq "$key" "$SEEN"; then return; fi
  say "found $3: $key"
  if python3 -m "$2" "$1" >>"$LOG" 2>&1; then
    echo "$key" >> "$SEEN"
    say "  imported $key"
  else
    say "  FAILED on $key (see log)"
  fi
}

shopt -s nullglob nocaseglob
for f in "$DL"/*spotify*.zip "$DL"/my_spotify_data*.zip; do
  import_once "$f" importers.spotify "spotify export"
done
for f in "$DL"/takeout*.zip "$DL"/takeout*/ "$DL"/Takeout; do
  [ -e "$f" ] && import_once "$f" importers.takeout "google takeout"
done
shopt -u nullglob nocaseglob

cp ~/lifelog/dashboard.html ~/lifelog/public/index.html
# --- backup: consistent snapshot to the flash drive (D:) ---
# WAL-safe: .backup grabs a clean copy even mid-write (cp can tear it)
BACKUP_DEST="/mnt/d/lifelog-backup"
if mountpoint -q /mnt/d; then
    mkdir -p "$BACKUP_DEST"
    sqlite3 ~/lifelog/lifelog.db ".backup '$BACKUP_DEST/lifelog-$(date +%F).db'"
    # keep only the 7 newest snapshots, delete older ones
    ls -1t "$BACKUP_DEST"/lifelog-*.db 2>/dev/null | tail -n +8 | xargs -r rm --
    echo "backup: snapshot written to $BACKUP_DEST" >> ~/lifelog/update.log
else
    echo "backup: SKIPPED — D: not mounted" >> ~/lifelog/update.log
fi
