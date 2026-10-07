"""Deterministic Parquet writer, canonical content_hash and verifier."""

from __future__ import annotations

import hashlib
import random
import struct

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from momento_archive import parquet_io as P
from momento_archive import tables as TB


def diff_table(rows):
    cols = list(zip(*rows)) if rows else [[]] * 7
    names = TB.TABLES["candle_diff"].names
    return pa.Table.from_arrays(
        [pa.array(list(c), type=f.type) for c, f in zip(cols, TB.schema_of("candle_diff"))],
        schema=TB.schema_of("candle_diff"))


def reference_hash(table: pa.Table) -> str:
    """Straight per-row reference of the format documented in tables_v1.md (written independently)."""
    h = hashlib.sha256()
    rows = table.to_pylist()
    for row in rows:
        for f in table.schema:
            v = row[f.name]
            if v is None:
                h.update(b"\x01")
                continue
            h.update(b"\x00")
            if pa.types.is_int64(f.type):
                h.update(struct.pack("<q", v))
            elif pa.types.is_int32(f.type):
                h.update(struct.pack("<i", v))
            elif pa.types.is_boolean(f.type):
                h.update(b"\x01" if v else b"\x00")
            elif pa.types.is_string(f.type):
                b = v.encode("utf-8")
                h.update(struct.pack("<I", len(b)) + b)
            else:
                raise AssertionError(f.type)
    return h.hexdigest()


def test_content_hash_serialization_is_pinned_by_hand_computed_bytes():
    t = diff_table([("ab", 5, "f", "k", 7, None, None)])
    expected = (b"\x00" + struct.pack("<I", 2) + b"ab" + b"\x00" + struct.pack("<q", 5)
                + b"\x00" + struct.pack("<I", 1) + b"f" + b"\x00" + struct.pack("<I", 1) + b"k"
                + b"\x00" + struct.pack("<q", 7) + b"\x01" + b"\x01")
    assert P.content_hash(t) == hashlib.sha256(expected).hexdigest()
    assert P.content_hash(diff_table([])) == hashlib.sha256(b"").hexdigest()


def test_content_hash_covers_int32_bool_unicode_and_nulls_and_matches_reference():
    rng = random.Random(11)
    schema = TB.schema_of("deltas")
    n = 700
    cols = {
        "rec_idx": list(range(n)), "ticker": [rng.choice(["A", "B", "çñ→Ж", ""]) for _ in range(n)],
        "gen": [rng.randrange(0, 5) for _ in range(n)], "conn_gen": [rng.randrange(1, 4) for _ in range(n)],
        "sid": [rng.randrange(-1, 9) for _ in range(n)], "seq": [rng.randrange(0, 10**9) for _ in range(n)],
        "wall_ns": [10**18 + i for i in range(n)], "mono_ns": [i * 7 for i in range(n)],
        "incarnation": ["ab" * 16] * n, "seg_seq": [1] * n,
        "src_ts_ms": [rng.choice([None, 1, 2**40]) for _ in range(n)],
        "side": [rng.choice(["yes", "no", None]) for _ in range(n)],
        "price_e4": [rng.choice([None, 1, 9999]) for _ in range(n)],
        "delta_h": [rng.choice([None, -5, 12345]) for _ in range(n)],
        "price_raw": [rng.choice([None, "0.5000"]) for _ in range(n)],
        "delta_raw": [rng.choice([None, "-1.00"]) for _ in range(n)],
        "applied": [rng.random() < 0.5 for _ in range(n)],
        "reject_reason": [rng.choice([None, "DUPLICATE"]) for _ in range(n)],
        "trust": ["TRUSTED"] * n,
    }
    t = pa.table({f.name: pa.array(cols[f.name], type=f.type) for f in schema}, schema=schema)
    assert P.content_hash(t) == reference_hash(t)


def test_content_hash_is_independent_of_chunking_slicing_and_file_layout(tmp_path, monkeypatch):
    rows = [("T%03d" % (i % 7), i, "f", "MATCH", i * 3, None if i % 5 == 0 else i, i % 4) for i in range(5000)]
    t = diff_table(rows)
    h = P.content_hash(t)
    monkeypatch.setattr(P, "_HASH_CHUNK_ROWS", 37)
    assert P.content_hash(t) == h
    chunked = pa.Table.from_batches(t.to_batches(max_chunksize=123))
    assert P.content_hash(chunked) == h
    # different parquet layout (row groups, codec) of the same rows -> same logical hash
    path = tmp_path / "other.parquet"
    pq.write_table(t, path, row_group_size=999, compression="snappy")
    assert P.content_hash(pq.read_table(path)) == h


def test_unsupported_types_are_refused():
    with pytest.raises(TypeError):
        P.content_hash(pa.table({"x": pa.array([1.5])}))


