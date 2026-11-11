#!/bin/bash
# Install the pinnodds ingestor as a launchd agent (24/7, KeepAlive). Copies the code out of ~/Desktop (launchd cannot read it).
# Run ONE ingestor per key: a second SSE client evicts the first. Uninstall: deploy/launchd/install.sh uninstall
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LABEL=com.momento.divergence.ingest
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DEST="$HOME/MomentoArchive/apps/divergence"
PY="$(command -v python3)"
if [ "${1:-}" = uninstall ]; then launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true; rm -f "$PLIST"; echo removed; exit 0; fi
[ -f "$HOME/.momento/pinnodds.env" ] || { echo "missing ~/.momento/pinnodds.env"; exit 1; }
mkdir -p "$DEST" "$HOME/MomentoArchive/divergence/run" "$HOME/MomentoArchive/divergence/logs"
cp "$HERE/backend/divergence/ingest.py" "$DEST/ingest.py"
cat >"$PLIST" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>ProgramArguments</key><array><string>$PY</string><string>-I</string><string>$DEST/ingest.py</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>15</integer>
<key>StandardOutPath</key><string>$HOME/MomentoArchive/divergence/logs/ingest.log</string>
<key>StandardErrorPath</key><string>$HOME/MomentoArchive/divergence/logs/ingest.log</string>
<key>EnvironmentVariables</key><dict><key>HOME</key><string>$HOME</string></dict>
</dict></plist>
P
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL (python $PY)"
