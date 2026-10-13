#!/bin/bash
# Install / update the NBA rotations agents (research only; reads public NBA / Kalshi data, places nothing).
#
# launchd cannot read ~/Desktop (macOS privacy), so the package is copied to ~/MomentoArchive/rotations/runtime
# and runs from there. Re-run after any change to research/nba_rotations/nba_rotations.
#
#   com.momento.rotations.live   every 30 s: exits at once unless a game on tonight's slate tips within 2 h or
#                                is in progress; then polls every 30 s (one instance, file lock) until all are final.
#   com.momento.rotations.daily  run by the shared supervisor (ops/launchd/momento_job.py job "rotations-daily":
#                                06:30 12:00 15:30 23:50 PT, catch-up after sleep / power-off, network wait, retries).
# The live poller needs no catch-up of its own: every poll rebuilds each live game from its full play-by-play, so a
# poll after a gap restores everything missed (the snapshot is marked reconstructed_after_gap_s).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HOME/MomentoArchive/rotations"
PY="${PY:-/opt/homebrew/bin/python3}"
mkdir -p "$ROOT/runtime" "$ROOT/data" "$ROOT/logs"
rsync -a --delete --exclude __pycache__ "$SRC/nba_rotations/" "$ROOT/runtime/nba_rotations/"
git -C "$SRC" rev-parse HEAD > "$ROOT/runtime/SOURCE_COMMIT" 2>/dev/null || true

plist() {  # label, args, schedule xml
  local label=$1 args=$2 sched=$3 p="$HOME/Library/LaunchAgents/$1.plist"
  cat > "$p" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>nba_rotations.run</string>$args</array>
  <key>WorkingDirectory</key><string>$ROOT/runtime</string>
  <key>EnvironmentVariables</key>
  <dict><key>NBA_ROTATIONS_DATA</key><string>$ROOT/data</string><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string></dict>
$sched
  <key>StandardOutPath</key><string>$ROOT/logs/${label##*.}.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/${label##*.}.log</string>
  <key>ProcessType</key><string>Background</string>
  <key>SoftResourceLimits</key><dict><key>NumberOfFiles</key><integer>8192</integer></dict>
  <key>HardResourceLimits</key><dict><key>NumberOfFiles</key><integer>8192</integer></dict>
</dict>
</plist>
PL
  plutil -lint "$p" >/dev/null
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$p"
  echo "installed $label"
}
cal() { printf '    <dict><key>Hour</key><integer>%d</integer><key>Minute</key><integer>%d</integer></dict>\n' "$1" "$2"; }
plist com.momento.rotations.live "<string>live</string>" "  <key>StartInterval</key><integer>30</integer>"
"$SRC/../../ops/launchd/install.sh" rotations-daily rotations-refresh   # scheduled jobs go through the shared supervisor
echo "code from $SRC -> $ROOT/runtime; logs $ROOT/logs; run now: launchctl kickstart gui/$(id -u)/com.momento.rotations.daily"
