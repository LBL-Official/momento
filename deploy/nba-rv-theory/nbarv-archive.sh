#!/bin/bash
# Host-side: archive COMPLETED store days (yesterday and older) to S3 as tar.gz. Raw files stay on
# the host untouched (nothing is deleted or rewritten); re-runs skip days already uploaded.
set -euo pipefail
STORE=/var/lib/momento/nba-rv-theory/store
BUCKET=s3://momento-paper-artifacts-895492487332/nba-rv-theory/archive
TODAY=$(date -u +%F)
MARK=/var/lib/momento/nba-rv-theory/archived_days
touch "$MARK"
for d in $(ls "$STORE" | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' | sort); do
  [ "$d" \< "$TODAY" ] || continue
  grep -qx "$d" "$MARK" && continue
  T=$(mktemp /tmp/nbarv-$d.XXXXXX.tgz)
  tar -czf "$T" -C "$STORE" "$d"
  aws s3 cp "$T" "$BUCKET/$d.tgz" --region us-east-1 --only-show-errors
  rm -f "$T"
  echo "$d" >> "$MARK"
  echo "archived $d"
done
