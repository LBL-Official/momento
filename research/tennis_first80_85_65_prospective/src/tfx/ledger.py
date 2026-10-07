"""Ledger I/O: lists of row dicts <-> Parquet (zstd). Derived artifacts: regenerable from the raw tape at any time."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def _norm_col(vals: list):
    kinds = {type(v) for v in vals if v is not None}
    if not kinds:
        return pa.array([None] * len(vals), type=pa.string())
    if kinds <= {int, float}:
        return pa.array([None if v is None else float(v) for v in vals], type=pa.float64()) if float in kinds else \
            pa.array(vals, type=pa.int64())
    if kinds <= {bool}:
        return pa.array(vals, type=pa.bool_())
    if kinds <= {str}:
        return pa.array(vals, type=pa.string())
    return pa.array([None if v is None else (v if isinstance(v, str) else json.dumps(v, default=str, sort_keys=True))
                     for v in vals], type=pa.string())


def rows_to_table(rows: list[dict]) -> pa.Table:
    if not rows:
        return pa.table({"_empty": pa.array([], type=pa.string())})
    keys: list[str] = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    cols = {k: _norm_col([r.get(k) for r in rows]) for k in keys}
    return pa.table(cols)


def write_rows(rows: list[dict], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    pq.write_table(rows_to_table(rows), tmp, compression="zstd")
    with open(tmp, "rb") as fh:
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_rows(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    t = pq.read_table(p)
    if t.column_names == ["_empty"]:
        return []
    return t.to_pylist()
