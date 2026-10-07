"""Writes REAL tape segments (hash-chained, zstd blocks) from scripted frames, for stream-level tests."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import tfx  # noqa: F401  (vendored momento_archive first on sys.path)
import momento_archive.tape as T

NS = 1_000_000_000


def dollars(c) -> str:
    return f"{c / 100:.4f}"


def qty(q) -> str:
    return f"{q:.2f}"


class TapeKit:
    """One ``kalshi`` stream (WebSocket frames) plus one ``rest`` stream (live_data polls). ``t`` is seconds."""

    def __init__(self, root: str | Path | None = None, t0_s: float = 1_800_000_000.0):
        self.root = Path(root) if root else Path(tempfile.mkdtemp(prefix="tfx_tape_"))
        self.k = T.TapeWriter(self.root, T.STREAM_KALSHI, block_interval_s=0.0, checkpoint_every=10**9)
        self.r = T.TapeWriter(self.root, T.STREAM_REST, block_interval_s=0.0, checkpoint_every=10**9)
        self.t = t0_s
        self.base_ns = int(t0_s * NS)
        self.seq = 0
        self.sid = 1
        self.conn = 0

    # ---- time
    def at(self, seconds: float) -> "TapeKit":
        self.t = seconds
        return self

    def adv(self, seconds: float) -> "TapeKit":
        self.t += seconds
        return self

    def _wall(self) -> int:
        return int(self.t * NS)

    def _mono(self) -> int:
        return self._wall() - self.base_ns          # wall and monotonic advance together (no spurious CLOCK_STEP)

    def quiet(self, seconds: float, ticker="KXOTHERMKT-26OCT06XX-YY", every: float = 20.0) -> None:
        """Advance time while OTHER markets keep the feed alive (a real tennis feed is never silent for a minute)."""
        left = seconds
        while left > 0:
            step = min(every, left)
            self.adv(step)
            left -= step
            self.snapshot(ticker, {50: 10}, {52: 10}) if not hasattr(self, "_q") else self.delta(ticker, "yes", 50, 0.01)
            self._q = True

    # ---- connection
    def connect(self) -> None:
        self.conn = self.k.new_connection()
        self.seq = 0
        self.k.append(T.KIND_WS_CTL, json.dumps({"ev": "connect"}).encode(), conn_gen=self.conn, wall_ns=self._wall(), mono_ns=self._mono())

    def disconnect(self) -> None:
        self.k.append(T.KIND_WS_CTL, json.dumps({"ev": "disconnect"}).encode(), conn_gen=self.conn,
                      wall_ns=self._wall(), mono_ns=self._mono())

    def _frame(self, obj: dict, sequenced: bool = True) -> int:
        if sequenced:
            self.seq += 1
            obj = {**obj, "sid": self.sid, "seq": self.seq}
        return self.k.append(T.KIND_WS_FRAME, json.dumps(obj).encode(), conn_gen=self.conn, wall_ns=self._wall(), mono_ns=self._mono())

    # ---- books
    def snapshot(self, tk, bids: dict, asks: dict) -> int:
        yes = [[dollars(p), qty(q)] for p, q in sorted(bids.items())]
        no = [[dollars(100 - p), qty(q)] for p, q in sorted(asks.items())]
        return self._frame({"type": "orderbook_snapshot",
                            "msg": {"market_ticker": tk, "market_id": "m-" + tk, "yes_dollars_fp": yes,
                                    "no_dollars_fp": no}})

    def delta(self, tk, side, price_c, dq, *, seq_override=None) -> int:
        """side 'yes' = a YES bid at price_c; side 'no' = a NO bid at price_c (use ask_delta for YES-ask terms)."""
        if seq_override is not None:
            obj = {"type": "orderbook_delta", "sid": self.sid, "seq": seq_override,
                   "msg": {"market_ticker": tk, "price_dollars": dollars(price_c), "delta_fp": qty(dq), "side": side,
                           "ts_ms": int(self.t * 1000)}}
            return self._frame(obj, sequenced=False)
        return self._frame({"type": "orderbook_delta",
                            "msg": {"market_ticker": tk, "price_dollars": dollars(price_c), "delta_fp": qty(dq),
                                    "side": side, "ts_ms": int(self.t * 1000)}})

    def bid(self, tk, price_c, dq) -> int:
        return self.delta(tk, "yes", price_c, dq)

    def ask(self, tk, price_c, dq) -> int:
        return self.delta(tk, "no", 100 - price_c, dq)

    def trade(self, tk, price_c, count, taker, tid=None) -> int:
        return self._frame({"type": "trade", "sid": 2,
                            "msg": {"market_ticker": tk, "yes_price_dollars": dollars(price_c),
                                    "no_price_dollars": dollars(100 - price_c), "count_fp": qty(count),
                                    "taker_side": taker, "ts_ms": int(self.t * 1000),
                                    "trade_id": tid or f"tr-{int(self.t * 1000)}"}}, sequenced=False)

    def lifecycle(self, tk, status, result=None, event_type="settled") -> int:
        msg = {"market_ticker": tk, "event_type": event_type, "status": status}
        if result is not None:
            msg["result"] = result
        return self._frame({"type": "market_lifecycle_v2", "sid": 3, "msg": msg}, sequenced=False)

    def quality(self, ev, **kw) -> int:
        return self.k.append(T.KIND_QUALITY, json.dumps({"ev": ev, **kw}).encode(), conn_gen=self.conn,
                             wall_ns=self._wall(), mono_ns=self._mono())

    # ---- live state (rest stream)
    def poll(self, milestone_id, status, widget="none", **extra) -> int:
        details = {"status": status, "widget_status": widget, **extra}
        body = json.dumps({"live_datas": [{"milestone_id": milestone_id, "type": "tennis_tournament_singles",
                                           "details": details}]}).encode()
        meta = {"source": "kalshi_rest", "method": "GET",
                "url": "https://api.elections.kalshi.com/trade-api/v2/live_data/batch?milestone_ids=" + milestone_id,
                "status": 200, "req_start_wall_ns": self._wall() - 100_000_000}
        return self.r.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, body), wall_ns=self._wall(), mono_ns=self._mono())

    def close(self) -> Path:
        self.k.close()
        self.r.close()
        return self.root
