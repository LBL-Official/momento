#!/bin/bash
# Install the imported "Pinnacle Divergence Terminal" website (backend + built frontend on :8000) and the REST->normalized adapter as launchd agents.
#   deploy/launchd/website.sh [uninstall]       App copy: ~/MomentoArchive/apps/divergence_terminal_website (from ~/Downloads/divergence_terminal_website)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; A="$HOME/MomentoArchive/apps"; APP="$A/divergence_terminal_website"; WS="$HOME/MomentoArchive/divergence/divterm_ws"
L1=com.momento.divergence.adapter; L2=com.momento.divergence.website; UV="$(command -v uv || echo "$HOME/Projects/kalshi-desk/.tools/uv/uv")"
if [ "${1:-}" = uninstall ]; then for l in $L1 $L2; do launchctl bootout "gui/$(id -u)/$l" 2>/dev/null || true; rm -f "$HOME/Library/LaunchAgents/$l.plist"; done; exit 0; fi
mkdir -p "$A/divergence/backend" "$WS" "$HOME/MomentoArchive/divergence/logs"
rsync -a --delete --exclude __pycache__ "$HERE/backend/divergence/" "$A/divergence/backend/divergence/"
plist() { # label, log, env..., -- args...
  local label=$1 log=$2; shift 2; local envs=(); while [ "$1" != -- ]; do envs+=("$1"); shift; done; shift
  { echo '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict>'
    echo "<key>Label</key><string>$label</string><key>ProgramArguments</key><array>"; for a in "$@"; do echo "<string>$a</string>"; done
    echo "</array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>15</integer>"
    echo "<key>StandardOutPath</key><string>$log</string><key>StandardErrorPath</key><string>$log</string>"
    echo "<key>EnvironmentVariables</key><dict><key>HOME</key><string>$HOME</string><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>"
    for e in "${envs[@]}"; do echo "<key>${e%%=*}</key><string>${e#*=}</string>"; done; echo "</dict></dict></plist>"; } >"$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true; launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"; echo "installed $label"
}
plist $L1 "$HOME/MomentoArchive/divergence/logs/adapter.log" DIVTERM_WS_DIR="$WS" -- "$(command -v python3)" "$A/divergence/backend/divergence/normalize.py"
plist $L2 "$APP/api.log" DIVTERM_MODES=replay,live DIVTERM_WS_DIR="$WS" -- "$UV" run --quiet --python 3.12 --with "numpy>=2.2" --with scipy --with pandas --with scikit-learn --with fastapi --with uvicorn --with pydantic --directory "$APP/backend" python -m uvicorn divterm.api:app --host 127.0.0.1 --port 8000
