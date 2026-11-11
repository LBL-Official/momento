#!/bin/bash
# FASTPUCK goal-shock: run every automated test, then the study over whatever has been recorded so far. All local.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
(cd "$REPO/divergence/nhl-h2" && cargo test --quiet)
python3 -I -m unittest discover -s "$HERE/tests" -q
python3 -I -m unittest discover -s "$REPO/divergence/nhl/tests" -q
python3 -I "$HERE/analyze.py"
