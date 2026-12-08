#!/usr/bin/env bash
# Read-only. Exit 0 = healthy. Units + collector/overlay checks (ncaab.injuries.health) + API route.
source "$(dirname "$0")/common.sh"; rc=0
chk() { if eval "$2" >/dev/null 2>&1; then echo "OK   $1"; else echo "FAIL $1"; rc=1; fi; }
chk "collector unit active" "systemctl is-active --quiet momento-ncaab-injuries-collector"
chk "runtime drop-in installed" "test -f /etc/systemd/system/momento-ncaab-machine-runtime.service.d/injuries.conf"
sudo -u $USER_NAME env PYTHONPATH=$BASE/current NCAAB_INJURY_DB=$INJ_DB NCAAB_MACHINE_DATA=$DATA/runtime $BASE/venv/bin/python -m ncaab.injuries.health || rc=1
chk "api /api/injuries/health" "curl -fsS --max-time 5 http://127.0.0.1:3111/api/injuries/health"
echo "INFO collector memory: $(systemctl show momento-ncaab-injuries-collector -p MemoryCurrent --value) bytes (limit $(systemctl show momento-ncaab-injuries-collector -p MemoryMax --value))"
echo "INFO collector journal error lines (1 h): $(journalctl -u momento-ncaab-injuries-collector --since '1 hour ago' --no-pager 2>/dev/null | grep -ci 'error\|traceback' || true)"
exit $rc
