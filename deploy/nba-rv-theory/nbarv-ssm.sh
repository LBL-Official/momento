#!/bin/bash
# Mac-side: run a shell script on the NBA RV Theory instance through SSM and print its output.
# Usage: nbarv-ssm.sh <instance-id> "<commands>"  [timeout_s]
set -euo pipefail
I="${1:?instance id}"; CMD="${2:?commands}"; T="${3:-600}"; R=us-east-1
P="$(mktemp)"
python3 - "$CMD" > "$P" <<'PY'
import json,sys; print(json.dumps({"commands":[sys.argv[1]]}))
PY
CID=$(aws ssm send-command --region $R --instance-ids "$I" --document-name AWS-RunShellScript --comment "nba-rv-theory" --parameters "file://$P" --timeout-seconds "$T" --query Command.CommandId --output text)
for _ in $(seq 1 $((T/3))); do
  sleep 3
  S=$(aws ssm get-command-invocation --region $R --command-id "$CID" --instance-id "$I" --query Status --output text 2>/dev/null || echo Pending)
  case "$S" in Success|Failed|Cancelled|TimedOut) break;; esac
done
aws ssm get-command-invocation --region $R --command-id "$CID" --instance-id "$I" --query '[Status,StandardOutputContent,StandardErrorContent]' --output text
rm -f "$P"
