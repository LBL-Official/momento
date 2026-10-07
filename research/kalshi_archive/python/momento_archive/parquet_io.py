"""Deterministic Parquet writer, canonical ``content_hash`` and verifier. See schemas/tables_v1.md.

Determinism contract
--------------------
* ``content_hash`` depends only on the logical rows (in the table's declared sort order), never on
  file bytes, pyarrow version or ``created_by``. Row-major, columns in schema order. Each value is a
  1-byte null flag (``0x00`` present, ``0x01`` NULL) followed, only when present, by a fixed-width
  little-endian integer (width of the Arrow integer type), a single byte for bool, or
  ``u32 length`` + UTF-8 bytes for strings.
* The Parquet writer is pinned: zstd level 3, row group size 131072, dictionary encoding, schema
  without pandas metadata, sorted by the declared sort key (stable tie break), temp file + fsync +
  atomic rename + directory fsync. Two runs with the same pyarrow version produce identical files;
  across pyarrow versions only ``content_hash`` is guaranteed stable.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from momento_archive import tables as TB

ROW_GROUP_SIZE = 131072
ZSTD_LEVEL = 3
_HASH_CHUNK_ROWS = 32768

_INT_FMT = {
    pa.int8(): "b", pa.int16(): "h", pa.int32(): "i", pa.int64(): "q",
    pa.uint8(): "B", pa.uint16(): "H", pa.uint32(): "I", pa.uint64(): "Q",
}
_NULL = b"\x01"
_U32 = struct.Struct("<I").pack


def _column_pieces(vals: list, typ: pa.DataType) -> list[bytes]:
    if typ in _INT_FMT:
        pk = struct.Struct("<B" + _INT_FMT[typ]).pack
        return [pk(0, v) if v is not None else _NULL for v in vals]
    if pa.types.is_boolean(typ):
        return [(b"\x00\x01" if v else b"\x00\x00") if v is not None else _NULL for v in vals]
    if pa.types.is_string(typ) or pa.types.is_large_string(typ):
        out = []
        for v in vals:
            if v is None:
                out.append(_NULL)
            else:
                b = v.encode("utf-8")
                out.append(b"\x00" + _U32(len(b)) + b)
        return out
    raise TypeError(f"content_hash: unsupported Arrow type {typ}")


def update_content_hash(h, table: pa.Table) -> None:
    n = table.num_rows
    types = [f.type for f in table.schema]
    for off in range(0, n, _HASH_CHUNK_ROWS):
        ln = min(_HASH_CHUNK_ROWS, n - off)
        piece_cols = [
            _column_pieces(table.column(i).slice(off, ln).to_pylist(), t)
            for i, t in enumerate(types)
        ]
        h.update(b"".join(map(b"".join, zip(*piece_cols))))


def content_hash(table: pa.Table) -> str:
    """SHA-256 hex over the canonical row serialization of ``table`` as ordered (see module doc)."""
    h = hashlib.sha256()
    update_content_hash(h, table)
    return h.hexdigest()


def content_digest(table: pa.Table) -> bytes:
    h = hashlib.sha256()
    update_content_hash(h, table)
    return h.digest()


def sha256_file(path: str | Path, bufsize: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(bufsize):
            h.update(chunk)
    return h.hexdigest()


def fsync_dir(path: str | Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fsync_dir(path.parent)


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def atomic_write_json(path: str | Path, obj) -> None:
    atomic_write_bytes(path, (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode())


def write_parquet(path: str | Path, table: pa.Table, name: str, *, already_sorted: bool = False) -> dict:
    """Write ``table`` (declared table ``name``) deterministically. Returns file facts.

    The table must carry exactly the declared schema; it is sorted by the declared sort key.
    The returned ``content_hash`` is computed over the rows exactly as written.
    """
    path = Path(path)
    tdef = TB.TABLES[name]
    schema = tdef.schema
    if not table.schema.equals(schema, check_metadata=False):
        raise ValueError(f"table {name}: schema differs from the declared schema:\n{table.schema}\n!=\n{schema}")
    table = table.replace_schema_metadata(None)
    if not already_sorted:
        table = TB.sort_table(name, table)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            with pq.ParquetWriter(
                fh, schema, compression="zstd", compression_level=ZSTD_LEVEL, use_dictionary=True,
                write_statistics=True, version="2.6", data_page_version="2.0",
            ) as w:
                w.write_table(table, row_group_size=ROW_GROUP_SIZE)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fsync_dir(path.parent)
    return {
        "rows": table.num_rows, "content_hash": content_hash(table), "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
    }


def read_parquet(path: str | Path) -> pa.Table:
    return pq.read_table(path)


@dataclass
class ParquetVerify:
    ok: bool
    rows: int = 0
    content_hash: str = ""
    sha256: str = ""
    errors: list[str] = field(default_factory=list)


def verify_parquet(path: str | Path, name: str, *, expected_content_hash: str | None = None,
                   expected_sha256: str | None = None) -> ParquetVerify:
    """Re-read a table file, check schema/sort order, recompute ``content_hash`` (and the file sha)."""
    errors: list[str] = []
    path = Path(path)
    if not path.exists():
        return ParquetVerify(False, errors=[f"missing file {path}"])
    sha = sha256_file(path)
    if expected_sha256 is not None and sha != expected_sha256:
        errors.append("file sha256 differs from the recorded value")
    try:
        table = read_parquet(path)
    except Exception as exc:  # noqa: BLE001 - any read failure is a verification failure
        return ParquetVerify(False, sha256=sha, errors=errors + [f"unreadable parquet: {exc}"])
    declared = TB.TABLES[name].schema
    if not table.schema.equals(declared, check_metadata=False):
        errors.append("schema differs from the declared schema")
        return ParquetVerify(False, table.num_rows, "", sha, errors)
    if not _is_sorted(name, table):
        errors.append("rows are not in the declared sort order")
    ch = content_hash(table)
    if expected_content_hash is not None and ch != expected_content_hash:
        errors.append("content_hash differs from the recorded value")
    return ParquetVerify(not errors, table.num_rows, ch, sha, errors)


def _is_sorted(name: str, table: pa.Table) -> bool:
    keys = TB.TABLES[name].sort_key
    if table.num_rows <= 1:
        return True
    cols = [table.column(k).to_pylist() for k in keys]
    prev = None
    for row in zip(*cols):
        if prev is not None and row < prev:
            return False
        prev = row
    return True
