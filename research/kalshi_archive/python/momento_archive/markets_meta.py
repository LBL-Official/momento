"""Normalized market / event / series metadata from the raw REST responses on tape.

The raw responses (Tier 0) already hold everything Kalshi reports: title, open/close/expiration/settlement times,
status and result, price-level structure, fee type and multiplier, exchange index. This table flattens the key
fields and keeps the canonical raw JSON, **one row per distinct response body** per (kind, ticker), so a status
change (active -> closed -> settled) is a visible history, never an overwrite. Written next to the venue candles
under ``<game>/venue/``. Integers only for numeric fields; everything else is the venue's own string.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from . import compact as C
from . import tables as TB
from . import tape as T
from .backfill import venue_dir
from .parquet_io import atomic_write_json, canonical_json, fsync_dir, sha256_file, write_parquet

META_ALGO_VERSION = "markets-meta-v1.0.0"

MARKETS_META = TB.TableDef(
    "markets_meta",
    TB._cols("kind:s ticker:s event_ticker:s? series_ticker:s? title:s? subtitle:s? status:s? result:s? "
             "open_time:s? close_time:s? expiration_time:s? settlement_ts:s? price_level_structure:s? "
             "fee_type:s? fee_multiplier_milli:i8? exchange_index:i8? rec_idx:i8 stream:s recv_wall_ns:i8 "
             "body_sha256:s raw_json:s"),
    ("kind", "ticker", "recv_wall_ns", "rec_idx"),
)
TB.TABLES[MARKETS_META.name] = MARKETS_META


def _s(v):
    return v if isinstance(v, str) else None


def _milli(v) -> int | None:
    """Fee multiplier (a JSON number such as 1 or 0.5) -> integer thousandths, exactly, via its text form."""
    if v is None or isinstance(v, bool):
        return None
    text = str(v)
    ip, _, fp = text.partition(".")
    if not ip.lstrip("-").isdigit() or (fp and not fp.isdigit()) or len(fp) > 3:
        return None
    return int(ip) * 1000 + (int((fp + "000")[:3]) if ip[0] != "-" else -int((fp + "000")[:3]))


def _int(v) -> int | None:
    return v if type(v) is int else None


def _row_for(kind: str, obj: dict, stream: str, rec_idx: int, recv: int, sha: str) -> dict | None:
    if not isinstance(obj, dict):
        return None
    ticker = obj.get("ticker") if kind != "event" else obj.get("event_ticker")
    if not isinstance(ticker, str):
        return None
    return {
        "kind": kind, "ticker": ticker, "event_ticker": _s(obj.get("event_ticker")),
        "series_ticker": _s(obj.get("series_ticker")), "title": _s(obj.get("title")),
        "subtitle": _s(obj.get("subtitle") or obj.get("yes_sub_title") or obj.get("sub_title")),
        "status": _s(obj.get("status")), "result": _s(obj.get("result")),
        "open_time": _s(obj.get("open_time")), "close_time": _s(obj.get("close_time")),
        "expiration_time": _s(obj.get("expiration_time") or obj.get("latest_expiration_time")),
        "settlement_ts": _s(obj.get("settlement_ts")),
        "price_level_structure": _s(obj.get("price_level_structure")),
        "fee_type": _s(obj.get("fee_type")), "fee_multiplier_milli": _milli(obj.get("fee_multiplier")),
        "exchange_index": _int(obj.get("exchange_index")), "rec_idx": rec_idx, "stream": stream,
        "recv_wall_ns": recv, "body_sha256": sha, "raw_json": canonical_json(obj),
    }


def _objects(path: str, body: dict, tickers: set[str], event: str):
    """(kind, object) pairs of a response that concern this game."""
    p = path.split("?", 1)[0]
    if "/candlesticks" in p or p.endswith("/orderbook") or "/trades" in p:
        return
    if "/series/" in p and isinstance(body.get("series"), dict):
        yield "series", body["series"]
    elif "/events/" in p and isinstance(body.get("event"), dict):
        if body["event"].get("event_ticker") == event:
            yield "event", body["event"]
        for m in body.get("markets") or []:
            if isinstance(m, dict) and m.get("ticker") in tickers:
                yield "market", m
    elif "/markets" in p:
        if isinstance(body.get("market"), dict) and body["market"].get("ticker") in tickers:
            yield "market", body["market"]
        for m in body.get("markets") or []:
            if isinstance(m, dict) and m.get("ticker") in tickers:
                yield "market", m


def normalize_meta(archive_root, game: dict, *, streams=("rest", "backfill")) -> dict:
    root = Path(archive_root)
    tickers = set(C.game_tickers(game))
    event = str(game.get("kalshi_event") or game["game_key"])
    series = str(game.get("kalshi_series") or event.split("-")[0])
    rows: dict[tuple, dict] = {}
    seg_info: list[list] = []
    for stream in streams:
        d = root / "tape" / stream
        if not d.exists():
            continue
        for p in T.list_segments(d, include_open=True):
            try:
                seg = T.read_segment(p)
            except (T.TapeError, OSError):
                continue
            matched = False
            for rec in seg.records:
                if rec.kind != T.KIND_HTTP_RESP:
                    continue
                try:
                    meta, body = T.parse_http_resp(rec.payload)
                    obj = json.loads(body.decode("utf-8")) if body else None
                except Exception:  # noqa: BLE001
                    continue
                if meta.get("status") != 200 or not isinstance(obj, dict):
                    continue
                url = str(meta.get("url") or "")
                path = url.split("trade-api/v2", 1)[-1]
                if "/series/" in path and series not in path:
                    continue
                recv = int(meta.get("resp_recv_wall_ns") or rec.wall_ns)
                for kind, o in _objects(path, obj, tickers, event):
                    sha = hashlib.sha256(canonical_json(o).encode()).hexdigest()
                    r = _row_for(kind, o, stream, rec.rec_idx, recv, sha)
                    if r is None:
                        continue
                    matched = True
                    key = (r["kind"], r["ticker"], sha)
                    if key not in rows or recv < rows[key]["recv_wall_ns"]:      # first time this exact state was seen
                        rows[key] = r
            if matched:
                seg_info.append([p.relative_to(root).as_posix(), sha256_file(p)])
    vdir = venue_dir(root, game)
    meta_path = vdir / "_meta.json"
    fp = hashlib.sha256(canonical_json({"algo": META_ALGO_VERSION, "tables": TB.TABLES_VERSION,
                                        "tickers": sorted(tickers), "segments": seg_info}).encode()).hexdigest()
    if meta_path.exists():
        try:
            prev = json.loads(meta_path.read_text())
            if prev.get("inputs_fingerprint") == fp and all(
                    (vdir / i["file"]).exists() and sha256_file(vdir / i["file"]) == i["sha256"]
                    for i in prev.get("tables", {}).values()):
                prev["status"] = "UNCHANGED"
                return prev
        except (OSError, ValueError):
            pass
    vdir.mkdir(parents=True, exist_ok=True)
    tinfo: dict = {}
    if rows:
        b = TB.Builder(MARKETS_META)
        for r in rows.values():
            b.add(*[r[n] for n in MARKETS_META.names])
        info = write_parquet(vdir / "markets_meta.parquet", TB.sort_table(MARKETS_META.name, b.to_arrow()),
                             MARKETS_META.name, already_sorted=True)
        info["file"] = "markets_meta.parquet"
        tinfo[MARKETS_META.name] = info
    else:
        for p in vdir.glob("markets_meta.parquet"):
            p.unlink()
    out = {"status": "WRITTEN" if rows else "NO_DATA", "algo_version": META_ALGO_VERSION, "inputs_fingerprint": fp,
           "tables": tinfo, "n_rows": len(rows),
           "kinds": {k: sum(1 for key in rows if key[0] == k) for k in ("market", "event", "series")},
           "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    atomic_write_json(meta_path, out)
    fsync_dir(vdir)
    return out
