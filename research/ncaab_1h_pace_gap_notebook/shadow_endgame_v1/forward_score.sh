#!/bin/bash
# daily: score new complete games (read-only; no orders). Usage: ./forward_score.sh
cd "$(dirname "$0")" && /Users/user/Desktop/Momento/graphento/backend/.venv/bin/python score.py
