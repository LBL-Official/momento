#!/usr/bin/env bash
# Read-only verification of the live checkpoint hook. Exit 0 = healthy. Run any time; during games rows appear at halftime and at the first second-half media timeout.
source "$(dirname "$0")/../common.sh"; rc=0
chk() { if eval "$2" >/dev/null 2>&1; then echo "OK   $1"; else echo "FAIL $1"; rc=1; fi; }
PYP="env PYTHONPATH=$BASE/current:$BASE/current/ncaab/machine/backend:$BASE/current/ncaab/machine NCAAB_PREP=$DATA/checkpoint_inputs/prep NCAAB_SIM_PARAMS=$DATA/checkpoint_inputs/sim/params_dev NCAAB_MACHINE_DATA=$DATA/runtime $BASE/venv/bin/python"
chk "runtime unit active" "systemctl is-active --quiet momento-ncaab-machine-runtime"
chk "runtime has the checkpoint drop-in" "systemctl show momento-ncaab-machine-runtime -p Environment --value | grep -q NCAAB_CHECKPOINTS=1"
chk "artifacts load (selftest)" "$PYP -m lcommon.live_checkpoints selftest"
echo "INFO hook errors in the runtime journal (30 min): $(journalctl -u momento-ncaab-machine-runtime --since '30 min ago' --no-pager 2>/dev/null | grep -ci 'checkpoint hook error\|checkpoint hook not installed')"
echo "INFO chain + rows:"; $PYP -m lcommon.live_checkpoints show || rc=1
chk "api /api/live answers" "curl -fsS --max-time 5 http://127.0.0.1:3111/api/live"
echo "Per game:  curl -s 127.0.0.1:3111/api/live/<espn gid> | python3 -c 'import json,sys; d=json.load(sys.stdin)[\"checkpoints\"]; print(d[\"chain\"], {k:d[k].get(\"status\") for k in (\"halftime\",\"first_2h_media_timeout\")})'"
exit $rc
