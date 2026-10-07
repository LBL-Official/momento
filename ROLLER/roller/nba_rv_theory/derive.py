"""Offline parquet projections of a store day (research host; needs pyarrow). Never run on the service."""

from __future__ import annotations

import json
from pathlib import Path

STREAMS = ("norm_market", "norm_state", "norm_external", "fair", "signals", "episodes", "shadow_orders", "shadow_fills",
           "positions", "exits", "counterfactual", "locks", "settlement", "rejects", "model", "prior")


def derive_day(root: str, day: str, out_dir: str) -> dict:
    import pyarrow as pa
    import pyarrow.json as pj
    import pyarrow.parquet as pq
    src = Path(root) / day
    out = Path(out_dir) / day
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    for stream in STREAMS:
        tables = []
        for gd in sorted(p for p in src.iterdir() if p.is_dir()):
            f = gd / f"{stream}.jsonl"
            if not f.exists() or f.stat().st_size == 0:
                continue
            try:
                t = pj.read_json(f)
            except Exception:  # noqa: BLE001 - heterogeneous rows: fall back to python
                rows = [json.loads(l) for l in open(f, encoding="utf-8") if l.strip()]
                t = pa.Table.from_pylist([{k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in r.items()} for r in rows])
            t = t.append_column("game_key", pa.array([gd.name] * t.num_rows))
            tables.append(t)
        if tables:
            try:
                table = pa.concat_tables(tables, promote_options="default")
            except Exception:  # noqa: BLE001
                table = pa.concat_tables([pa.Table.from_pylist(t.to_pylist()) for t in tables], promote_options="default")
            pq.write_table(table, out / f"{stream}.parquet")
            written[stream] = table.num_rows
    return {"day": day, "out": str(out), "rows": written}
