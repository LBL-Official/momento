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
        from roller.nba_rv_theory.store import EventStore
        store = EventStore(root, read_only=True)
        for gd in sorted(p for p in src.iterdir() if p.is_dir()):
            rows = list(store.iter_stream(day, gd.name if gd.name != "_global" else None, stream))
            if not rows:
                continue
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
