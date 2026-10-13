#!/bin/bash
# Install / update the NBA news feed daemon as a launchd agent (KeepAlive: it polls continuously).
#
# launchd cannot read ~/Desktop (macOS privacy), so the package is copied to ~/MomentoArchive/news/runtime and runs
# from there. The editable source / reporter list research/nba_news/sources.json is copied to
# ~/MomentoArchive/news/sources.json (the old copy is kept as sources.json.bak.<ts> when it differed); the runner
# hot-reloads that file, so a quick edit there takes effect without a restart. Re-run this after any code change.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$HOME/MomentoArchive/news"
LABEL="com.momento.news.feed"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="${PY:-/opt/homebrew/bin/python3}"

mkdir -p "$ROOT/runtime" "$ROOT/data" "$ROOT/logs"
rsync -a --delete --exclude __pycache__ "$SRC/nba_news/" "$ROOT/runtime/nba_news/"
if [ -f "$ROOT/sources.json" ] && ! cmp -s "$SRC/sources.json" "$ROOT/sources.json"; then
  cp "$ROOT/sources.json" "$ROOT/sources.json.bak.$(date +%s)"
fi
cp "$SRC/sources.json" "$ROOT/sources.json"
git -C "$SRC" rev-parse HEAD > "$ROOT/runtime/SOURCE_COMMIT" 2>/dev/null || true

cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>-m</string><string>nba_news.run</string></array>
  <key>WorkingDirectory</key><string>$ROOT/runtime</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>NBA_NEWS_DATA</key><string>$ROOT/data</string>
    <key>NBA_NEWS_CONFIG</key><string>$ROOT/sources.json</string>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$ROOT/logs/run.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/run.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
PL
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
for _ in $(seq 20); do launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break; sleep 0.5; done   # bootout is async
launchctl bootstrap "gui/$(id -u)" "$PLIST" || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$PLIST"; }
echo "installed $LABEL -> $ROOT (code from $SRC)"
echo "status:  PYTHONPATH=$ROOT/runtime NBA_NEWS_DATA=$ROOT/data $PY -m nba_news.run --status      log: $ROOT/logs/run.log"
