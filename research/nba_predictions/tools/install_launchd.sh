#!/bin/bash
# Install / update the NBA predictions launchd agents:
#   com.momento.predictions.daily  the daily scrape (sources + articles), grade, rebuild latest.json
#   com.momento.predictions.lines  the 5-minute line / volume poller (python -m nba_predictions.lines)
#
# launchd cannot read ~/Desktop (macOS privacy: the Auto Roller / BetOnline agents exit 126 for that reason),
# so the package is copied to ~/MomentoArchive/predictions/runtime and runs from there. Re-run this after any
# change to research/nba_predictions/nba_predictions to push the new code.
#
# Runs (Pacific): 07:00 11:00 14:30 15:45 18:00 capture the slate before tip (the latest pre-tip capture is the
# one graded); 23:55 picks up the finals and regrades. Each run scrapes today + tomorrow (ET).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HOME/MomentoArchive/predictions"
LABEL="com.momento.predictions.daily"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="${PY:-/opt/homebrew/bin/python3}"

mkdir -p "$ROOT/runtime" "$ROOT/data" "$ROOT/logs"
rsync -a --delete --exclude __pycache__ "$SRC/nba_predictions/" "$ROOT/runtime/nba_predictions/"
git -C "$SRC" rev-parse HEAD > "$ROOT/runtime/SOURCE_COMMIT" 2>/dev/null || true

cal() { printf '    <dict><key>Hour</key><integer>%d</integer><key>Minute</key><integer>%d</integer></dict>\n' "$1" "$2"; }
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>nba_predictions.run</string></array>
  <key>WorkingDirectory</key><string>$ROOT/runtime</string>
  <key>EnvironmentVariables</key>
  <dict><key>NBA_PREDICTIONS_DATA</key><string>$ROOT/data</string><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>StartCalendarInterval</key>
  <array>
$(cal 7 0; cal 11 0; cal 14 30; cal 15 45; cal 18 0; cal 23 55)
  </array>
  <key>StandardOutPath</key><string>$ROOT/logs/run.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/run.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
PL
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL -> $ROOT (code from $SRC)"
echo "run now:  launchctl kickstart gui/$(id -u)/$LABEL      log: $ROOT/logs/run.log"

# ---- the 5-minute line poller (launchd never overlaps runs of one job; a poll takes a few seconds)
LLABEL="com.momento.predictions.lines"
LPLIST="$HOME/Library/LaunchAgents/$LLABEL.plist"
cat > "$LPLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LLABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>nba_predictions.lines</string></array>
  <key>WorkingDirectory</key><string>$ROOT/runtime</string>
  <key>EnvironmentVariables</key>
  <dict><key>NBA_PREDICTIONS_DATA</key><string>$ROOT/data</string><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$ROOT/logs/lines.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/lines.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
PL
plutil -lint "$LPLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LLABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LPLIST"
echo "installed $LLABEL (every 300 s)   log: $ROOT/logs/lines.log"
