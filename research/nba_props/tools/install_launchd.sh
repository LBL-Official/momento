#!/bin/bash
# Install / update the NBA props poller as a launchd daemon (KeepAlive; boards polled every 30 s).
#
# launchd cannot read ~/Desktop (macOS privacy), so the package -- and research/nba_predictions, whose team
# aliases and grading functions it reuses -- are copied to ~/MomentoArchive/props/runtime and run from there.
# Re-run this after any change to research/nba_props/nba_props (or nba_predictions) to push the new code.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
PRED="$(cd "$SRC/../nba_predictions" && pwd)"
ROOT="$HOME/MomentoArchive/props"
LABEL="com.momento.props.poll"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="${PY:-/opt/homebrew/bin/python3}"

mkdir -p "$ROOT/runtime" "$ROOT/data" "$ROOT/logs"
rsync -a --delete --exclude __pycache__ "$SRC/nba_props/" "$ROOT/runtime/nba_props/"
rsync -a --delete --exclude __pycache__ "$PRED/nba_predictions/" "$ROOT/runtime/nba_predictions/"
git -C "$SRC" rev-parse HEAD > "$ROOT/runtime/SOURCE_COMMIT" 2>/dev/null || true

cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>nba_props.run</string><string>--loop</string></array>
  <key>WorkingDirectory</key><string>$ROOT/runtime</string>
  <key>EnvironmentVariables</key>
  <dict><key>NBA_PROPS_DATA</key><string>$ROOT/data</string><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>KeepAlive</key><true/>
  <key>RunAtLoad</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>SoftResourceLimits</key><dict><key>NumberOfFiles</key><integer>4096</integer></dict>
  <key>HardResourceLimits</key><dict><key>NumberOfFiles</key><integer>8192</integer></dict>
  <key>StandardOutPath</key><string>$ROOT/logs/run.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/run.log</string>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
</dict>
</plist>
PL
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
for _ in $(seq 1 40); do   # bootout is asynchronous: the old daemon must be gone before bootstrap
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
  sleep 0.5
done
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL -> $ROOT (code from $SRC)"
echo "restart:  launchctl kickstart -k gui/$(id -u)/$LABEL      log: $ROOT/logs/run.log"
