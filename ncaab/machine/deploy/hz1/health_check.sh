#!/usr/bin/env bash
# Health check (read-only). Exit 0 = healthy. Checks: units, snapshot freshness, runtime heartbeat (last supervisor cycle), API, memory, errors in the journal.
source "$(dirname "$0")/common.sh"; rc=0
chk() { if eval "$2" >/dev/null 2>&1; then echo "OK   $1"; else echo "FAIL $1"; rc=1; fi; }
chk "runtime unit active" "systemctl is-active --quiet momento-ncaab-machine-runtime"
chk "api unit active" "systemctl is-active --quiet momento-ncaab-machine-api"
chk "snapshot timer active" "systemctl is-active --quiet momento-ncaab-snapshot.timer"
chk "export timer active" "systemctl is-active --quiet momento-ncaab-site-export.timer"
chk "snapshot exists" "test -s $SNAP/db/ncaab_stryke.duckdb"
snap_age=$(( ( $(date +%s) - $(stat -c %Y $SNAP/db/snapshot.json 2>/dev/null || echo 0) ) / 3600 )); echo "INFO snapshot metadata age ${snap_age} h $(cat $SNAP/db/snapshot.json 2>/dev/null | cut -c1-200)"
chk "snapshot younger than 30 h" "test $snap_age -lt 30"
sq() { $BASE/venv/bin/python -c "import sqlite3,sys;c=sqlite3.connect('file:$DATA/runtime/supervisor.sqlite?mode=ro',uri=True);print('\n'.join(str(r[0]) for r in c.execute(sys.argv[1]).fetchall()))" "$1"; }
last=$(sq "select started_at from cycles order by started_at desc limit 1" 2>/dev/null || echo "")
echo "INFO last supervisor cycle: ${last:-none}"
[ -n "$last" ] && chk "supervisor cycle within 10 min" "test $(( $(date +%s) - $(date -d "$last" +%s) )) -lt 600" || { echo "FAIL no supervisor cycle yet"; rc=1; }
echo "INFO triggers: $(sq 'select status||"="||count(*) from triggers group by status' 2>/dev/null | tr '\n' ' ')"
chk "api /api/health" "curl -fsS --max-time 5 http://127.0.0.1:3111/api/health"
echo "INFO memory: $(systemctl show momento-ncaab-machine-runtime -p MemoryCurrent --value 2>/dev/null) bytes (limit $(systemctl show momento-ncaab-machine-runtime -p MemoryMax --value))"
errs=$(journalctl -u momento-ncaab-machine-runtime --since "1 hour ago" --no-pager 2>/dev/null | grep -ci 'traceback\|error' || true); echo "INFO runtime journal error lines (1 h): $errs"
echo "INFO other writers of $DATA/runtime (must be only the runtime unit): $(fuser $DATA/runtime/supervisor.sqlite 2>&1 | tr -s ' ' | cut -c1-80)"
exit $rc
