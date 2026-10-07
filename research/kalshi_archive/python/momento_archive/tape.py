"""Tape v1 (``MKTAPE01``) reader, verifier and writer. See schemas/tape_v1.md.

The tape is the Tier 0 raw record. The writer here is used by the ESPN poller and
the Python REST fetchers; the Rust collector writes the same format and the two are
pinned by shared conformance fixtures.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
import uuid
import zlib
from compression import zstd
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

MAGIC = b"MKTAPE01"
VERSION = 1
HEADER_LEN = 128

KIND_WS_FRAME = 1
KIND_WS_CTL = 2
KIND_HTTP_RESP = 3
KIND_QUALITY = 4
KIND_CHECKPOINT = 5
KIND_REGISTRY = 6
KIND_SEAL = 7
KIND_NAMES = {
    KIND_WS_FRAME: "WS_FRAME", KIND_WS_CTL: "WS_CTL", KIND_HTTP_RESP: "HTTP_RESP",
    KIND_QUALITY: "QUALITY", KIND_CHECKPOINT: "CHECKPOINT", KIND_REGISTRY: "REGISTRY",
    KIND_SEAL: "SEAL",
}

STREAM_KALSHI, STREAM_ESPN, STREAM_REST, STREAM_BACKFILL = 1, 2, 3, 4
STREAM_DIRS = {STREAM_KALSHI: "kalshi", STREAM_ESPN: "espn", STREAM_REST: "rest", STREAM_BACKFILL: "backfill"}

REC_FIXED = 32  # kind..mono_ns, after rec_len
MAX_RECORD = 16 * 1024 * 1024
ZERO_CHAIN = bytes(32)

_HDR = struct.Struct("<8sHHIIIQQqQ16s16s32s8s")
assert _HDR.size == HEADER_LEN
_REC_HEAD = struct.Struct("<IBBHIQqQ")  # rec_len, kind, flags, reserved, conn_gen, rec_idx, wall, mono
assert _REC_HEAD.size == 4 + REC_FIXED

ZSTD_LEVEL = 3
_ZSTD_OPTS = {zstd.CompressionParameter.compression_level: ZSTD_LEVEL, zstd.CompressionParameter.checksum_flag: 1}


class TapeError(Exception):
    """Raised for structurally invalid tape data."""


@dataclass(frozen=True)
class Header:
    stream_kind: int
    segment_seq: int
    first_rec_idx: int
    created_wall_ns: int
    created_mono_ns: int
    incarnation_id: bytes
    boot_id: bytes
    prev_chain: bytes
    version: int = VERSION
    flags: int = 0


@dataclass(frozen=True)
class Record:
    kind: int
    conn_gen: int
    rec_idx: int
    wall_ns: int
    mono_ns: int
    payload: bytes
    flags: int = 0

    @property
    def kind_name(self) -> str:
        return KIND_NAMES.get(self.kind, f"UNKNOWN_{self.kind}")

    def body(self) -> bytes:
        return _REC_HEAD.pack(
            0, self.kind, self.flags, 0, self.conn_gen, self.rec_idx, self.wall_ns, self.mono_ns
        )[4:] + self.payload

    def json(self) -> dict:
        return json.loads(self.payload.decode("utf-8"))


def encode_header(h: Header) -> bytes:
    if len(h.incarnation_id) != 16 or len(h.boot_id) != 16 or len(h.prev_chain) != 32:
        raise TapeError("header id/chain length")
    return _HDR.pack(
        MAGIC, h.version, HEADER_LEN, h.flags, h.stream_kind, 0, h.segment_seq,
        h.first_rec_idx, h.created_wall_ns, h.created_mono_ns, h.incarnation_id,
        h.boot_id, h.prev_chain, bytes(8),
    )


def parse_header(buf: bytes) -> Header:
    if len(buf) < HEADER_LEN:
        raise TapeError("short header")
    (magic, version, hlen, flags, stream_kind, _r, seq, first_idx, wall, mono, inc, boot,
     prev, _r2) = _HDR.unpack(buf[:HEADER_LEN])
    if magic != MAGIC:
        raise TapeError("bad magic")
    if version != VERSION or hlen != HEADER_LEN:
        raise TapeError(f"unsupported version {version}/{hlen}")
    return Header(stream_kind, seq, first_idx, wall, mono, inc, boot, prev, version, flags)


def encode_record(rec: Record) -> bytes:
    if len(rec.payload) > MAX_RECORD:
        raise TapeError("record too large")
    body = rec.body()
    rec_len = len(body) + 4
    return struct.pack("<I", rec_len) + body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF)


def parse_records(buf: bytes) -> list[Record]:
    """Parse the decompressed content of one block. Raises TapeError on any defect."""
    out: list[Record] = []
    pos, end = 0, len(buf)
    while pos < end:
        if end - pos < 4:
            raise TapeError("truncated rec_len")
        (rec_len,) = struct.unpack_from("<I", buf, pos)
        if rec_len < REC_FIXED + 4 or rec_len > MAX_RECORD + REC_FIXED + 4:
            raise TapeError(f"bad rec_len {rec_len}")
        if pos + 4 + rec_len > end:
            raise TapeError("record spans block end")
        body_start = pos + 4
        body_end = pos + 4 + rec_len - 4
        (crc,) = struct.unpack_from("<I", buf, body_end)
        body = buf[body_start:body_end]
        if zlib.crc32(body) & 0xFFFFFFFF != crc:
            raise TapeError("record crc mismatch")
        kind, flags, _res, conn_gen, rec_idx, wall, mono = struct.unpack_from("<BBHIQqQ", body, 0)
        out.append(Record(kind, conn_gen, rec_idx, wall, mono, bytes(body[REC_FIXED:]), flags))
        pos = body_end + 4
    return out


def compress_block(content: bytes) -> bytes:
    comp = zstd.compress(content, options=_ZSTD_OPTS)
    return struct.pack("<II", len(comp), len(content)) + comp


def chain_step(chain: bytes, rec: Record) -> bytes:
    return hashlib.sha256(chain + rec.body()).digest()


def http_resp_payload(meta: dict, body: bytes) -> bytes:
    m = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return struct.pack("<I", len(m)) + m + body


def parse_http_resp(payload: bytes) -> tuple[dict, bytes]:
    (n,) = struct.unpack_from("<I", payload, 0)
    return json.loads(payload[4:4 + n].decode("utf-8")), payload[4 + n:]


# ---------------------------------------------------------------- reading


@dataclass
class SegmentRead:
    path: Path
    header: Header
    records: list[Record]
    sealed: bool
    valid_bytes: int          # byte offset after the last fully valid block
    torn_tail: bool           # trailing bytes after valid_bytes that do not decode
    chain_end: bytes          # chain after last non-SEAL record
    errors: list[str] = field(default_factory=list)

    @property
    def seal(self) -> dict | None:
        if self.records and self.records[-1].kind == KIND_SEAL:
            return self.records[-1].json()
        return None


def read_segment(path: str | Path) -> SegmentRead:
    """Read a segment tolerating a torn final block (reported, never raised)."""
    path = Path(path)
    data = path.read_bytes()
    header = parse_header(data)
    pos = HEADER_LEN
    records: list[Record] = []
    errors: list[str] = []
    torn = False
    valid = HEADER_LEN
    chain = header.prev_chain
    while pos < len(data):
        if len(data) - pos < 8:
            torn = True
            break
        comp_len, uncomp_len = struct.unpack_from("<II", data, pos)
        if pos + 8 + comp_len > len(data):
            torn = True
            break
        comp = data[pos + 8:pos + 8 + comp_len]
        try:
            content = zstd.decompress(comp)
            if len(content) != uncomp_len:
                raise TapeError("uncomp_len mismatch")
            recs = parse_records(content)
        except (zstd.ZstdError, TapeError) as exc:
            if pos + 8 + comp_len == len(data):
                torn = True  # undecodable final block = torn write
                errors.append(f"final block undecodable: {exc}")
                break
            raise TapeError(f"corrupt block at byte {pos} of {path.name}: {exc}") from exc
        records.extend(recs)
        pos += 8 + comp_len
        valid = pos
    for rec in records:
        if rec.kind != KIND_SEAL:
            chain = chain_step(chain, rec)
    sealed = bool(records) and records[-1].kind == KIND_SEAL
    return SegmentRead(path, header, records, sealed, valid, torn, chain, errors)


def iter_records(paths: list[Path] | list[str]) -> Iterator[tuple[Header, Record]]:
    for p in paths:
        seg = read_segment(p)
        for rec in seg.records:
            yield seg.header, rec


@dataclass
class VerifyReport:
    path: str
    ok: bool
    sealed: bool
    n_records: int
    errors: list[str]
    chain_end_hex: str


def verify_segment(path: str | Path, prev_chain: bytes | None = None) -> VerifyReport:
    errors: list[str] = []
    try:
        seg = read_segment(path)
    except TapeError as exc:
        return VerifyReport(str(path), False, False, 0, [str(exc)], "")
    errors.extend(seg.errors)
    if seg.torn_tail:
        errors.append("torn tail")
    if prev_chain is not None and seg.header.prev_chain != prev_chain:
        errors.append("prev_chain does not match previous segment seal")
    expect = seg.header.first_rec_idx
    chain = seg.header.prev_chain
    for rec in seg.records:
        if rec.rec_idx != expect:
            errors.append(f"rec_idx hole: expected {expect} got {rec.rec_idx}")
            expect = rec.rec_idx
        expect += 1
        if rec.kind == KIND_SEAL:
            continue
        if rec.kind == KIND_CHECKPOINT:
            try:
                claimed = rec.json().get("chain")
            except (ValueError, AttributeError):
                errors.append(f"checkpoint payload not JSON at rec_idx {rec.rec_idx}")
                claimed = None
            if claimed is not None and claimed != chain.hex():
                errors.append(f"checkpoint chain mismatch at rec_idx {rec.rec_idx}")
        chain = chain_step(chain, rec)
    seal = seg.seal
    if seg.sealed and seal is not None:
        non_seal = [r for r in seg.records if r.kind != KIND_SEAL]
        if seal.get("chain") != chain.hex():
            errors.append("seal chain mismatch")
        if seal.get("n_records") != len(non_seal):
            errors.append("seal n_records mismatch")
        if non_seal and (seal.get("first_rec_idx") != non_seal[0].rec_idx
                         or seal.get("last_rec_idx") != non_seal[-1].rec_idx):
            errors.append("seal rec_idx range mismatch")
    if str(path).endswith(".mkt") and not seg.sealed:
        errors.append("sealed filename without SEAL record")
    return VerifyReport(str(path), not errors, seg.sealed, len(seg.records), errors, chain.hex())


def _seg_key(p: Path) -> tuple[int, str]:
    try:
        return int(p.name.split("_", 1)[1].split(".", 1)[0]), str(p)
    except (IndexError, ValueError):
        return 1 << 62, str(p)


def list_segments(stream_dir: str | Path, *, include_open: bool = False) -> list[Path]:
    """Segments ordered by ``segment_seq`` (the filename counter), like the Rust collector."""
    root = Path(stream_dir)
    out = list(root.glob("*/seg_*.mkt"))
    if include_open:
        out += list(root.glob("*/seg_*.mkt.open"))
    return sorted(out, key=_seg_key)


def verify_stream(stream_dir: str | Path) -> list[VerifyReport]:
    """Verify every sealed segment and the cross-segment chain and rec_idx continuity."""
    reports: list[VerifyReport] = []
    prev_chain: bytes | None = None
    prev_last: int | None = None
    for p in list_segments(stream_dir):
        rep = verify_segment(p, prev_chain)
        if rep.ok and prev_last is not None:
            seg = read_segment(p)
            if seg.header.first_rec_idx != prev_last + 1:
                rep.ok = False
                rep.errors.append("rec_idx discontinuity between segments")
        reports.append(rep)
        if rep.chain_end_hex:
            prev_chain = bytes.fromhex(rep.chain_end_hex)
            seg = read_segment(p)
            prev_last = seg.records[-1].rec_idx if seg.records else prev_last
    return reports


# ---------------------------------------------------------------- writing


def boot_id_bytes() -> bytes:
    raw = ""
    try:
        if sys.platform == "darwin":
            raw = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.boottime"], capture_output=True,
                                 text=True, timeout=5, check=False).stdout.strip()
        else:
            raw = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except (OSError, subprocess.SubprocessError):
        raw = ""
    return hashlib.sha256(raw.encode()).digest()[:16] if raw else bytes(16)


def market_of_ws_frame(payload: bytes) -> str | None:
    """Best-effort market ticker of a Kalshi WS frame for the seal market index."""
    try:
        msg = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None
    body = msg.get("msg") if isinstance(msg, dict) else None
    if isinstance(body, dict):
        t = body.get("market_ticker") or body.get("ticker")
        return t if isinstance(t, str) else None
    return None


class TapeWriter:
    """Single-writer, crash-safe tape writer for one stream.

    ``append`` buffers records; ``tick`` (called by the owner, or implicitly by
    ``append`` when due) writes a block at most every ``block_interval_s`` and fsyncs
    at most every ``fsync_interval_s``. Nothing is ever deleted or rewritten.
    """

    def __init__(self, root: str | Path, stream_kind: int, *, rotate_s: float = 900.0,
                 rotate_bytes: int = 64 * 1024 * 1024, block_interval_s: float = 0.25,
                 block_max_bytes: int = 256 * 1024, fsync_interval_s: float = 1.0,
                 checkpoint_every: int = 2000,
                 market_of: Callable[[bytes], str | None] | None = None,
                 clock: Callable[[], tuple[int, int]] | None = None,
                 incarnation_id: bytes | None = None, boot_id: bytes | None = None):
        self.root = Path(root)
        self.stream_kind = stream_kind
        self.stream_dir = self.root / "tape" / STREAM_DIRS[stream_kind]
        self.stream_dir.mkdir(parents=True, exist_ok=True)
        self.rotate_s, self.rotate_bytes = rotate_s, rotate_bytes
        self.block_interval_s, self.block_max_bytes = block_interval_s, block_max_bytes
        self.fsync_interval_s, self.checkpoint_every = fsync_interval_s, checkpoint_every
        self.market_of = market_of
        self._mono0 = time.monotonic_ns()
        self._clock = clock or self._default_clock
        self._lock_fh = open(self.stream_dir / ".writer.lock", "wb")
        try:
            fcntl.flock(self._lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise TapeError(f"another writer holds {self.stream_dir}") from exc
        self.incarnation_id = incarnation_id or uuid.uuid4().bytes
        self.boot_id = boot_id if boot_id is not None else boot_id_bytes()
        self._chain = ZERO_CHAIN
        self._next_idx = 0
        self._next_seq = 1
        self._conn_gen = 0
        self._buf = bytearray()
        self._pending: list[Record] = []
        self._fh = None
        self._open_path: Path | None = None
        self._seg_started = 0.0
        self._seg_bytes = 0
        self._seg_first_idx = 0
        self._seg_nrec = 0
        self._seg_day = ""
        self._market_index: dict[str, dict] = {}
        self._last_block = time.monotonic()
        self._last_fsync = time.monotonic()
        self._since_checkpoint = 0
        self._closed = False
        self._recover()

    # -- time
    def _default_clock(self) -> tuple[int, int]:
        return time.time_ns(), time.monotonic_ns() - self._mono0

    # -- recovery
    def _recover(self) -> None:
        sealed = list_segments(self.stream_dir)
        if sealed:
            last = read_segment(sealed[-1])
            self._chain = last.chain_end
            self._next_idx = last.records[-1].rec_idx + 1 if last.records else last.header.first_rec_idx
            self._next_seq = last.header.segment_seq + 1
            self._conn_gen = max((r.conn_gen for r in last.records), default=0)
        opens = sorted(self.stream_dir.glob("*/seg_*.mkt.open"))
        for p in opens:
            self._recover_open(p)
        if opens or sealed:
            self.append(KIND_QUALITY, json.dumps({"ev": "PROCESS_RESTART"}).encode())

    def _recover_open(self, path: Path) -> None:
        try:
            seg = read_segment(path)
        except TapeError:
            # Header unreadable: nothing recoverable from this file; keep it for inspection.
            os.replace(path, path.with_suffix(path.suffix + ".corrupt"))
            return
        extra: list[Record] = []
        wall, mono = self._clock()
        idx = seg.records[-1].rec_idx + 1 if seg.records else seg.header.first_rec_idx
        chain = seg.chain_end
        if seg.sealed:
            # sealed but never renamed: finish the rename only.
            os.replace(path, path.with_suffix(""))
            _fsync_dir(path.parent)
            self._after_recover(seg, chain, idx)
            return
        with open(path, "r+b") as fh:
            if seg.torn_tail:
                fh.truncate(seg.valid_bytes)
                extra.append(Record(KIND_QUALITY, 0, idx, wall, mono,
                                    json.dumps({"ev": "TORN_TAIL_TRUNCATED"}).encode()))
                idx += 1
            extra.append(Record(KIND_QUALITY, 0, idx, wall, mono,
                                json.dumps({"ev": "UNSEALED_RECOVERED"}).encode()))
            idx += 1
            for r in extra:
                chain = chain_step(chain, r)
            non_seal = list(seg.records) + extra
            seal = Record(KIND_SEAL, 0, idx, wall, mono, json.dumps(
                _seal_dict(chain, non_seal, self._index_of(non_seal)), sort_keys=True).encode())
            idx += 1
            fh.seek(0, os.SEEK_END)
            fh.write(compress_block(b"".join(encode_record(r) for r in extra + [seal])))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(path, path.with_suffix(""))
        _fsync_dir(path.parent)
        self._after_recover(seg, chain, idx)

    def _after_recover(self, seg: SegmentRead, chain: bytes, next_idx: int) -> None:
        self._chain = chain
        self._next_idx = next_idx
        self._next_seq = max(self._next_seq, seg.header.segment_seq + 1)
        self._conn_gen = max(self._conn_gen, max((r.conn_gen for r in seg.records), default=0))

    def _index_of(self, records: list[Record]) -> dict:
        idx: dict[str, dict] = {}
        for r in records:
            if r.kind == KIND_WS_FRAME and self.market_of is not None:
                t = self.market_of(r.payload)
                if t:
                    e = idx.setdefault(t, {"n": 0, "first_rec_idx": r.rec_idx, "last_rec_idx": r.rec_idx})
                    e["n"] += 1
                    e["last_rec_idx"] = r.rec_idx
        return idx

    # -- append path
    @property
    def conn_gen(self) -> int:
        return self._conn_gen

    def new_connection(self) -> int:
        self._conn_gen += 1
        return self._conn_gen

    def append(self, kind: int, payload: bytes, *, conn_gen: int | None = None,
               wall_ns: int | None = None, mono_ns: int | None = None) -> int:
        if self._closed:
            raise TapeError("writer closed")
        if self._fh is None:
            self._open_segment()
        w, m = self._clock()
        rec = Record(kind, self._conn_gen if conn_gen is None else conn_gen, self._next_idx,
                     w if wall_ns is None else wall_ns, m if mono_ns is None else mono_ns, payload)
        self._next_idx += 1
        enc = encode_record(rec)
        self._buf += enc
        self._pending.append(rec)
        self._chain = chain_step(self._chain, rec)
        self._seg_nrec += 1
        self._since_checkpoint += 1
        if kind == KIND_WS_FRAME and self.market_of is not None:
            t = self.market_of(payload)
            if t:
                e = self._market_index.setdefault(
                    t, {"n": 0, "first_rec_idx": rec.rec_idx, "last_rec_idx": rec.rec_idx})
                e["n"] += 1
                e["last_rec_idx"] = rec.rec_idx
        if self._since_checkpoint >= self.checkpoint_every and kind != KIND_CHECKPOINT:
            self.checkpoint({})
        self.tick()
        return rec.rec_idx

    def checkpoint(self, extra: dict) -> None:
        if self._fh is None:
            self._open_segment()
        body = {"chain": self._chain.hex(), "n_records": self._seg_nrec, "seg": self._next_seq - 1}
        body.update(extra)
        self._since_checkpoint = 0
        self.append(KIND_CHECKPOINT, json.dumps(body, sort_keys=True).encode())

    def tick(self, *, force: bool = False) -> None:
        if self._fh is None:
            return
        now = time.monotonic()
        if self._buf and (force or now - self._last_block >= self.block_interval_s
                          or len(self._buf) >= self.block_max_bytes):
            self._write_block()
        if self._seg_nrec and (now - self._last_fsync >= self.fsync_interval_s or force):
            self._fsync()
        if self._should_rotate(now):
            self.rotate()

    def _write_block(self) -> None:
        if not self._buf:
            return
        data = compress_block(bytes(self._buf))
        self._fh.write(data)
        self._fh.flush()
        self._seg_bytes += len(data)
        self._buf.clear()
        self._pending.clear()
        self._last_block = time.monotonic()

    def _fsync(self) -> None:
        self._fh.flush()
        os.fsync(self._fh.fileno())
        self._last_fsync = time.monotonic()

    def _should_rotate(self, now: float) -> bool:
        if self._fh is None:
            return False
        day = datetime.fromtimestamp(self._clock()[0] / 1e9, timezone.utc).strftime("%Y-%m-%d")
        return (now - self._seg_started >= self.rotate_s or self._seg_bytes >= self.rotate_bytes
                or day != self._seg_day)

    def flush(self) -> None:
        """Write and fsync everything buffered (for low-rate writers)."""
        self.tick(force=True)

    # -- segment lifecycle
    def _open_segment(self) -> None:
        wall, mono = self._clock()
        day = datetime.fromtimestamp(wall / 1e9, timezone.utc).strftime("%Y-%m-%d")
        ddir = self.stream_dir / day
        ddir.mkdir(parents=True, exist_ok=True)
        seq = self._next_seq
        self._next_seq += 1
        path = ddir / f"seg_{seq:08d}.mkt.open"
        header = Header(self.stream_kind, seq, self._next_idx, wall, mono, self.incarnation_id,
                        self.boot_id, self._chain)
        self._fh = open(path, "wb")
        self._fh.write(encode_header(header))
        self._fh.flush()
        os.fsync(self._fh.fileno())
        _fsync_dir(ddir)
        self._open_path = path
        self._seg_started = time.monotonic()
        self._seg_bytes = HEADER_LEN
        self._seg_first_idx = self._next_idx
        self._seg_nrec = 0
        self._seg_day = day
        self._market_index = {}
        self._last_block = self._last_fsync = time.monotonic()

    def rotate(self) -> None:
        self._seal()

    def _seal(self) -> None:
        if self._fh is None:
            return
        wall, mono = self._clock()
        chain_before_seal = self._chain
        n_non_seal = self._seg_nrec
        first = self._seg_first_idx
        last = self._next_idx - 1
        seal_payload = {
            "chain": chain_before_seal.hex(), "n_records": n_non_seal,
            "first_rec_idx": first, "last_rec_idx": last, "market_index": self._market_index,
        }
        seal = Record(KIND_SEAL, self._conn_gen, self._next_idx, wall, mono,
                      json.dumps(seal_payload, sort_keys=True).encode())
        self._next_idx += 1
        self._buf += encode_record(seal)
        self._write_block()
        self._fsync()
        self._fh.close()
        final = self._open_path.with_suffix("")
        os.replace(self._open_path, final)
        _fsync_dir(final.parent)
        self._fh = None
        self._open_path = None

    def close(self) -> None:
        if self._closed:
            return
        self._seal()
        self._closed = True
        fcntl.flock(self._lock_fh, fcntl.LOCK_UN)
        self._lock_fh.close()


def _seal_dict(chain: bytes, non_seal: list[Record], market_index: dict) -> dict:
    non_seal = [r for r in non_seal if r.kind != KIND_SEAL]
    return {
        "chain": chain.hex(), "n_records": len(non_seal),
        "first_rec_idx": non_seal[0].rec_idx if non_seal else 0,
        "last_rec_idx": non_seal[-1].rec_idx if non_seal else 0,
        "market_index": market_index,
    }


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
