"""Pull the PORTFOLIO ledger trades (GET only, local read-only API) into data/raw/. Run first.
Run: ROLLER/.venv/bin/python research/first80_conditional_filters_v1/pull_ledger.py"""
import json, urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
base = "http://127.0.0.1:3401/api/v1/ledger?kind=trades&limit=500&offset="
rows, off = [], 0
while True:
    d = json.load(urllib.request.urlopen(base + str(off), timeout=30))
    rows += d["rows"]; off += len(d["rows"])
    if off >= d["total"] or not d["rows"]:
        break
ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
(HERE / "data/raw").mkdir(parents=True, exist_ok=True)
(HERE / f"data/raw/portfolio_trades_{ts}.json").write_text(json.dumps({"pulled": ts, "total": d["total"], "rows": rows}))
print(len(rows), "rows", ts)
