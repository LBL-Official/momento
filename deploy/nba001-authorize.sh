#!/usr/bin/env bash
# Write (or revoke) the NBA Bot 001 runtime authorization on the host. Operator SSM only.
#
#   nba001-authorize.sh write <armed:true|false> <expires_rfc3339> <authorized_by>
#   nba001-authorize.sh disarm      # kill switch: no new entries; open positions keep being managed
#   nba001-authorize.sh rearm       # remove the kill switch
#   nba001-authorize.sh revoke      # delete the file (everything back to shadow)
#
# The file binds to the hashes the RUNNING process reports (v1_control_room.json): authorizing a
# different binary/policy/config/contract later requires a new file. The bot re-reads it every tick.
set -euo pipefail
DIR=/etc/momento/nba-001
FILE=$DIR/authorization.json
STATE=/var/lib/momento/nba-001
case "${1:?command}" in
  write)
    ARMED="${2:?true|false}"; EXP="${3:?expires_at rfc3339}"; BY="${4:?authorized_by}"
    python3 - "$STATE/v1_control_room.json" "$FILE" "$ARMED" "$EXP" "$BY" <<'PY'
import json, sys, datetime
room, out, armed, exp, by = sys.argv[1:6]
r = json.load(open(room))
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
doc = {
  "schema": "nba001_authorization_v1",
  "binary_sha256": r["identity"]["binary_sha256"],
  "policy_hash": r["policy_hash"],
  "config_hash": r["config_hash"],
  "contract_sha256": json.load(open(sys.argv[1].replace("v1_control_room.json", "status.json")))["contract_sha256"],
  "runtime_authorized": True,
  "orchestra_authorized": True,
  "armed": armed == "true",
  "live_confirmation": "ENABLE_LIVE_TRADING",
  "authorized_by": by,
  "authorized_at": now,
  "expires_at": exp,
  "note": "small-account preseason canary",
}
json.dump(doc, open(out + ".tmp", "w"), indent=2)
PY
    chown root:momento "$FILE.tmp"; chmod 0640 "$FILE.tmp"; mv -f "$FILE.tmp" "$FILE"; cat "$FILE" ;;
  disarm) touch "$DIR/DISARM"; echo disarmed ;;
  rearm) rm -f "$DIR/DISARM"; echo rearmed ;;
  revoke) rm -f "$FILE"; echo revoked ;;
  *) echo "unknown command" >&2; exit 2 ;;
esac