def test_write_is_deterministic_and_verifies(tmp_path):
    rows = [("T", i, "f", "DIFF", i, i + 1, 1) for i in range(1000, 0, -1)]      # deliberately unsorted
    t = diff_table(rows)
    a = P.write_parquet(tmp_path / "a" / "candle_diff.parquet", t, "candle_diff")
    b = P.write_parquet(tmp_path / "b" / "candle_diff.parquet", t.slice(0), "candle_diff")
    assert a["sha256"] == b["sha256"] and a["content_hash"] == b["content_hash"]
    assert (tmp_path / "a" / "candle_diff.parquet").read_bytes() == (tmp_path / "b" / "candle_diff.parquet").read_bytes()
    back = P.read_parquet(tmp_path / "a" / "candle_diff.parquet")
    assert back.column("period_end_ts").to_pylist() == list(range(1, 1001))       # written in sort order
    assert a["content_hash"] == P.content_hash(back)
    v = P.verify_parquet(tmp_path / "a" / "candle_diff.parquet", "candle_diff",
                         expected_content_hash=a["content_hash"], expected_sha256=a["sha256"])
    assert v.ok and v.rows == 1000 and v.content_hash == a["content_hash"]
    assert not [p for p in (tmp_path / "a").iterdir() if ".tmp" in p.name]


def test_pinned_parquet_settings(tmp_path):
    n = 300_000
    names = TB.TABLES["candle_diff"].names
    t = pa.Table.from_arrays(
        [pa.array(["T"] * n), pa.array(range(n), type=pa.int64()), pa.array(["f"] * n), pa.array(["k"] * n),
         pa.array(range(n), type=pa.int64()), pa.array([None] * n, type=pa.int64()),
         pa.array([None] * n, type=pa.int64())], schema=TB.schema_of("candle_diff"))
    P.write_parquet(tmp_path / "t.parquet", t, "candle_diff")
    pf = pq.ParquetFile(tmp_path / "t.parquet")
    assert pf.metadata.num_row_groups == 3
    assert [pf.metadata.row_group(i).num_rows for i in range(3)] == [131072, 131072, 37856]
    assert pf.metadata.row_group(0).column(0).compression == "ZSTD"
    meta = pf.schema_arrow.metadata or {}
    assert b"pandas" not in meta
    assert pf.metadata.created_by.startswith("parquet-cpp-arrow")


def test_sort_key_tiebreak_is_stable_and_declared_key_is_used(tmp_path):
    rows = [("B", 2, "x", "k", 1, None, None), ("A", 3, "x", "k", 2, None, None), ("A", 1, "z", "k", 3, None, None),
            ("A", 1, "y", "k", 4, None, None)]
    P.write_parquet(tmp_path / "d.parquet", diff_table(rows), "candle_diff")
    got = P.read_parquet(tmp_path / "d.parquet").to_pylist()
    assert [(r["ticker"], r["period_end_ts"], r["field"]) for r in got] == [
        ("A", 1, "y"), ("A", 1, "z"), ("A", 3, "x"), ("B", 2, "x")]


def test_schema_mismatch_is_refused(tmp_path):
    bad = pa.table({"ticker": ["A"]})
    with pytest.raises(ValueError):
        P.write_parquet(tmp_path / "x.parquet", bad, "candle_diff")
    assert not (tmp_path / "x.parquet").exists()


def test_failed_write_leaves_neither_target_nor_temp_file(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(P.pq, "ParquetWriter", boom)
    with pytest.raises(RuntimeError):
        P.write_parquet(tmp_path / "x.parquet", diff_table([("A", 1, "f", "k", 1, None, None)]), "candle_diff")
    assert list(tmp_path.iterdir()) == []


def test_verifier_detects_tampering_swaps_and_missing_files(tmp_path):
    t = diff_table([("A", i, "f", "k", i, None, None) for i in range(50)])
    info = P.write_parquet(tmp_path / "d.parquet", t, "candle_diff")
    path = tmp_path / "d.parquet"
    assert P.verify_parquet(path, "candle_diff", expected_content_hash=info["content_hash"]).ok
    assert not P.verify_parquet(tmp_path / "nope.parquet", "candle_diff").ok
    # same logical schema, different rows: content hash differs even if the file is perfectly valid
    other = diff_table([("A", i, "f", "k", i + 1, None, None) for i in range(50)])
    P.write_parquet(tmp_path / "o.parquet", other, "candle_diff")
    v = P.verify_parquet(tmp_path / "o.parquet", "candle_diff", expected_content_hash=info["content_hash"])
    assert not v.ok and any("content_hash" in e for e in v.errors)
    # wrong declared table -> schema error
    assert not P.verify_parquet(path, "snapshots").ok
    # bit flip
    raw = bytearray(path.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    path.write_bytes(bytes(raw))
    v = P.verify_parquet(path, "candle_diff", expected_sha256=info["sha256"], expected_content_hash=info["content_hash"])
    assert not v.ok
    # unsorted file (written with plain pyarrow) is flagged
    unsorted = diff_table([("B", 1, "f", "k", 1, None, None), ("A", 1, "f", "k", 1, None, None)])
    pq.write_table(unsorted, tmp_path / "u.parquet")
    v = P.verify_parquet(tmp_path / "u.parquet", "candle_diff")
    assert not v.ok and any("sort" in e for e in v.errors)


def test_atomic_json_and_bytes(tmp_path):
    P.atomic_write_json(tmp_path / "x" / "m.json", {"b": 1, "a": [1, 2]})
    assert (tmp_path / "x" / "m.json").read_text() == '{\n  "a": [\n    1,\n    2\n  ],\n  "b": 1\n}\n'
    assert P.canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'
    assert [p.name for p in (tmp_path / "x").iterdir()] == ["m.json"]
