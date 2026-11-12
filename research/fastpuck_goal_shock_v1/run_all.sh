#!/bin/bash
# FASTPUCK V1.1: every automated test (Rust: rules, fees, policy, book, websocket sequencing, lifecycle, replay with latency injection; Python: analysis + terminal helpers),
# then the tick-level replay and the study over whatever has been recorded so far. All local; nothing here places an order.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
(cd "$REPO/divergence/nhl-h2" && cargo test --quiet)
python3 -I -m unittest discover -s "$HERE/tests" -q
python3 -I -m unittest discover -s "$REPO/divergence/nhl/tests" -q
mkdir -p "$HERE/out"
(cd "$REPO/divergence/nhl-h2" && cargo run --quiet --release -- replay --out "$HERE/out/replay_results.jsonl")
python3 -I "$HERE/analyze.py"
