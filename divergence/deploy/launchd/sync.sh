#!/bin/bash
# Install the hz-1 mirror (terminal reads the cloud ingestor through it). Uninstall: sync.sh uninstall
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; L=com.momento.divergence.sync; P="$HOME/Library/LaunchAgents/$L.plist"
[ "${1:-}" = uninstall ] && { launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true; rm -f "$P"; exit 0; }
D="$HOME/MomentoArchive/apps/divergence"; mkdir -p "$D" "$HOME/MomentoArchive/divergence/logs"; cp "$HERE/bin/divergence" "$D/divergence-launcher.sh"; chmod +x "$D/divergence-launcher.sh"
cat >"$P" <<X
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>$L</string>
<key>ProgramArguments</key><array><string>/bin/bash</string><string>$D/divergence-launcher.sh</string><string>sync</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>15</integer>
<key>StandardOutPath</key><string>$HOME/MomentoArchive/divergence/logs/sync.log</string><key>StandardErrorPath</key><string>$HOME/MomentoArchive/divergence/logs/sync.log</string></dict></plist>
X
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true; launchctl bootstrap "gui/$(id -u)" "$P"; echo installed $L
