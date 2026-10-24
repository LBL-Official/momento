"""Fast filtered pass over MKTAPE01 kalshi segments.

The canonical replay (``momento_archive.replay``) decodes every frame as JSON (~39k rec/s). A live NBA night is
~10k frames/s for ~6 h across ~4,700 markets, so this pass keeps only the frames of the game-level markets the
study needs and checks every channel's sequence numbers on the full stream (a filtered stream cannot be
sequence-checked afterwards). It does not verify CRCs or the hash chain: the host's s3sync uploads sealed
segments only, and the archive's own verifier owns integrity.

Per segment it returns:
* ``frames``  kept records: target-market WS frames, every WS_CTL record, every QUALITY record except the
              collector's ``market_lifecycle_v2`` SEQ_GAP noise (unclassified ``event_lifecycle`` frames);
* ``seq``     per (conn_gen, sid): first/last seq and record index, frame count;
* ``anoms``   in-segment sequence anomalies (gap / duplicate / reorder) per (conn_gen, sid).
"""

from __future__ import annotations

import re
import struct
from compression import zstd
from pathlib import Path

HDR = struct.Struct("<8sHHIII QQqQ16s16s32s8s")
REC = struct.Struct("<IBBHIQqQ")          # rec_len, kind, flags, reserved, conn_gen, rec_idx, wall_ns, mono_ns
BLK = struct.Struct("<II")

KIND_WS_FRAME, KIND_WS_CTL, KIND_QUALITY = 1, 2, 4
TARGET_PREFIXES = (b"KXNBAGAME-",)          # full-game winner pair only (spread/total ladders are ~7x the volume)

_HEAD = re.compile(rb'\{"type":"([a-z_0-9]+)"(?:,"id":\d+)?,"sid":(\d+)(?:,"seq":(\d+))?')
_MT = b'"market_ticker":"'
_LIFECYCLE_GAP = re.compile(rb'"channel":"market_lifecycle_v2","ev":"SEQ_GAP"')


def read_header(buf: bytes) -> dict:
    (magic, version, hlen, _flags, kind, _r, seq, first_idx, wall, mono, inc, boot, prev, _r2) = HDR.unpack_from(buf, 0)
    if magic != b"MKTAPE01":
        raise ValueError("not a MKTAPE01 segment")
    return {"stream_kind": kind, "segment_seq": seq, "first_rec_idx": first_idx, "created_wall_ns": wall,
            "incarnation_id": inc.hex(), "header_len": hlen}


def _target(buf: bytes, s: int, e: int, prefixes=TARGET_PREFIXES) -> bool:
    i = buf.find(_MT, s, e)
    if i < 0:
        return False
    j = i + len(_MT)
    return any(buf.startswith(p, j) for p in prefixes)


def scan_segment(path: str | Path, prefixes=TARGET_PREFIXES) -> dict:
    data = Path(path).read_bytes()
    h = read_header(data)
    pos = h["header_len"]
    frames: list[tuple] = []
    seq: dict[tuple[int, int], list] = {}
    anoms: list[tuple] = []
    types: dict[bytes, int] = {}
    n_rec = 0
    first_idx = last_idx = None
    first_wall = last_wall = None
    n = len(data)
    while pos + 8 <= n:
        clen, ulen = BLK.unpack_from(data, pos)
        pos += 8
        if pos + clen > n:
            break                                     # torn tail (only possible in .open files)
        buf = zstd.decompress(data[pos:pos + clen])
        pos += clen
        p = 0
        lb = len(buf)
        while p + 36 <= lb:
            rec_len, kind, _f, _r, conn, idx, wall, _mono = REC.unpack_from(buf, p)
            ps = p + 36                               # payload start (4 + 32)
            pe = p + 4 + rec_len - 4                  # payload end (before crc)
            p = p + 4 + rec_len
            n_rec += 1
            if first_idx is None:
                first_idx, first_wall = idx, wall
            last_idx, last_wall = idx, wall
            if kind == KIND_WS_FRAME:
                m = _HEAD.match(buf, ps, min(pe, ps + 120))
                if m is None:
                    types[b"?"] = types.get(b"?", 0) + 1
                    if _target(buf, ps, pe, prefixes):
                        frames.append((idx, kind, conn, wall, buf[ps:pe]))
                    continue
                typ = m.group(1)
                types[typ] = types.get(typ, 0) + 1
                sq = m.group(3)
                if sq is not None:
                    sid = int(m.group(2))
                    s = int(sq)
                    key = (conn, sid)
                    st = seq.get(key)
                    if st is None:
                        seq[key] = [s, idx, s, idx, 1]
                    else:
                        last = st[2]
                        if s != last + 1:
                            anoms.append((idx, conn, sid, s, last + 1, typ.decode(),
                                          "GAP" if s > last + 1 else ("DUP" if s == last else "REORDER")))
                        if s > last:
                            st[2], st[3] = s, idx
                        st[4] += 1
                if typ == b"ok":
                    if any(buf.find(pf, ps, pe) >= 0 for pf in prefixes[:1]):
                        frames.append((idx, kind, conn, wall, buf[ps:pe]))
                elif _target(buf, ps, pe, prefixes):
                    frames.append((idx, kind, conn, wall, buf[ps:pe]))
            elif kind == KIND_WS_CTL:
                frames.append((idx, kind, conn, wall, buf[ps:pe]))
            elif kind == KIND_QUALITY:
                if _LIFECYCLE_GAP.search(buf, ps, pe) is None:
                    frames.append((idx, kind, conn, wall, buf[ps:pe]))
    return {"header": h, "frames": frames, "seq": seq, "anoms": anoms,
            "types": {k.decode(): v for k, v in types.items()}, "n_rec": n_rec,
            "first_rec_idx": first_idx, "last_rec_idx": last_idx, "first_wall_ns": first_wall,
            "last_wall_ns": last_wall}
