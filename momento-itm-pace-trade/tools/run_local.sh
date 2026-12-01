#!/usr/bin/env bash
# Local run of one hosted league process (spare ports): tools/run_local.sh nba 3762 | ncaab 3772
set -euo pipefail
cd "$(dirname "$0")/../desk"
ITM_LEAGUE="$1" ITM_PORT="$2" exec uv run --python 3.12 --with fastapi --with uvicorn --with httpx --with numpy --with pyarrow uvicorn app_itm:app --host 127.0.0.1 --port "$2" --log-level warning
