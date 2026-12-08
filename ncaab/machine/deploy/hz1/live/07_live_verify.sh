#!/usr/bin/env bash
# Read-only verification. Exit 0 = healthy. Run any time; during games the polls/plays counters must keep climbing.
source "$(dirname "$0")/../common.sh"; rc=0
chk() { if eval "$2" >/dev/null 2>&1; then echo "OK   $1"; else echo "FAIL $1"; rc=1; fi; }
L=$DATA/live_obs
chk "poller unit active" "systemctl is-active --quiet momento-ncaab-live-poller"
chk "runtime unit active" "systemctl is-active --quiet momento-ncaab-machine-runtime"
chk "runtime has NCAAB_LIVE_OBS" "systemctl show momento-ncaab-machine-runtime -p Environment --value | grep -q NCAAB_LIVE_OBS"
chk "api has NCAAB_LIVE_OBS" "systemctl show momento-ncaab-machine-api -p Environment --value | grep -q NCAAB_LIVE_OBS"
echo "INFO poller memory $(systemctl show momento-ncaab-live-poller -p MemoryCurrent --value) bytes (max $(systemctl show momento-ncaab-live-poller -p MemoryMax --value)); live files: $(ls $L/*.jsonl 2>/dev/null | grep -vc polls)"
newest=$(ls -t $L/*.polls.jsonl 2>/dev/null | head -1)
if [ -n "$newest" ]; then age=$(( $(date +%s) - $(stat -c %Y "$newest") )); echo "INFO newest poll file $(basename $newest) written ${age}s ago"; fi
echo "INFO poller journal errors (10 min): $(journalctl -u momento-ncaab-live-poller --since '10 min ago' --no-pager 2>/dev/null | grep -ci 'failed\|traceback')"
chk "api /api/live" "curl -fsS --max-time 5 http://127.0.0.1:3111/api/live"
echo "INFO live games in the feed: $(curl -fsS --max-time 5 http://127.0.0.1:3111/api/live 2>/dev/null | $BASE/venv/bin/python -c 'import json,sys;d=json.load(sys.stdin);print({k:(v["game_state"],v["period"],v["display_clock"],v["age_s"]) for k,v in list(d["games"].items())[:6]})' 2>/dev/null)"
echo "Per game:  curl -s 127.0.0.1:3111/api/live/<espn gid> | python3 -m json.tool | head -60"
echo "Raw feed:  tail -3 $L/<gid>.polls.jsonl ; tail -2 $L/<gid>.jsonl"
exit $rc
