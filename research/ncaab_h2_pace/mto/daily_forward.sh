#!/bin/bash
# Daily holdout job for the frozen NCAAB tests. Research only; places no orders.
#   PRIMARY16 (PROTOCOL_PRIMARY16.md) + media-timeout secondary (PROTOCOL_MTO.md): scored once at >= 300 usable games,
#     or on/after 2026-12-20 with >= 100.
#   CANCEL paper experiment (PROTOCOL_CANCEL.md): scored once at >= 120 post-registration signals, or on/after
#     2027-01-15 with >= 60; depth captured daily.
# Each morning: refresh archive inputs, build holdout panels, REPORT COVERAGE ONLY until a trigger fires.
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

if [ -f "$H/mto/PRIMARY16_SCORED.lock" ] && [ -f "$H/mto/CANCEL_SCORED.lock" ]; then log "all holdout tests already scored"; exit 0; fi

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
today=$(date +%F)
log "holdout window $START .. $last"

# 2. refresh our archive inputs
aws s3 sync --quiet "$S3/catalog/markets/" "$A/norm/catalog_markets/" --exclude "*.tmp*"
for t in espn_plays game_state; do aws s3 sync --quiet "$S3/normalized/$t/" "$A/norm/$t/"; done
cd "$H" && nice -n 10 uv run -q --with duckdb python extract.py --from "$START" --to "$next" >> "$A/mto/daily.log" 2>&1
cd "$REPO/research/kalshi_archive/python" && nice -n 10 uv run -q --python 3.14 --with pyarrow --with pandas \
  python ../../ncaab_h2_pace/meta.py --from "$START" --to "$last" >> "$A/mto/daily.log" 2>&1
cd "$H"

# 3a. PRIMARY16 + MTO secondary
if [ ! -f "$H/mto/PRIMARY16_SCORED.lock" ]; then
  $UV python mto/mto_panel.py --from "$START" --to "$last" --tag "c16_${START}_${last}" --anchor C16 >> "$A/mto/daily.log" 2>&1
  cov=$($UV python mto/primary16.py --coverage "$START" "$last" | tail -1); log "$cov"
  n=$(echo "$cov" | sed -n 's/.*: \([0-9]*\) games.*/\1/p')
  if [ "${n:-0}" -ge 300 ] || { [[ ! "$today" < "2026-12-20" ]] && [ "${n:-0}" -ge 100 ]; }; then
    log "PRIMARY16 trigger met (n=$n): scoring once"
    $UV python mto/primary16.py --score "$START" "$last" | tee -a "$A/mto/daily.log"
    $UV python mto/forward_score.py --from "$START" --to "$last" >> "$A/mto/daily.log" 2>&1
    mkdir -p "$DESK" && cp "$H/mto/PRIMARY16_HOLDOUT_${START}_${last}.md" "$H/mto/FORWARD_${START}_${last}.md" "$DESK/"
  else
    log "PRIMARY16 trigger not met (n=${n:-0}); no outcomes read"
  fi
fi

# 3b. CANCEL paper experiment (media-timeout panel; signals only after registration)
if [ ! -f "$H/mto/CANCEL_SCORED.lock" ]; then
  $UV python mto/mto_panel.py --from "$START" --to "$last" --tag "tvto_${START}_${last}" --anchor TVTO >> "$A/mto/daily.log" 2>&1
  cov=$($UV python mto/cancel_exp.py --coverage "$START" "$last" | tail -1); log "$cov"
  s=$(echo "$cov" | sed -n 's/.*baseline signals \([0-9]*\);.*/\1/p')
  if [ "${s:-0}" -ge 120 ] || { [[ ! "$today" < "2027-01-15" ]] && [ "${s:-0}" -ge 60 ]; }; then
    log "CANCEL trigger met (signals=$s): scoring once"
    $UV python mto/cancel_exp.py --score "$START" "$last" | tee -a "$A/mto/daily.log"
    mkdir -p "$DESK" && cp "$H/mto/CANCEL_HOLDOUT_${START}_${last}.md" "$DESK/"
  else
    log "CANCEL trigger not met (signals=${s:-0}); no outcomes read"
  fi
fi
