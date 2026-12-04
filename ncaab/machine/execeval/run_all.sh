#!/bin/sh
# usage: run_all.sh EXEC_DIR MIN_DATE   (eval.duckdb is rebuilt from out/ when absent)
set -e
X=$1; MD=$2; P="uv run --python 3.12 --with duckdb --with pandas --with numpy python"
cd "$(dirname "$0")/.."
$P execeval/evaluate.py $X --min-date $MD --out primary
$P execeval/evaluate.py $X --min-date $MD --band 55 75 --out band55_75
$P execeval/evaluate.py $X --min-date $MD --end seen --out end_seen
for n in primary band55_75 end_seen; do $P execeval/summarize.py $X/contracts_$n.csv > $X/summary_$n.txt; done
