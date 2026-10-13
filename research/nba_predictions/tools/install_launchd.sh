#!/bin/bash
# Install / update the NBA predictions launchd agents:
#   com.momento.predictions.daily  the daily scrape (sources + articles), grade, rebuild latest.json
#   com.momento.predictions.lines  the 30-second line / volume poller (python -m nba_predictions.lines)
#   com.momento.predictions.articles  every 30 min: new prediction articles + Action Network expert picks, parsed + graded
#
# launchd cannot read ~/Desktop (macOS privacy: the Auto Roller / BetOnline agents exit 126 for that reason),
# so the package is copied to ~/MomentoArchive/predictions/runtime and runs from there. Re-run this after any
# change to research/nba_predictions/nba_predictions to push the new code.
#
# Daily runs (Pacific): 07:00 11:00 14:30 15:45 18:00 capture the slate before tip (the latest pre-tip capture is
# the one graded); 23:55 picks up the finals and regrades. Each run scrapes today + tomorrow. Missed slots (sleep,
# power-off, no network) are caught up by the supervisor.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HOME/MomentoArchive/predictions"
LABEL="com.momento.predictions.daily"
PY="${PY:-/opt/homebrew/bin/python3}"

mkdir -p "$ROOT/runtime" "$ROOT/data" "$ROOT/logs"
rsync -a --delete --exclude __pycache__ "$SRC/nba_predictions/" "$ROOT/runtime/nba_predictions/"
git -C "$SRC" rev-parse HEAD > "$ROOT/runtime/SOURCE_COMMIT" 2>/dev/null || true

# the daily job runs under the shared supervisor (ops/launchd/momento_job.py): it catches up slots missed while
# the Mac slept, was off or offline. Its schedule lives in that file's JOBS["predictions-daily"].
"$SRC/../../ops/launchd/install.sh" predictions-daily
echo "installed $LABEL -> $ROOT (code from $SRC)"

# ---- the 30-second line poller (launchd never overlaps runs of one job; a poll takes ~2-4 s)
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
  <key>StartInterval</key><integer>30</integer>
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
echo "installed $LLABEL (every 30 s)   log: $ROOT/logs/lines.log"

# ---- prediction articles every 30 minutes (listings fresh, article pages cached 2 h; offline -> exits quietly)
ALABEL="com.momento.predictions.articles"
APLIST="$HOME/Library/LaunchAgents/$ALABEL.plist"
cat > "$APLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$ALABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>nba_predictions.run</string><string>--only</string><string>articles,actionnet.experts</string></array>
  <key>WorkingDirectory</key><string>$ROOT/runtime</string>
  <key>EnvironmentVariables</key>
  <dict><key>NBA_PREDICTIONS_DATA</key><string>$ROOT/data</string><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>StartInterval</key><integer>1800</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$ROOT/logs/articles.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/articles.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
PL
plutil -lint "$APLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$ALABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$APLIST"
echo "installed $ALABEL (every 30 min)   log: $ROOT/logs/articles.log"
