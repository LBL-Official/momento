#!/bin/bash
# Daily holdout job for the frozen NCAAB tests (PROTOCOL_PRIMARY16.md = primary, PROTOCOL_MTO.md = secondary).
# Research only; places no orders. Each morning: refresh archive inputs, build holdout panels, REPORT COVERAGE ONLY.
# Scores both tests ONCE, the first run with >= 300 usable primary games, or on/after 2026-12-20 with >= 100.
# One heavy step at a time, DuckDB capped inside each script. Log: ~/MomentoArchive/ncaab/h2pace/mto/daily.log
set -euo pipefail
REPO=/Users/user/Desktop/Momento
H=$REPO/research/ncaab_h2_pace
A=$HOME/MomentoArchive/ncaab/h2pace
S3=s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27
DESK=$HOME/Desktop/OverNOncaabbotdiscovery/next_test
START=2026-11-25
UV="nice -n 10 uv run -q --with duckdb --with pandas --with numpy --with pyarrow --with scipy --with scikit-learn --with tabulate"
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$A/mto/daily.log"; }

if [ -f "$H/mto/PRIMARY16_SCORED.lock" ]; then log "holdout already scored: $(cat "$H/mto/PRIMARY16_SCORED.lock")"; exit 0; fi

# 1. last complete schedule date: the archive must have ticker_updates hour >= 08 on the following UTC day
last=""
for d in $(aws s3 ls "$S3/normalized/ticker_updates/" | awk '{print $2}' | sed -n 's#date=\(.*\)/#\1#p' | sort); do
  h=$(aws s3 ls "$S3/normalized/ticker_updates/date=$d/" | awk '{print $2}' | sed -n 's#hour=\(..\)/#\1#p' | sort | tail -1)
  if [ -n "$h" ] && [ "$h" -ge 8 ]; then last=$(date -j -v-1d -f %F "$d" +%F); fi
done
if [ -z "$last" ] || [[ "$last" < "$START" ]]; then
  log "no complete holdout date yet (last complete schedule date: ${last:-none})"; exit 0
fi
next=$(date -j -v+1d -f %F "$last" +%F)
log "holdout window $START .. $last"

# 2. refresh our archive inputs
aws s3 sync --quiet "$S3/catalog/markets/" "$A/norm/catalog_markets/" --exclude "*.tmp*"
for t in espn_plays game_state; do aws s3 sync --quiet "$S3/normalized/$t/" "$A/norm/$t/"; done
cd "$H" && nice -n 10 uv run -q --with duckdb python extract.py --from "$START" --to "$next" >> "$A/mto/daily.log" 2>&1
cd "$REPO/research/kalshi_archive/python" && nice -n 10 uv run -q --python 3.14 --with pyarrow --with pandas \
  python ../../ncaab_h2_pace/meta.py --from "$START" --to "$last" >> "$A/mto/daily.log" 2>&1

# 3. holdout panels (labels are stored but not read here) + coverage count
cd "$H"
$UV python mto/mto_panel.py --from "$START" --to "$last" --tag "c16_${START}_${last}" --anchor C16 >> "$A/mto/daily.log" 2>&1
cov=$($UV python mto/primary16.py --coverage "$START" "$last" | tail -1)
log "$cov"
n=$(echo "$cov" | sed -n 's/.*: \([0-9]*\) games.*/\1/p')
today=$(date +%F)
if [ "${n:-0}" -ge 300 ] || { [[ ! "$today" < "2026-12-20" ]] && [ "${n:-0}" -ge 100 ]; }; then
  log "trigger met (n=$n, today=$today): scoring once"
  $UV python mto/primary16.py --score "$START" "$last" | tee -a "$A/mto/daily.log"
  $UV python mto/forward_score.py --from "$START" --to "$last" >> "$A/mto/daily.log" 2>&1
  mkdir -p "$DESK" && cp "$H/mto/PRIMARY16_HOLDOUT_${START}_${last}.md" "$H/mto/FORWARD_${START}_${last}.md" "$DESK/"
  log "scored; copied to $DESK"
else
  log "trigger not met (n=${n:-0}); no outcomes read"
fi
