#!/usr/bin/env bash
# Read-only verification of the runtime stall fix. Exit 0 = healthy.
source "$(dirname "$0")/../common.sh"; rc=0
chk() { if eval "$2" >/dev/null 2>&1; then echo "OK   $1"; else echo "FAIL $1"; rc=1; fi; }
chk "runtime unit active" "systemctl is-active --quiet momento-ncaab-machine-runtime"
chk "runtime has WatchdogSec" "test \"\$(systemctl show momento-ncaab-machine-runtime -p WatchdogUSec --value)\" != 0 -a -n \"\$(systemctl show momento-ncaab-machine-runtime -p WatchdogUSec --value)\""
chk "api /api/health answers < 2 s" "curl -fsS --max-time 2 http://127.0.0.1:3111/api/health"
H=$(curl -fsS --max-time 2 http://127.0.0.1:3111/api/health 2>/dev/null || echo '{}')
echo "INFO health: $H" | cut -c1-400
chk "runtime loop not stale" "echo '$H' | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get(\"stale\") is False else 1)'"
echo "INFO runtime MemoryCurrent: $(systemctl show momento-ncaab-machine-runtime -p MemoryCurrent --value) (high $(systemctl show momento-ncaab-machine-runtime -p MemoryHigh --value))"
echo "INFO last live cycle lines:"; journalctl -u momento-ncaab-machine-runtime --since '10 min ago' --no-pager 2>/dev/null | grep 'live cycle=' | tail -3 | cut -c1-300
echo "INFO files in live_obs: $(ls $DATA/live_obs 2>/dev/null | wc -l), finished archive: $(ls $DATA/live_obs_finished 2>/dev/null | wc -l)"
exit $rc
