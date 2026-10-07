#!/bin/bash
# Tests -> study (ledgers + reports) -> freeze verification. Deterministic; reads the archive root only.
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PY="${TFX_PYTHON:-$HERE/../../ROLLER/.venv/bin/python}"
ROOT="${MOMENTO_TENNIS_ROOT:-$HOME/MomentoArchive/tennis-2026-27}"
cd "$HERE"
OUT="$("$PY" -m pytest tests -q -p no:cacheprovider 2>&1)"; RC=$?
echo "$OUT" | tail -3
PASSED=$(echo "$OUT" | grep -Eo '[0-9]+ passed' | grep -Eo '[0-9]+' || echo 0)
FAILED=$(echo "$OUT" | grep -Eo '[0-9]+ failed' | grep -Eo '[0-9]+' || echo 0)
printf '{"passed": %s, "failed": %s, "exit": %s}\n' "${PASSED:-0}" "${FAILED:-0}" "$RC" > "$HERE/tests_summary.json"
if [ "$RC" -ne 0 ]; then echo "TESTS FAILED: not running the study"; exit 1; fi
PYTHONPATH="$HERE/src" "$PY" -m tfx.study --root "$ROOT" --out "$HERE"
PYTHONPATH="$HERE/src" "$PY" -m tfx.freeze verify --dir "$HERE"
