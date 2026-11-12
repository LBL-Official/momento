#!/bin/bash
# Install the local NHL stack as launchd agents: pinnodds NHL ingestor + the nhl-h2 Rust demo bot (all local, owner 2026-11-11).
#   deploy/launchd/nhl.sh [uninstall]     App copy: ~/MomentoArchive/apps/divergence_nhl (launchd cannot read ~/Desktop)
# ONE pinnodds ingestor per key: the hz-1 unit momento-divergence-ingest-nhl must stay stopped while this runs.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; APP="$HOME/MomentoArchive/apps/divergence_nhl"; DATA="$HOME/MomentoArchive/divergence/nhl"
L1=com.momento.divergence.nhl.ingest; L2=com.momento.divergence.nhl.bot
if [ "${1:-}" = uninstall ]; then for l in $L1 $L2; do launchctl bootout "gui/$(id -u)/$l" 2>/dev/null || true; rm -f "$HOME/Library/LaunchAgents/$l.plist"; done; exit 0; fi
mkdir -p "$APP/bin" "$DATA/logs" "$DATA/bot"
(cd "$HERE/nhl-h2" && cargo build --release --quiet)
for l in $L1 $L2; do launchctl bootout "gui/$(id -u)/$l" 2>/dev/null || true; done
sleep 3
cp "$HERE/nhl-h2/target/release/nhl-h2" "$APP/bin/nhl-h2"; cp "$HERE/backend/divergence/ingest.py" "$APP/ingest.py"
plist() { # label, log, env..., -- args...
  local label=$1 log=$2; shift 2; local envs=(); while [ "$1" != -- ]; do envs+=("$1"); shift; done; shift
  { echo '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict>'
    echo "<key>Label</key><string>$label</string><key>ProgramArguments</key><array>"; for a in "$@"; do echo "<string>$a</string>"; done
    echo "</array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>15</integer>"
    echo "<key>StandardOutPath</key><string>$log</string><key>StandardErrorPath</key><string>$log</string>"
    echo "<key>EnvironmentVariables</key><dict><key>HOME</key><string>$HOME</string><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>"
    for e in "${envs[@]}"; do echo "<key>${e%%=*}</key><string>${e#*=}</string>"; done; echo "</dict></dict></plist>"; } >"$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"; echo "installed $label"
}
plist $L1 "$DATA/logs/ingest.log" DIVERGENCE_DATA="$DATA/ingest" DIVERGENCE_SPORT_ID=4 'DIVERGENCE_LEAGUES=^NHL$' DIVERGENCE_FOLDER=pinnacle_hockey DIVERGENCE_LIVE_EVERY=0.5 -- "$(command -v python3)" -I "$APP/ingest.py"
# Kalshi market data over the production WebSocket (observation only, handshake signed with the archive's second key, no order commands exist in that path).
# SHADOW only (V1.1): demo orders stay disabled until the full order lifecycle is validated; opt in with NHL_DEMO_ORDERS=1. Parameters are frozen per experiment here.
plist $L2 "$DATA/logs/bot.log" NHL_DATA="$DATA" NHL_WS_ENV=prod NHL_WS_SECRET="$HOME/.kalshi/archiver-2.json" NHL_SHOCK_PP=0.05 NHL_MIN_DIV=0.02 NHL_NET_EDGE_C=2 NHL_BUFFER_C=1 NHL_QUOTE_POLICY=C NHL_EXIT_POLICY=GAIN_2C NHL_EXEC_LATENCY_MS=300 -- /usr/bin/caffeinate -i "$APP/bin/nhl-h2"
