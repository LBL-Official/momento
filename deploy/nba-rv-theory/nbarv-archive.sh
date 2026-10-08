#!/bin/bash
# Host-side: archive COMPLETED store days (yesterday and older) to S3 as tar.gz, then gzip the day's
# JSONL files in place (content-preserving; the store readers accept .jsonl.gz). Nothing is deleted
# or rewritten; re-runs skip days already uploaded. The store grows ~5 GB/day uncompressed.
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
  # verify the upload size before compressing locally
  REMOTE=$(aws s3api head-object --bucket momento-paper-artifacts-895492487332 --key "nba-rv-theory/archive/$d.tgz" --region us-east-1 --query ContentLength --output text)
  LOCAL=$(stat -c %s "$T")
  rm -f "$T"
  [ "$REMOTE" = "$LOCAL" ] || { echo "upload size mismatch for $d; leaving uncompressed"; continue; }
  find "$STORE/$d" -name '*.jsonl' -exec gzip -9 {} +
  echo "$d" >> "$MARK"
  echo "archived $d"
done
# daily research report for the day just completed (the season aggregate runs on the research host from the S3 archive) (deterministic, read-only on the store); summary feeds the desk observer
# hard memory cap + low priority: the 2 GB host must never starve the live service (2026-10-08 OOM incident)
systemd-run --wait --quiet --unit "nbarv-report-$(date -u +%s)" --nice=19 --property=MemoryMax=600M \
  --setenv=PYTHONPATH=/opt/momento-nba-rv-theory/app --setenv=NBA_RV_CONFIG=/etc/momento/nba-rv-theory.json \
  /opt/momento-nba-rv-theory/venv/bin/python -m roller.nba_rv_theory report \
  --root "$STORE" --days "$(date -u -d yesterday +%F)" --out /var/lib/momento/nba-rv-theory/reports --label daily --summary-to /var/lib/momento/nba-rv-theory/report_summary.json \
  && echo "report written" || echo "report failed (memory cap or error); raw data untouched"
