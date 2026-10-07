"""Backfill for games that finished before (or without) live WebSocket capture.

Kalshi exposes historical markets, 1-minute candles and trades but **no historical order book**, so
a backfilled game can never be better than ``CANDLES_AND_TRADES_ONLY``. The fetch records every raw
HTTP response (Kalshi public REST and ESPN) on the ``backfill`` tape with request-start and
response-receive timestamps; nothing is invented. An orderbook probe per market is recorded too, so
"no book history" is evidence, not an assumption.

* ``backfill_games``       fetch (idempotent through ``cache/backfill_state.json``)
* ``normalize_candles``    venue 1m candles -> ``<game>/backfill/venue_candles_1m.parquet`` (integers only)
* ``evidence``             what the manifest needs to classify a game that has no WS book
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa

from . import compact as C
from . import tables as TB
from . import tape as T
from .config import ArchiveConfig
from .espn import EspnClient
from .http_common import SharedTape
from .kalshi_public import KalshiPublic, series_of
from .parquet_io import atomic_write_json, canonical_json, fsync_dir, sha256_file, write_parquet
from .time_common import parse_utc
from .validate import settlement_by_ticker

BACKFILL_ALGO_VERSION = "backfill-v1.0.0"
STATE_FILE = "backfill_state.json"
PRE_MARKET_HOURS = 48          # fetch pre-game history from this long before the tip (or market open)
POST_GAME_HOURS = 6

VENUE_CANDLES = TB.TableDef(
    "venue_candles_1m",
    TB._cols("ticker:s period_end_ts:i8 price_open_e4:i4? price_high_e4:i4? price_low_e4:i4? "
             "price_close_e4:i4? yes_bid_open_e4:i4? yes_bid_high_e4:i4? yes_bid_low_e4:i4? "
             "yes_bid_close_e4:i4? yes_ask_open_e4:i4? yes_ask_high_e4:i4? yes_ask_low_e4:i4? "
             "yes_ask_close_e4:i4? volume_h:i8? open_interest_h:i8? endpoint:s source_stream:s "
             "rec_idx:i8 recv_wall_ns:i8"),
    ("ticker", "period_end_ts"),
)
TB.TABLES[VENUE_CANDLES.name] = VENUE_CANDLES


# ------------------------------------------------------------------ fetch


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(state, sort_keys=True))
    os.replace(tmp, path)


def _window(game: dict, market: dict | None, now: float) -> tuple[int, int, int | None]:
    start = parse_utc(game.get("scheduled_start_utc"))
    tip = int(start.timestamp()) if start else int(now) - 24 * 3600
    open_ts = None
    if market:
        o = parse_utc((market.get("market") or market).get("open_time"))
        open_ts = int(o.timestamp()) if o else None
    lo = max(open_ts or 0, tip - PRE_MARKET_HOURS * 3600) if open_ts else tip - PRE_MARKET_HOURS * 3600
    settled = None
    if market:
        s = parse_utc((market.get("market") or market).get("settlement_ts") or (market.get("market") or market).get("close_time"))
        settled = int(s.timestamp()) if s else None
    hi = min(int(now), max(tip + POST_GAME_HOURS * 3600, settled or 0))
    return lo, hi, settled


def backfill_games(cfg: ArchiveConfig, games: list[dict], *, kalshi_transport=None, espn_transport=None,
                   clock=time.time, sleep=time.sleep, mono=time.monotonic, force: bool = False,
                   tape: SharedTape | None = None) -> dict:
    """Fetch candles/trades/market/orderbook-probe/ESPN-final for every game not yet done.

    Never raises for a single bad game: failures are recorded in the returned summary and the game
    stays eligible for a retry. Returns ``{"fetched": [...], "skipped": [...], "failed": {...}}``.
    """
    root = cfg.root
    state_path = root / "cache" / STATE_FILE
    state = _load_state(state_path)
    own_tape = tape is None
    tp = tape or SharedTape(T.TapeWriter(root, T.STREAM_BACKFILL))
    rest_cfg = replace(cfg, kalshi_rest_rps=min(cfg.rest_capture_rps, cfg.kalshi_rest_rps))
    kal = KalshiPublic(rest_cfg, transport=kalshi_transport, tape=tp, sleep=sleep, mono=mono)
    espn = EspnClient(cfg, transport=espn_transport, tape=tp, sleep=sleep, mono=mono)
    out: dict = {"fetched": [], "skipped": [], "failed": {}}
    try:
        for g in games:
            key = g["game_key"]
            if state.get(key, {}).get("done") and not force:
                out["skipped"].append(key)
                continue
            try:
                ok, detail = _fetch_game(g, kal, espn, tp, clock())
            except Exception as exc:  # noqa: BLE001 - one game must never stop the rest
                ok, detail = False, {"exception": repr(exc)[:300]}
            state[key] = {"done": clock() if ok else None, "attempts": state.get(key, {}).get("attempts", 0) + 1,
                          "detail": detail}
            _save_state(state_path, state)
            if ok:
                out["fetched"].append(key)
            else:
                out["failed"][key] = detail
        tp.flush()
    finally:
        if own_tape:
            tp.close()
    return out


def _fetch_game(g: dict, kal: KalshiPublic, espn: EspnClient, tp: SharedTape, now: float) -> tuple[bool, dict]:
    detail: dict = {"markets": {}, "errors": []}
    ok = True
    event = g.get("kalshi_event") or g["game_key"]
    try:
        kal.event(event)
        kal.series(g.get("kalshi_series") or series_of(g["tickers"][0]))
    except Exception as exc:  # noqa: BLE001
        detail["errors"].append(f"event/series: {exc!r}"[:200])
    for tk in g["tickers"]:
        info: dict = {}
        market = None
        try:
            market = kal.market(tk)
            info["status"] = (market.get("market") or {}).get("status")
            info["result"] = (market.get("market") or {}).get("result")
        except Exception as exc:  # noqa: BLE001
            info["market_error"] = repr(exc)[:200]
            ok = False
        lo, hi, settled = _window(g, market, now)
        try:
            ob = kal.orderbook(tk, depth=0)           # evidence: a settled market's book is empty
            fp = ob.get("orderbook_fp") or ob.get("orderbook") or {}
            info["orderbook_probe_levels"] = sum(len(v) for v in fp.values() if isinstance(v, list))
        except Exception as exc:  # noqa: BLE001
            info["orderbook_error"] = repr(exc)[:200]
        ca = kal.fetch_candles_for_market(tk, lo, hi, period=1, settled_ts=settled)
        tr = kal.fetch_trades_for_market(tk, lo, hi, settled_ts=settled)
        info.update(candles=len(ca.rows), candles_endpoint=ca.endpoint, candles_complete=ca.complete,
                    trades=len(tr.rows), trades_endpoint=tr.endpoint, trades_complete=tr.complete)
        detail["errors"] += ca.errors[:3] + tr.errors[:3]
        ok &= bool(ca.complete and tr.complete)
        detail["markets"][tk] = info
    gid = g.get("espn_game_id")
    if gid:
        sport = g.get("sport", "NBA")
        try:
            res = espn.fetcher.get(espn.summary_url(sport, str(gid)), record=False)
            espn.fetcher.record_custom(res, res.body if res.ok else b"",
                                       {"body_kind": "FULL" if res.ok else "ERROR", "snapshot_reason": "BACKFILL"})
            detail["espn_summary"] = res.status
            ok &= res.ok
        except Exception as exc:  # noqa: BLE001
            detail["espn_summary"] = repr(exc)[:200]
            ok = False
    else:
        detail["espn_summary"] = "NO_ESPN_ID"
    tp.flush()
    return ok, detail


# ------------------------------------------------------------------ normalize candles


def _e4(v) -> int | None:
    """Dollar string/number -> integer e4 without float math; refuses > 4 decimals."""
    if v is None or isinstance(v, bool):
        return None
    s = str(v).strip()
    if not s or s.startswith("-"):
        return None
    ip, _, fp = s.partition(".")
    if not ip.isdigit() or (fp and not fp.isdigit()) or len(fp) > 4:
        return None
    return int(ip) * 10000 + int((fp + "0000")[:4])


def _h(v) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    s = str(v).strip()
    ip, _, fp = s.partition(".")
    if not ip.isdigit() or (fp and not fp.isdigit()) or len(fp) > 2:
        return None
    return int(ip) * 100 + int((fp + "00")[:2])


def _candle_row(c: dict, ticker: str, endpoint: str, stream: str, rec_idx: int, recv: int) -> dict | None:
    ts = c.get("end_period_ts")
    if type(ts) is not int:
        return None
    p, yb, ya = c.get("price") or {}, c.get("yes_bid") or {}, c.get("yes_ask") or {}
    g = lambda d, k: _e4(d.get(f"{k}_dollars"))  # noqa: E731
    return {
        "ticker": ticker, "period_end_ts": ts,
        "price_open_e4": g(p, "open"), "price_high_e4": g(p, "high"), "price_low_e4": g(p, "low"),
        "price_close_e4": g(p, "close"),
        "yes_bid_open_e4": g(yb, "open"), "yes_bid_high_e4": g(yb, "high"), "yes_bid_low_e4": g(yb, "low"),
        "yes_bid_close_e4": g(yb, "close"),
        "yes_ask_open_e4": g(ya, "open"), "yes_ask_high_e4": g(ya, "high"), "yes_ask_low_e4": g(ya, "low"),
        "yes_ask_close_e4": g(ya, "close"),
        "volume_h": _h(c.get("volume_fp")), "open_interest_h": _h(c.get("open_interest_fp")),
        "endpoint": endpoint, "source_stream": stream, "rec_idx": rec_idx, "recv_wall_ns": recv,
    }


def _candle_ticker(url: str) -> tuple[str, str] | None:
    """(ticker, endpoint) when ``url`` is a candlesticks request."""
    path = url.split("?", 1)[0]
    if not path.endswith("/candlesticks"):
        return None
    parts = path.split("/")
    if "historical" in parts and "markets" in parts:
        return parts[parts.index("markets") + 1], "historical"
    if "markets" in parts:
        return parts[parts.index("markets") + 1], "live"
    return None


def venue_dir(archive_root, game: dict) -> Path:
    """Venue-candle output. Deliberately NOT ``<game>/backfill/``: that directory belongs to the
    backfill-stream compaction, which removes parquet files it does not own."""
    return C.game_dir(archive_root, game) / "venue"


def normalize_candles(archive_root, game: dict, *, streams=("backfill", "rest")) -> dict:
    """Write ``venue_candles_1m.parquet`` for the game's tickers from raw candle responses on tape."""
    root = Path(archive_root)
    tickers = set(C.game_tickers(game))
    rows: dict[tuple[str, int], dict] = {}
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
                except Exception:  # noqa: BLE001
                    continue
                ct = _candle_ticker(meta.get("url") or "")
                if ct is None or ct[0] not in tickers or meta.get("status") != 200:
                    continue
                try:
                    obj = json.loads(body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                recv = int(meta.get("resp_recv_wall_ns") or rec.wall_ns)
                matched = True
                for c in obj.get("candlesticks") or []:
                    r = _candle_row(c, ct[0], ct[1], stream, rec.rec_idx, recv)
                    if r is None:
                        continue
                    k = (r["ticker"], r["period_end_ts"])
                    if k not in rows or recv >= rows[k]["recv_wall_ns"]:     # latest response wins
                        rows[k] = r
            if matched:
                seg_info.append([p.relative_to(root).as_posix(), sha256_file(p)])
    bdir = venue_dir(root, game)
    meta_path = bdir / "_venue.json"
    fp = hashlib.sha256(canonical_json({"algo": BACKFILL_ALGO_VERSION, "tables": TB.TABLES_VERSION,
                                        "tickers": sorted(tickers), "segments": seg_info}).encode()).hexdigest()
    if meta_path.exists():
        try:
            prev = json.loads(meta_path.read_text())
            if prev.get("inputs_fingerprint") == fp and all(
                    (bdir / i["file"]).exists() and sha256_file(bdir / i["file"]) == i["sha256"]
                    for i in prev.get("tables", {}).values()):
                prev["status"] = "UNCHANGED"
                return prev
        except (OSError, ValueError):
            pass
    bdir.mkdir(parents=True, exist_ok=True)
    tinfo: dict = {}
    if rows:
        b = TB.Builder(VENUE_CANDLES)
        for r in rows.values():
            b.add(*[r[n] for n in VENUE_CANDLES.names])
        table = TB.sort_table(VENUE_CANDLES.name, b.to_arrow())
        info = write_parquet(bdir / "venue_candles_1m.parquet", table, VENUE_CANDLES.name, already_sorted=True)
        info["file"] = "venue_candles_1m.parquet"
        tinfo[VENUE_CANDLES.name] = info
    else:
        for p in bdir.glob("venue_candles_1m.parquet"):
            p.unlink()
    meta = {"status": "WRITTEN" if rows else "NO_DATA", "algo_version": BACKFILL_ALGO_VERSION,
            "inputs_fingerprint": fp, "tables": tinfo, "n_candles": len(rows),
            "per_ticker": {t: sum(1 for k in rows if k[0] == t) for t in sorted(tickers)},
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    atomic_write_json(meta_path, meta)
    fsync_dir(bdir)
    return meta


# ------------------------------------------------------------------ evidence for the manifest


def evidence(archive_root, game: dict, *, tip_ns: int | None = None) -> dict:
    """Facts about a game's non-WebSocket data, for classification. Reads compacted outputs only."""
    root = Path(archive_root)
    ev: dict = {"trades": 0, "status_rows": 0, "rest_books_total": 0, "rest_books_in_game": 0,
                "candles": 0, "settled": {}, "orderbook_probe_levels": None, "streams": []}
    tickers = C.game_tickers(game)
    for stream in ("rest", "backfill"):
        cj = C.read_compact_json(root, game, stream)
        if not cj or cj.get("no_data"):
            continue
        ev["streams"].append(stream)
        tabs = C.load_game_tables(root, game, names=("trades", "status", "rest_books"), stream=stream)
        ev["trades"] += tabs["trades"].num_rows
        ev["status_rows"] += tabs["status"].num_rows
        for r in tabs["rest_books"].to_pylist():
            if not r.get("parse_ok"):
                continue
            ev["rest_books_total"] += 1
            nonempty = (r.get("levels_yes") or 0) + (r.get("levels_no") or 0) > 0
            in_game = tip_ns is None or (tip_ns - 2 * 3600 * 10**9 <= r["resp_recv_wall_ns"] <= tip_ns + 4 * 3600 * 10**9)
            if nonempty and in_game:
                ev["rest_books_in_game"] += 1
        st = settlement_by_ticker(tabs["status"], tickers)
        for t, v in st.items():
            ev["settled"][t] = bool(ev["settled"].get(t) or v)
    bj = None
    try:
        bj = json.loads((venue_dir(root, game) / "_venue.json").read_text())
    except (OSError, ValueError):
        pass
    if bj:
        ev["candles"] = bj.get("n_candles", 0)
    return ev
