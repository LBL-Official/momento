"""System chaos test: the REAL collector binary against a scripted mock exchange, then the Python replay.

A 3-game slate (6 markets) with injected faults: a malformed (negative) delta on ONE market, a sequence
gap, an abrupt socket drop, and a hard SIGKILL mid-stream followed by a restart. After a clean stop the
tape must verify (hash chain across the kill), the replay must be deterministic, no row may be duplicated,
every fault must be visible as a quality row, and the replayed final book of every market must equal the
mock exchange's own ground-truth book. The collector may only ever send subscribe / unsubscribe /
update_subscription commands (no order surface).

Skipped when the collector binary has not been built.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import signal
import socket
import struct
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from momento_archive import compact as C
from momento_archive import manifest as M
from momento_archive import tape as T
from momento_archive.registry import RegistryStore

COLLECTOR_DIR = Path(__file__).resolve().parents[2] / "collector"
BINARY = next((p for p in (COLLECTOR_DIR / "target" / "release" / "momento-tape",
                           COLLECTOR_DIR / "target" / "debug" / "momento-tape") if p.exists()), None)
pytestmark = pytest.mark.skipif(BINARY is None, reason="collector binary not built")

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
ALLOWED = {"subscribe", "unsubscribe", "update_subscription"}
GAMES = [("KXNBAGAME-26OCT06AAABBB", "AAA", "BBB"), ("KXNBAGAME-26OCT06CCCDDD", "CCC", "DDD"),
         ("KXNBAGAME-26OCT06EEEFFF", "EEE", "FFF")]
TICKERS = [f"{ev}-{c}" for ev, a, b in GAMES for c in (a, b)]


# ------------------------------------------------------------------ mock exchange
class Book:
    """Ground truth: integer book per market in e4 price / hundredths qty."""

    def __init__(self):
        self.yes: dict[int, int] = {}
        self.no: dict[int, int] = {}

    def apply(self, side, price, qty):
        d = self.yes if side == "yes" else self.no
        d[price] = d.get(price, 0) + qty
        assert d[price] >= 0
        if d[price] == 0:
            del d[price]

    def top(self):
        bb = max(self.yes) if self.yes else None
        nb = max(self.no) if self.no else None
        return (bb, self.yes.get(bb), 10000 - nb if nb else None, self.no.get(nb))

    @staticmethod
    def fmt(p):
        return f"{p // 10000}.{p % 10000:04d}"

    def levels(self, side):
        d = self.yes if side == "yes" else self.no
        return [[self.fmt(p), f"{q // 100}.{q % 100:02d}"] for p, q in sorted(d.items())]


def ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def read_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf


def read_frame(sock):
    b1, b2 = read_exact(sock, 2)
    op, ln = b1 & 0x0F, b2 & 0x7F
    if ln == 126:
        ln = struct.unpack(">H", read_exact(sock, 2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", read_exact(sock, 8))[0]
    mask = read_exact(sock, 4) if b2 & 0x80 else None
    data = read_exact(sock, ln) if ln else b""
    if mask:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return op, data


def text_frame(s: str) -> bytes:
    d = s.encode()
    n = len(d)
    head = bytes([0x81])
    head += bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)
    return head + d


class Exchange:
    def __init__(self, plan):
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.plan = plan                       # callable(conn_index, Conn) run per connection
        self.books = {t: Book() for t in TICKERS}
        self.commands: list[dict] = []
        self.conns = 0
        self.frames_sent = 0
        self.stop = False
        self.rng = random.Random(11)
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def loop(self):
        self.srv.settimeout(0.2)
        while not self.stop:
            try:
                c, _ = self.srv.accept()
            except (socket.timeout, OSError):
                continue
            idx, self.conns = self.conns, self.conns + 1
            try:
                self.handshake(c)
                self.plan(idx, Conn(self, c))
            except (ConnectionError, OSError):
                pass
            finally:
                try:
                    c.close()
                except OSError:
                    pass

    def handshake(self, c):
        c.settimeout(5)
        req = b""
        while b"\r\n\r\n" not in req:
            req += c.recv(4096)
        key = next(l.split(":", 1)[1].strip() for l in req.decode().split("\r\n") if l.lower().startswith("sec-websocket-key"))
        c.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Accept: {ws_accept(key)}\r\n\r\n").encode())

    def close(self):
        self.stop = True
        self.srv.close()


class Conn:
    def __init__(self, ex: Exchange, sock):
        self.ex, self.sock = ex, sock
        self.sids: dict[str, int] = {}          # channel -> sid (shared mode)
        self.next_sid = 1
        self.seq: dict[int, int] = {}
        self.sid_markets: dict[int, list[str]] = {}
        self.sock.settimeout(0.05)

    def send(self, obj):
        self.sock.sendall(text_frame(json.dumps(obj, separators=(",", ":"))))
        self.ex.frames_sent += 1

    def pump_commands(self, quiet_s=0.4, total_s=8.0):
        """Answer every collector command until it has been quiet for ``quiet_s``."""
        t0 = last = time.time()
        got = 0
        while time.time() - t0 < total_s and (got == 0 or time.time() - last < quiet_s):
            try:
                op, data = read_frame(self.sock)
            except socket.timeout:
                continue
            if op == 8:
                raise ConnectionError("client closed")
            if op != 1:
                continue
            last = time.time()
            got += 1
            cmd = json.loads(data)
            self.ex.commands.append(cmd)
            self.handle(cmd)
        return got

    def handle(self, cmd):
        """Real-venue semantics (verified on the Kalshi demo exchange): ONE sid per channel per connection; a
        repeated subscribe extends it and is answered with ``ok`` on the existing sid; every ``ok`` carries
        sid+seq and CONSUMES a sequence number."""
        name, p = cmd.get("cmd"), cmd.get("params", {})
        if name == "subscribe":
            ch = p["channels"][0]
            mk = p.get("market_tickers") or []
            if ch in self.sids:                                      # extend the existing subscription
                sid = self.sids[ch]
                self.sid_markets[sid] += [t for t in mk if t not in self.sid_markets[sid]]
                self.ok(cmd["id"], sid, {"market_tickers": self.sid_markets[sid]})
                if ch == "orderbook_delta":
                    for t in mk:
                        self.snapshot(sid, t)
                return
            sid = self.next_sid
            self.next_sid += 1
            self.sids[ch] = sid
            self.sid_markets[sid] = list(mk)
            self.seq[sid] = 0
            self.send({"id": cmd["id"], "type": "subscribed", "msg": {"channel": ch, "sid": sid}})
            if ch == "orderbook_delta":
                for t in mk:
                    self.snapshot(sid, t)
        elif name == "update_subscription":
            sid = p["sids"][0]
            if p["action"] == "get_snapshot":
                # real venue: answered by snapshot frames that carry the command id; there is NO ok
                for t in p["market_tickers"]:
                    self.snapshot(sid, t, cmd_id=cmd["id"])
            elif p["action"] == "add_markets":
                self.ok(cmd["id"], sid, {"market_tickers": p["market_tickers"]})
                for t in p["market_tickers"]:
                    if t not in self.sid_markets[sid]:
                        self.sid_markets[sid].append(t)
                    self.snapshot(sid, t)
            else:
                self.ok(cmd["id"], sid, {})

    def ok(self, cmd_id, sid, msg):
        self.seq[sid] += 1
        self.send({"id": cmd_id, "sid": sid, "seq": self.seq[sid], "type": "ok", "msg": msg})

    def snapshot(self, sid, ticker, cmd_id=None):
        b = self.ex.books[ticker]
        if not b.yes and not b.no:                       # first time: seed a believable book
            for i in range(5):
                b.apply("yes", 4800 + i * 100, 1000 + 100 * i)
                b.apply("no", 4700 + i * 100, 900 + 100 * i)
        self.seq[sid] += 1
        frame = {"type": "orderbook_snapshot", "sid": sid, "seq": self.seq[sid],
                 "msg": {"market_ticker": ticker, "market_id": "00000000-0000-0000-0000-000000000000",
                         "yes_dollars_fp": b.levels("yes"), "no_dollars_fp": b.levels("no")}}
        if cmd_id is not None:
            frame["id"] = cmd_id
        self.send(frame)

    def delta(self, sid, ticker, *, valid=True, skip_seq=0):
        b = self.ex.books[ticker]
        rng = self.ex.rng
        side = rng.choice(["yes", "no"])
        price = rng.choice(range(4500, 5300, 100))
        have = (b.yes if side == "yes" else b.no).get(price, 0)
        qty = rng.choice([-1, 1]) * rng.randrange(1, 300)
        if have + qty < 0:
            qty = abs(qty)
        if not valid:
            qty = -(have + 500)                         # would drive the level negative: a corrupt delta
        self.seq[sid] += 1 + skip_seq
        self.send({"type": "orderbook_delta", "sid": sid, "seq": self.seq[sid],
                   "msg": {"market_ticker": ticker, "market_id": "x", "price_dollars": Book.fmt(price),
                           "delta_fp": ("-" if qty < 0 else "") + f"{abs(qty) // 100}.{abs(qty) % 100:02d}", "side": side}})
        if valid:
            b.apply(side, price, qty)
        # an invalid delta is NOT applied to the ground truth: the venue's book is unchanged

    def stream(self, n, markets=None, sid=None):
        sid = sid or self.sids["orderbook_delta"]
        for _ in range(n):
            self.delta(sid, self.ex.rng.choice(markets or self.sid_markets[sid]))

    def trades(self, n, sid):
        for i in range(n):
            self.seq[sid] += 1
            t = self.ex.rng.choice(TICKERS)
            self.send({"type": "trade", "sid": sid, "seq": self.seq[sid],
                       "msg": {"trade_id": f"{sid}-{self.seq[sid]}", "market_ticker": t, "yes_price_dollars": "0.5000",
                               "count_fp": "1.00", "taker_side": "no", "ts_ms": int(time.time() * 1000)}})


# ------------------------------------------------------------------ harness
def start_collector(root: Path, port: int, *, mode="shared", recovery="reconnect") -> subprocess.Popen:
    return subprocess.Popen([str(BINARY), "run", "--root", str(root), "--ws-url", f"ws://127.0.0.1:{port}", "--no-auth",
                             "--registry-poll-s", "1", "--no-caffeinate", "--subscription-mode", mode,
                             "--recovery-start", recovery, "--rung-timeout-s", "2"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def write_registry(root: Path):
    now = datetime.now(timezone.utc)
    games = []
    for ev, a, b in GAMES:
        games.append({"game_key": ev, "sport": "NBA", "season": "2026-27", "kalshi_event": ev, "kalshi_series": "KXNBAGAME",
                      "tickers": [f"{ev}-{a}", f"{ev}-{b}"], "state": "live", "exchange_index": 3, "away_code": a,
                      "home_code": b, "espn_game_id": None,
                      "scheduled_start_utc": (now - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "subscribe_from_utc": (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "subscribe_until_utc": (now + timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "mapping_authority": "NONE", "mapping_confidence": "UNMAPPED"})
    RegistryStore(root).write_day(now.strftime("%Y-%m-%d"), games)
    return games


def stop_collector(proc, *, kill=False):
    if kill:
        proc.send_signal(signal.SIGKILL)
    else:
        proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(25)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def game_dicts(games):
    return [dict(g, schedule_date=datetime.now(timezone.utc).strftime("%Y-%m-%d")) for g in games]


def wait_for(cond, secs=20):
    t0 = time.time()
    while time.time() - t0 < secs:
        if cond():
            return True
        time.sleep(0.1)
    return False


def final_tops(root, game):
    tabs = C.load_game_tables(root, game, names=("topbook",))
    last = {}
    for r in tabs["topbook"].to_pylist():
        last[r["ticker"]] = r
    return last


# ------------------------------------------------------------------ scenarios
def test_chaos_shared_mode_faults_kill_and_restart(tmp_path):
    state = {"kill_now": threading.Event(), "phase": {}}

    def plan(idx, c: Conn):
        c.pump_commands()
        sid = c.sids["orderbook_delta"]
        if idx == 0:
            c.stream(300)
            c.delta(sid, TICKERS[0], valid=False)                 # corrupt delta on ONE market: the collector
            c.stream(100)                                         # quarantines it and (rung = reconnect) drops
            time.sleep(3)
            raise ConnectionError("end of connection 0")
        if idx == 1:
            c.stream(200)
            c.delta(sid, TICKERS[3], skip_seq=3)                  # sequence gap
            c.stream(100)
            time.sleep(3)
            raise ConnectionError("end of connection 1")
        if idx == 2:
            c.stream(250)
            c.trades(20, c.sids["trade"])
            state["phase"][2] = True
            state["kill_now"].set()
            time.sleep(30)                                        # hold the connection until the process is killed
        if idx >= 3:
            c.stream(200)
            c.trades(10, c.sids["trade"])
            state["phase"]["final"] = True
            time.sleep(60)

    ex = Exchange(plan)
    games = write_registry(tmp_path)
    p = start_collector(tmp_path, ex.port)
    try:
        assert wait_for(state["kill_now"].is_set, 40), "scenario did not reach the kill point"
        time.sleep(0.5)
        stop_collector(p, kill=True)                                          # SIGKILL mid-stream
        p = start_collector(tmp_path, ex.port)
        assert wait_for(lambda: state["phase"].get("final"), 40), "restart did not resume capture"
        time.sleep(1.5)
        stop_collector(p)
        assert p.returncode == 0, p.stdout.read().decode()[-800:]
    finally:
        if p.poll() is None:
            p.kill()
        ex.close()

    # no order surface: only the three allowed commands were ever received
    assert ex.commands and {c["cmd"] for c in ex.commands} <= ALLOWED
    assert ex.conns >= 4

    # the tape verifies end to end: chain across rotation, SIGKILL and restart
    stream = tmp_path / "tape" / "kalshi"
    reps = T.verify_stream(stream)
    assert reps and all(r.ok for r in reps), [r.errors for r in reps if not r.ok]
    recs = [r for _, r in T.iter_records(T.list_segments(stream))]
    assert [r.rec_idx for r in recs] == list(range(len(recs)))                # contiguous: no hole, no duplicate
    evs = {json.loads(r.payload).get("ev") for r in recs if r.kind == T.KIND_QUALITY}
    assert {"PROCESS_RESTART", "WS_DISCONNECT", "MARKET_QUARANTINE", "SEQ_GAP"} <= evs, sorted(evs)
    frames = [r for r in recs if r.kind == T.KIND_WS_FRAME]
    assert len(frames) > 0.9 * ex.frames_sent - 600                           # at most a bounded tail lost at the SIGKILL

    # replay: deterministic, every fault visible, final book == the exchange's ground truth
    gs = game_dicts(games)
    results = {g["game_key"]: C.compact_game(tmp_path, g) for g in gs}
    assert all(r.status in ("WRITTEN", "REWRITTEN") and not r.errors for r in results.values()), \
        {k: (v.status, v.errors) for k, v in results.items()}
    hashes1 = {k: v.replay_hash for k, v in results.items()}
    again = {g["game_key"]: C.compact_game(tmp_path, g, force=True).replay_hash for g in gs}
    assert hashes1 == again                                                    # replay is deterministic
    quality = []
    for g in gs:
        tabs = C.load_game_tables(tmp_path, g)
        quality += [r["ev"] for r in tabs["quality_events"].to_pylist()]
        d = tabs["deltas"].to_pylist()
        assert len({r["rec_idx"] for r in d}) == len(d)                       # no duplicate rows
        assert len({(r["rec_idx"], r["ticker"], r["side"], r["price_e4"]) for r in tabs["snapshots"].to_pylist()}) \
            == tabs["snapshots"].num_rows
    assert {"SEQ_GAP", "NEGATIVE_QTY", "MARKET_QUARANTINE", "PROCESS_RESTART"} <= set(quality), sorted(set(quality))
    for g in gs:
        tops = final_tops(tmp_path, g)
        for t in g["tickers"]:
            truth = ex.books[t].top()
            row = tops[t]
            assert (row["best_bid_e4"], row["bid_qty_h"], row["best_ask_e4"], row["ask_qty_h"]) == truth, \
                (t, truth, {k: row[k] for k in ("best_bid_e4", "bid_qty_h", "best_ask_e4", "ask_qty_h", "trust")})
            assert row["trust"] == "TRUSTED"
    # a game with faults must never be classed COMPLETE
    for g in gs:
        man = M.build_manifest(tmp_path, g, replay_check=False)
        assert man["classification"] != "COMPLETE", man["classification_reasons"]
        assert man["book_class"] in ("LIVE_FULL_BOOK", "LIVE_PARTIAL_BOOK")
        assert man["snapshot_count"] >= 2                                      # at least pre-fault and resync generations


def test_chaos_in_place_get_snapshot_resync_on_the_shared_sid(tmp_path):
    """The recovery that IS possible on the real venue: all markets share one sid, so one gap makes every
    market uncertain; the collector asks for an in-place get_snapshot (no reconnect) and every market resyncs
    into a new generation. No phantom gaps from the ok replies, and the final books equal the ground truth."""
    done = threading.Event()

    def plan(idx, c: Conn):
        c.pump_commands()
        sid = c.sids["orderbook_delta"]
        c.stream(300)
        c.delta(sid, TICKERS[1], skip_seq=2)                                   # ONE gap on the shared sid
        c.stream(40)
        for _ in range(80):                                                    # answer the get_snapshot requests
            c.pump_commands(quiet_s=0.1, total_s=0.4)
        c.stream(150)
        done.set()
        time.sleep(30)

    ex = Exchange(plan)
    games = write_registry(tmp_path)
    p = start_collector(tmp_path, ex.port, recovery="get_snapshot")
    try:
        assert wait_for(done.is_set, 60), p.stdout.read(2000)
        time.sleep(1.5)
        stop_collector(p)
        assert p.returncode == 0
    finally:
        if p.poll() is None:
            p.kill()
        ex.close()
    assert {c["cmd"] for c in ex.commands} <= ALLOWED
    assert any(c["cmd"] == "update_subscription" and c["params"]["action"] == "get_snapshot" for c in ex.commands), \
        "collector never asked for an in-place snapshot after the gap"
    assert ex.conns == 1, "an in-place resync must not reconnect"
    stream = tmp_path / "tape" / "kalshi"
    assert all(r.ok for r in T.verify_stream(stream))
    recs = [r for _, r in T.iter_records(T.list_segments(stream))]
    connects = [r for r in recs if r.kind == T.KIND_WS_CTL and json.loads(r.payload).get("ev") == "connect"]
    assert len(connects) == 1 and max(r.conn_gen for r in recs) == 1
    gs = game_dicts(games)
    replay_gaps = 0
    for g in gs:
        C.compact_game(tmp_path, g)
        tabs = C.load_game_tables(tmp_path, g, names=("book_generations", "quality_events"))
        gens = tabs["book_generations"].to_pylist()
        for t in g["tickers"]:
            mine = sorted((r for r in gens if r["ticker"] == t), key=lambda r: r["gen"])
            assert [r["completeness"] for r in mine] == ["GAP_CONTAINING", "REPAIRED_RESYNC"], (t, mine)
            assert mine[-1]["start_reason"] == "RESYNC"
        replay_gaps += sum(1 for r in tabs["quality_events"].to_pylist() if r["ev"] == "SEQ_GAP" and r["source"] == "replay")
        tops = final_tops(tmp_path, g)
        for t in g["tickers"]:
            assert (tops[t]["best_bid_e4"], tops[t]["bid_qty_h"], tops[t]["best_ask_e4"], tops[t]["ask_qty_h"]) == ex.books[t].top(), t
            assert tops[t]["trust"] == "TRUSTED"
    assert replay_gaps >= 1                                                    # the injected gap is visible
    # no phantom gaps: ok replies consume a seq and are accounted for, so exactly the injected gap exists
    all_gaps = [json.loads(r.payload) for r in recs if r.kind == T.KIND_QUALITY and json.loads(r.payload).get("ev") == "SEQ_GAP"]
    assert len(all_gaps) == 1, all_gaps
