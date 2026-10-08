"""Kalshi WebSocket client (asyncio, ``websockets``). Read-only market data: the only commands it
can send are ``subscribe`` / ``unsubscribe`` / ``update_subscription`` on the channels
``orderbook_delta``, ``trade``, ``ticker``, ``market_lifecycle_v2`` (the same allowlist the archive
collector enforces, research/kalshi_archive/collector/src/protocol.rs). Raw frames are handed to
the caller verbatim, together with receive timestamps, BEFORE any parsing.

Sequence handling (verified on the demo exchange, see memory/reference_kalshi_ws_verified_behaviours):
one sid per channel per connection; ``ok`` replies to ``update_subscription`` carry sid+seq and
consume a sequence number; ``get_snapshot`` is answered by ``orderbook_snapshot`` frames carrying
the command id and no ``ok``. A gap on the orderbook sid marks every market unsynced and triggers
``get_snapshot`` for all subscribed markets (rung 1), then resubscribe (rung 2), then reconnect.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from roller.nba_rv_theory.book import price_e4_from_cents, price_e4_from_dollars, qty_h_from_contracts
from roller.nba_rv_theory.kalshi_auth import Credentials

ALLOWED_COMMANDS = ("subscribe", "unsubscribe", "update_subscription")
ALLOWED_CHANNELS = ("orderbook_delta", "trade", "ticker", "market_lifecycle_v2")
ALLOWED_ACTIONS = ("add_markets", "delete_markets", "get_snapshot")
MAX_TICKERS_PER_COMMAND = 100


class ProtocolViolation(RuntimeError):
    pass


def check_allowed(text: str) -> None:
    """Re-validate the final JSON immediately before every send (second enforcement)."""
    obj = json.loads(text)
    if obj.get("cmd") not in ALLOWED_COMMANDS:
        raise ProtocolViolation(f"command {obj.get('cmd')!r} not allowed")
    params = obj.get("params") or {}
    for ch in params.get("channels") or []:
        if ch not in ALLOWED_CHANNELS:
            raise ProtocolViolation(f"channel {ch!r} not allowed")
    if "action" in params and params["action"] not in ALLOWED_ACTIONS:
        raise ProtocolViolation(f"action {params['action']!r} not allowed")
    for key in obj:
        if key not in ("id", "cmd", "params"):
            raise ProtocolViolation(f"unexpected top-level key {key!r}")


# ------------------------------------------------------------------------------- frame parsing
def _levels(msg: dict, fp_key: str, dollars_key: str, cents_key: str) -> list[tuple[int, int]]:
    for key, mode in ((fp_key, "dollars"), (dollars_key, "dollars"), (cents_key, "cents")):
        lv = msg.get(key)
        if isinstance(lv, list):
            out = []
            for row in lv:
                if not isinstance(row, (list, tuple)) or len(row) < 2:
                    continue
                p = price_e4_from_dollars(row[0]) if mode == "dollars" else price_e4_from_cents(row[0])
                q = qty_h_from_contracts(row[1]) if mode == "dollars" else int(row[1]) * 100
                out.append((p, q))
            return out
    return []


def parse_frame(text: str) -> dict:
    """Normalize one WS frame into {type, sid, seq, id, ticker, ...} with exact integer units."""
    obj = json.loads(text)
    ftype = obj.get("type")
    msg = obj.get("msg") if isinstance(obj.get("msg"), dict) else {}
    out = {"type": ftype, "sid": obj.get("sid"), "seq": obj.get("seq"), "id": obj.get("id"), "ticker": msg.get("market_ticker")}
    if ftype == "orderbook_snapshot":
        out["yes"] = _levels(msg, "yes_dollars_fp", "yes_dollars", "yes")
        out["no"] = _levels(msg, "no_dollars_fp", "no_dollars", "no")
    elif ftype == "orderbook_delta":
        out["side"] = msg.get("side")
        if msg.get("price_dollars") is not None:
            out["price_e4"] = price_e4_from_dollars(msg["price_dollars"])
        elif msg.get("price") is not None:
            out["price_e4"] = price_e4_from_cents(msg["price"])
        if msg.get("delta_fp") is not None:
            out["delta_h"] = qty_h_from_contracts(msg["delta_fp"])
        elif msg.get("delta") is not None:
            out["delta_h"] = int(msg["delta"]) * 100
        out["ts"] = msg.get("ts")
    elif ftype == "trade":
        if msg.get("yes_price_dollars") is not None:
            out["yes_price_e4"] = price_e4_from_dollars(msg["yes_price_dollars"])
        elif msg.get("yes_price") is not None:
            out["yes_price_e4"] = price_e4_from_cents(msg["yes_price"])
        if msg.get("count_fp") is not None:
            out["count_h"] = qty_h_from_contracts(msg["count_fp"])
        elif msg.get("count") is not None:
            out["count_h"] = int(msg["count"]) * 100
        out["taker_side"] = msg.get("taker_side")
        out["ts"] = msg.get("ts")
    elif ftype == "ticker":
        for k in ("price", "yes_bid", "yes_ask"):
            v = msg.get(k + "_dollars")
            out[k + "_e4"] = price_e4_from_dollars(v) if v is not None else (price_e4_from_cents(msg[k]) if msg.get(k) is not None else None)
        out["volume"] = msg.get("volume")
        out["open_interest"] = msg.get("open_interest")
        out["ts"] = msg.get("ts")
    elif ftype == "market_lifecycle_v2":
        out["event_type"] = msg.get("event_type")
        out["ticker"] = msg.get("market_ticker") or out["ticker"]
        out["result"] = msg.get("result")
    elif ftype in ("subscribed", "ok", "error", "unsubscribed"):
        out["msg"] = msg
    return out


# ---------------------------------------------------------------------------------- client
@dataclass
class SeqState:
    expected: dict = field(default_factory=dict)   # sid -> next expected seq

    def observe(self, sid, seq) -> str:
        if sid is None or seq is None:
            return "NOSEQ"
        exp = self.expected.get(sid)
        self.expected[sid] = int(seq) + 1
        if exp is None:
            return "FIRST"
        if seq == exp:
            return "IN_ORDER"
        if seq < exp:
            return "DUPLICATE"
        return "GAP"


class KalshiWs:
    """One connection; the owner feeds subscribed tickers via ``set_tickers``."""

    def __init__(self, url: str, creds: Optional[Credentials], on_raw: Callable[[str, int, int], Awaitable[None]],
                 on_conn: Callable[[str, dict], Awaitable[None]], log=print) -> None:
        self.url = url
        self.creds = creds
        self.on_raw = on_raw
        self.on_conn = on_conn
        self.log = log
        self.tickers: set[str] = set()
        self._ws = None
        self._cmd_id = 0
        self.sids: dict[str, int] = {}
        self.seqs = SeqState()
        self.conn_gen = 0
        self.last_rx_mono = 0.0
        self.frames = 0
        self.gaps = 0
        self.reconnects = 0
        self.consumer_errors = 0
        self._stop = False
        self._desired_dirty = asyncio.Event()
        self._subscribed: set[str] = set()

    # ---- commands ---------------------------------------------------------------------------
    def _next_id(self) -> int:
        self._cmd_id += 1
        return self._cmd_id

    async def _send(self, obj: dict) -> None:
        text = json.dumps(obj, separators=(",", ":"))
        check_allowed(text)
        await self._ws.send(text)
        try:
            await self.on_raw(">" + text, time.time_ns(), time.monotonic_ns())
        except Exception:  # noqa: BLE001
            self.consumer_errors += 1

    async def _subscribe_all(self, tickers: list[str]) -> None:
        for ch in ("orderbook_delta", "trade", "ticker"):
            first = True
            for i in range(0, max(1, len(tickers)), MAX_TICKERS_PER_COMMAND):
                chunk = tickers[i:i + MAX_TICKERS_PER_COMMAND]
                if not chunk:
                    break
                if first:
                    await self._send({"id": self._next_id(), "cmd": "subscribe", "params": {"channels": [ch], "market_tickers": chunk}})
                    first = False
                else:
                    await self._send({"id": self._next_id(), "cmd": "update_subscription",
                                      "params": {"sids": [self.sids[ch]] if ch in self.sids else [], "market_tickers": chunk, "action": "add_markets"}})
                await asyncio.sleep(0.05)
        await self._send({"id": self._next_id(), "cmd": "subscribe", "params": {"channels": ["market_lifecycle_v2"]}})
        self._subscribed = set(tickers)

    async def _update(self, action: str, tickers: list[str]) -> None:
        for ch in ("orderbook_delta", "trade", "ticker"):
            sid = self.sids.get(ch)
            if sid is None:
                continue
            for i in range(0, len(tickers), MAX_TICKERS_PER_COMMAND):
                chunk = tickers[i:i + MAX_TICKERS_PER_COMMAND]
                await self._send({"id": self._next_id(), "cmd": "update_subscription", "params": {"sids": [sid], "market_tickers": chunk, "action": action}})
                await asyncio.sleep(0.05)

    async def request_snapshot(self, tickers: Optional[list[str]] = None) -> None:
        sid = self.sids.get("orderbook_delta")
        if sid is None or self._ws is None:
            return
        tk = list(tickers if tickers is not None else self._subscribed)
        for i in range(0, len(tk), MAX_TICKERS_PER_COMMAND):
            await self._send({"id": self._next_id(), "cmd": "update_subscription",
                              "params": {"sids": [sid], "market_tickers": tk[i:i + MAX_TICKERS_PER_COMMAND], "action": "get_snapshot"}})

    def set_tickers(self, tickers: set[str]) -> None:
        if tickers != self.tickers:
            self.tickers = set(tickers)
            self._desired_dirty.set()

    def stop(self) -> None:
        self._stop = True

    # ---- loop -------------------------------------------------------------------------------
    async def run(self) -> None:
        import websockets
        backoff = 1.0
        while not self._stop:
            headers = self.creds.sign_headers() if self.creds else {}
            self.conn_gen += 1
            try:
                async with websockets.connect(self.url, additional_headers=headers, open_timeout=10, ping_interval=None, max_size=16 * 1024 * 1024) as ws:
                    self._ws = ws
                    self.sids = {}
                    self.seqs = SeqState()
                    self.last_rx_mono = time.monotonic()
                    await self.on_conn("connected", {"conn_gen": self.conn_gen})
                    backoff = 1.0
                    await self._subscribe_all(sorted(self.tickers))
                    self._desired_dirty.clear()
                    ka = asyncio.create_task(self._keepalive(ws))
                    try:
                        await self._recv_loop(ws)
                    finally:
                        ka.cancel()
            except Exception as exc:  # noqa: BLE001 - any transport failure reconnects
                self.reconnects += 1
                await self.on_conn("disconnected", {"conn_gen": self.conn_gen, "error": type(exc).__name__, "detail": str(exc)[:200]})
                self._ws = None
                if self._stop:
                    break
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2)

    async def _keepalive(self, ws) -> None:
        """Client ping every 10 s; a pong proves the connection is alive even when books are quiet."""
        while not self._stop:
            await asyncio.sleep(10.0)
            try:
                pong = await ws.ping()
                await asyncio.wait_for(pong, timeout=10.0)
                self.last_rx_mono = time.monotonic()
            except Exception:  # noqa: BLE001 - the recv loop's idle check will reconnect
                return

    async def _recv_loop(self, ws) -> None:
        while not self._stop:
            if self._desired_dirty.is_set():
                self._desired_dirty.clear()
                add = sorted(self.tickers - self._subscribed)
                rem = sorted(self._subscribed - self.tickers)
                if add:
                    if not self.sids:
                        await self._subscribe_all(sorted(self.tickers))
                    else:
                        await self._update("add_markets", add)
                if rem and self.sids:
                    await self._update("delete_markets", rem)
                self._subscribed = set(self.tickers)
            try:
                text = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except asyncio.TimeoutError:
                if time.monotonic() - self.last_rx_mono > 45.0:
                    raise ConnectionError("idle 45s")
                continue
            now_wall, now_mono = time.time_ns(), time.monotonic_ns()
            self.last_rx_mono = time.monotonic()
            self.frames += 1
            if isinstance(text, bytes):
                text = text.decode("utf-8", errors="replace")
            try:
                await self.on_raw(text, now_wall, now_mono)
            except Exception as exc:  # noqa: BLE001 - a consumer failure must never drop the market-data connection
                self.consumer_errors += 1
                if self.consumer_errors <= 3 or self.consumer_errors % 1000 == 0:
                    self.log(f"KALSHI_WS on_raw error #{self.consumer_errors}: {type(exc).__name__}: {str(exc)[:200]}")
            # minimal protocol bookkeeping (sids, seq gaps) — the engine does the rest
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                continue
            t = obj.get("type")
            if t == "subscribed":
                m = obj.get("msg") or {}
                if m.get("channel") and m.get("sid") is not None:
                    self.sids[m["channel"]] = m["sid"]
            elif t in ("orderbook_snapshot", "orderbook_delta", "trade", "ticker", "ok"):
                st = self.seqs.observe(obj.get("sid"), obj.get("seq"))
                if st == "GAP":
                    self.gaps += 1
                    await self.on_conn("gap", {"conn_gen": self.conn_gen, "sid": obj.get("sid"), "seq": obj.get("seq")})
                    if obj.get("sid") == self.sids.get("orderbook_delta"):
                        await self.request_snapshot()
            elif t == "error":
                await self.on_conn("error", {"conn_gen": self.conn_gen, "msg": obj.get("msg")})
