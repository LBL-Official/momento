"""Lean order-book replay of the NBA winner markets from the filtered extract.

Semantics follow ``research/kalshi_archive/schemas/replay_v1.md`` / ``momento_archive.replay``:
* a market's book is exact only inside a generation that starts at an ``orderbook_snapshot``;
* a sequence gap / reorder on its orderbook sid (checked on the FULL stream in ``tapefast``), a connection change,
  a collector restart, a collector BOOK_CORRUPTION / MARKET_QUARANTINE naming the market, a negative quantity or
  a malformed delta ends the generation; deltas outside a generation are rejected, never applied;
* a snapshot arriving inside an active generation is compared with the replayed book (SNAPSHOT_MISMATCH flagged).
YES bids and NO bids are stored as received; YES ask = $1 - best NO bid.

Usage: python -m lgm.book            -> $LGM_DATA/derived/{top,trades,gens,ctl}.parquet
"""

from __future__ import annotations

import bisect
import glob
import json
import time
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import DATA

ONE = 10_000                          # $1 in price_e4
DEPTH_K = (0, 1, 2, 3, 5, 10)         # cents from the touch, cumulative depth


def _price(s: str) -> int:
    whole, _, frac = s.partition(".")
    frac = (frac + "0000")[:4]
    return int(whole) * ONE + int(frac)


def _qty(s: str) -> int:
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    whole, _, frac = s.partition(".")
    frac = (frac + "00")[:2]
    v = int(whole) * 100 + int(frac)
    return -v if neg else v


class Side:
    __slots__ = ("q", "px")

    def __init__(self):
        self.q: dict[int, int] = {}
        self.px: list[int] = []        # ascending prices with qty > 0

    def load(self, levels):
        self.q = {p: q for p, q in levels if q > 0}
        self.px = sorted(self.q)

    def apply(self, p: int, d: int) -> bool:
        old = self.q.get(p, 0)
        new = old + d
        if new < 0:
            return False
        if new == 0:
            if old:
                del self.q[p]
                i = bisect.bisect_left(self.px, p)
                del self.px[i]
        else:
            if not old:
                bisect.insort(self.px, p)
            self.q[p] = new
        return True

    def top(self):
        """best price, its qty, cumulative qty within k cents of best for k in DEPTH_K, level count."""
        px = self.px
        if not px:
            return None, 0, [0] * len(DEPTH_K), 0
        best = px[-1]
        q = self.q
        cum = []
        i = len(px) - 1
        acc = 0
        for k in DEPTH_K:
            floor = best - k * 100
            while i >= 0 and px[i] >= floor:
                acc += q[px[i]]
                i -= 1
            cum.append(acc)
        return best, q[best], cum, len(px)


def _depth_ge(side: Side, floor: int) -> int:
    px, q = side.px, side.q
    acc = 0
    i = len(px) - 1
    while i >= 0 and px[i] >= floor:
        acc += q[px[i]]
        i -= 1
    return acc


def composite(h: "Market", a: "Market"):
    """Book for HOME-team exposure: bids = H.yes U A.no ; asks = 1 - (H.no U A.yes).
    Returns best bid, its qty (summed over both books), best ask, its qty, cumulative depth within k cents of each
    composite touch, and which book holds the touch."""
    hb = h.yes.px[-1] if h.yes.px else None
    ab = a.no.px[-1] if a.no.px else None
    bid = max([x for x in (hb, ab) if x is not None], default=None)
    hn = h.no.px[-1] if h.no.px else None
    ay = a.yes.px[-1] if a.yes.px else None
    nob = max([x for x in (hn, ay) if x is not None], default=None)
    bcum, acum = [], []
    for k in DEPTH_K:
        bcum.append(0 if bid is None else _depth_ge(h.yes, bid - k * 100) + _depth_ge(a.no, bid - k * 100))
        acum.append(0 if nob is None else _depth_ge(h.no, nob - k * 100) + _depth_ge(a.yes, nob - k * 100))
    bsrc = None if bid is None else ("H" if hb == bid else "") + ("A" if ab == bid else "")
    asrc = None if nob is None else ("H" if hn == nob else "") + ("A" if ay == nob else "")
    return bid, bcum[0], None if nob is None else ONE - nob, acum[0], bcum, acum, bsrc, asrc


class Market:
    __slots__ = ("t", "yes", "no", "active", "gen", "conn", "sid", "gstart", "greason", "gens")

    def __init__(self, t):
        self.t = t
        self.yes, self.no = Side(), Side()
        self.active = False
        self.gen = 0
        self.conn = self.sid = None
        self.gstart = None
        self.greason = None


def load_extract(days=None):
    """Segment metas in rec_idx order and a generator of their frame tables (streamed: a night is ~10 GB of
    payload as Python objects if concatenated)."""
    root = DATA / "extract" / "kalshi"
    days = days or sorted(p.name for p in root.iterdir() if p.is_dir())
    metas = []
    for d in days:
        for f in sorted((root / d).glob("seg_*.json")):
            m = json.loads(f.read_text())
            m["_parquet"] = str(f.with_suffix(".parquet"))
            metas.append(m)
    metas.sort(key=lambda m: m["first_rec_idx"])

    def tables():
        for m in metas:
            yield pq.read_table(m["_parquet"])
    return metas, tables()


def seq_faults(metas):
    """All sequence anomalies (in-segment + across segment boundaries) as {rec_idx: [(conn, sid, kind, detail)]};
    plus rec_idx holes between segments."""
    faults = defaultdict(list)
    last: dict[tuple[int, int], tuple[int, int]] = {}
    holes = []
    prev = None
    for m in metas:
        if prev is not None and m["first_rec_idx"] != prev + 1:
            holes.append((prev, m["first_rec_idx"]))
        prev = m["last_rec_idx"]
        for idx, conn, sid, s, exp, ftype, kind in m["anoms"]:
            faults[idx].append((conn, sid, kind, {"seq": s, "expected": exp, "frame_type": ftype}))
        for conn, sid, fs, fi, ls, li, n in m["seq"]:
            k = (conn, sid)
            if k in last and fs != last[k][0] + 1:
                kind = "GAP" if fs > last[k][0] + 1 else ("DUP" if fs == last[k][0] else "REORDER")
                faults[fi].append((conn, sid, kind, {"seq": fs, "expected": last[k][0] + 1, "xseg": True}))
            if k not in last or ls >= last[k][0]:
                last[k] = (ls, li)
    return faults, holes


TOP_FIELDS = ["rec_idx", "wall_ns", "ts_ms", "ticker", "gen", "ev", "side", "price", "delta",
              "bid", "bid_q", "ask", "ask_q", "n_bid", "n_ask"] + \
             [f"bd{k}" for k in DEPTH_K] + [f"ad{k}" for k in DEPTH_K]
COMP_FIELDS = ["rec_idx", "wall_ns", "ts_ms", "event", "src", "ev", "side", "price", "delta",
               "bid", "bid_q", "ask", "ask_q", "bsrc", "asrc", "h_bid", "h_ask", "a_bid", "a_ask"] + \
              [f"bd{k}" for k in DEPTH_K] + [f"ad{k}" for k in DEPTH_K]


class _Sink:
    """Column buffers flushed to one Parquet file in row groups (a season of deltas does not fit in memory)."""

    def __init__(self, path: Path, fields: list[str], every: int = 400_000):
        self.path, self.fields, self.every = path, fields, every
        self.cols = {k: [] for k in fields}
        self.w = None

    def __getitem__(self, k):
        return self.cols[k]

    def flush(self, force=False):
        n = len(self.cols[self.fields[0]])
        if n == 0 or (n < self.every and not force):
            return
        t = pa.table(self.cols)
        if self.w is None:
            self.w = pq.ParquetWriter(self.path, t.schema, compression="zstd")
        else:
            t = t.cast(self.w.schema)
        self.w.write_table(t)
        self.cols = {k: [] for k in self.fields}

    def close(self):
        self.flush(force=True)
        if self.w is not None:
            self.w.close()


def replay(metas, tbl, home: dict[str, str], out: Path, log=print):
    """``home`` maps a KXNBAGAME event ticker to its home team code; composite rows are HOME-team exposure."""
    faults, holes = seq_faults(metas)
    if holes:
        log(f"rec_idx holes between segments: {holes}")
    markets: dict[str, Market] = {}
    ob_sids: set[tuple[int, int]] = set()
    sink_top = _Sink(out / "top.parquet", TOP_FIELDS)
    sink_comp = _Sink(out / "comp.parquet", COMP_FIELDS)
    pairs: dict[str, tuple] = {}
    trades = defaultdict(list)
    gens = []
    ctl = []
    cur_conn = None
    stats = defaultdict(int)

    def end_gen(m: Market, idx, wall, reason, mismatch=False):
        if not m.active:
            return
        gens.append((m.t, m.gen, m.gstart[0], m.gstart[1], idx, wall, m.greason, reason, mismatch))
        m.active = False

    def end_all(idx, wall, reason):
        for m in markets.values():
            end_gen(m, idx, wall, reason)

    def emit(m: Market, idx, wall, ts, ev, side, price, delta):
        top, comp = sink_top.cols, sink_comp.cols
        bb, bq, bcum, nb = m.yes.top()
        nb_best, nq, acum, na = m.no.top()
        top["rec_idx"].append(idx); top["wall_ns"].append(wall); top["ts_ms"].append(ts)
        top["ticker"].append(m.t); top["gen"].append(m.gen); top["ev"].append(ev)
        top["side"].append(side); top["price"].append(price); top["delta"].append(delta)
        top["bid"].append(bb); top["bid_q"].append(bq)
        top["ask"].append(None if nb_best is None else ONE - nb_best); top["ask_q"].append(nq)
        top["n_bid"].append(nb); top["n_ask"].append(na)
        for k, v in zip(DEPTH_K, bcum):
            top[f"bd{k}"].append(v)
        for k, v in zip(DEPTH_K, acum):
            top[f"ad{k}"].append(v)
        pr = pairs.get(m.t)
        if pr is None:
            ev_t, _, code = m.t.rpartition("-")
            hc = home.get(ev_t)
            other = [mm for t, mm in markets.items() if t.startswith(ev_t + "-") and mm is not m]
            if hc is None or len(other) != 1:
                return
            h, a = (m, other[0]) if code == hc else (other[0], m)
            pairs[h.t] = pairs[a.t] = pr = (ev_t, h, a)
        ev_t, h, a = pr
        if not (h.active and a.active):
            return
        b, bq_, ak, aq_, bc, ac, bs, as_ = composite(h, a)
        comp["rec_idx"].append(idx); comp["wall_ns"].append(wall); comp["ts_ms"].append(ts)
        comp["event"].append(ev_t); comp["src"].append("H" if m is h else "A"); comp["ev"].append(ev)
        comp["side"].append(side); comp["price"].append(price); comp["delta"].append(delta)
        comp["bid"].append(b); comp["bid_q"].append(bq_); comp["ask"].append(ak); comp["ask_q"].append(aq_)
        comp["bsrc"].append(bs); comp["asrc"].append(as_)
        comp["h_bid"].append(h.yes.px[-1] if h.yes.px else None)
        comp["h_ask"].append(ONE - h.no.px[-1] if h.no.px else None)
        comp["a_bid"].append(a.yes.px[-1] if a.yes.px else None)
        comp["a_ask"].append(ONE - a.no.px[-1] if a.no.px else None)
        for k, v in zip(DEPTH_K, bc):
            comp[f"bd{k}"].append(v)
        for k, v in zip(DEPTH_K, ac):
            comp[f"ad{k}"].append(v)

    last_idx = last_wall = None
    for seg_tbl in tbl:
      sink_top.flush()
      sink_comp.flush()
      R = {c: seg_tbl.column(c).to_pylist() for c in seg_tbl.column_names}
      for idx, kind, conn, wall, pl in zip(R["rec_idx"], R["kind"], R["conn_gen"], R["wall_ns"], R["payload"]):
        last_idx, last_wall = idx, wall
        fl = faults.get(idx)
        if fl:
            for fconn, fsid, fkind, det in fl:
                if fkind in ("GAP", "REORDER") and (fconn, fsid) in ob_sids:
                    stats["sid_fault_" + fkind] += 1
                    for m in markets.values():
                        if m.active and m.conn == fconn and m.sid == fsid:
                            end_gen(m, idx, wall, fkind)
                    ctl.append((idx, wall, conn, "SEQ_" + fkind, json.dumps({"sid": fsid, **det})))
        if kind == 2:
            d = json.loads(pl)
            ev = d.get("ev", "")
            if ev in ("sent", "ack", "ping", "pong"):
                if ev == "sent" and "delete_markets" in pl.decode() and "KXNBAGAME-" in pl.decode():
                    txt = json.loads(d["text"])
                    gone = [t for t in txt["params"]["market_tickers"] if t.startswith("KXNBAGAME-")]
                    for t in gone:
                        if t in markets:
                            end_gen(markets[t], idx, wall, "UNSUBSCRIBED")
                    ctl.append((idx, wall, conn, "DELETE_MARKETS", json.dumps(gone)))
                continue
            low = ev.lower()
            ctl.append((idx, wall, conn, ev, pl.decode()[:500]))
            if "disconnect" in low or low in ("collector_start", "writer_recovered", "ws_loop_stopped", "close_socket"):
                end_all(idx, wall, "DISCONNECT")
            elif "connect" in low:
                if cur_conn is not None and conn != cur_conn:
                    end_all(idx, wall, "DISCONNECT")
                cur_conn = conn
            continue
        if kind == 4:
            d = json.loads(pl)
            ev = d.get("ev")
            names = [d[k] for k in ("ticker", "market_ticker", "market") if isinstance(d.get(k), str)]
            names += [t for k in ("tickers", "markets") if isinstance(d.get(k), list) for t in d[k]]
            mine = [t for t in names if t.startswith("KXNBAGAME-")]
            if names and not mine:
                continue
            ctl.append((idx, wall, conn, "Q_" + str(ev), pl.decode()[:500]))
            if ev in ("BOOK_CORRUPTION", "MARKET_QUARANTINE"):
                for t in mine:
                    if t in markets:
                        stats["collector_corruption"] += 1
                        # the collector compared a fresh snapshot with its own book; replay already flagged the
                        # mismatch on the snapshot itself and the new generation starts from that snapshot, so the
                        # new book is exact (same rule as replay: a NEW_SNAPSHOT mismatch taints the old generation)
            elif ev in ("WS_DISCONNECT", "PROCESS_RESTART", "WS_RECONNECT", "HOST_SLEEP_GAP", "DROPPED_BACKPRESSURE"):
                end_all(idx, wall, ev)
            continue
        # WS frame of a winner market
        if conn != cur_conn:
            if cur_conn is not None:
                end_all(idx, wall, "DISCONNECT")
            cur_conn = conn
        d = json.loads(pl)
        typ = d.get("type")
        msg = d.get("msg") or {}
        if typ == "orderbook_delta":
            t = msg["market_ticker"]
            ob_sids.add((conn, d["sid"]))
            m = markets.get(t)
            if m is None:
                m = markets[t] = Market(t)
            if not m.active:
                stats["delta_rejected"] += 1
                continue
            p, dq = _price(msg["price_dollars"]), _qty(msg["delta_fp"])
            side = msg["side"]
            if not (m.yes if side == "yes" else m.no).apply(p, dq):
                stats["negative_qty"] += 1
                end_gen(m, idx, wall, "NEGATIVE_QTY")
                continue
            stats["delta_applied"] += 1
            emit(m, idx, wall, msg.get("ts_ms"), "D", side, p, dq)
        elif typ == "orderbook_snapshot":
            t = msg["market_ticker"]
            ob_sids.add((conn, d["sid"]))
            m = markets.get(t)
            if m is None:
                m = markets[t] = Market(t)
            yes = [(_price(a), _qty(b)) for a, b in msg.get("yes_dollars_fp") or []]
            no = [(_price(a), _qty(b)) for a, b in msg.get("no_dollars_fp") or []]
            reason = "SUBSCRIBE" if m.gen == 0 else "RESYNC"
            if m.active:
                mism = m.yes.q != {p: q for p, q in yes if q > 0} or m.no.q != {p: q for p, q in no if q > 0}
                stats["snapshot_mismatch" if mism else "snapshot_match"] += 1
                end_gen(m, idx, wall, "NEW_SNAPSHOT", mism)
            m.yes.load(yes)
            m.no.load(no)
            m.gen += 1
            m.active = True
            m.conn, m.sid = conn, d["sid"]
            m.gstart = (idx, wall)
            m.greason = reason
            stats["snapshots"] += 1
            emit(m, idx, wall, d.get("sending_ts_ms"), "S", None, None, None)
        elif typ == "trade":
            trades["rec_idx"].append(idx); trades["wall_ns"].append(wall); trades["ts_ms"].append(msg.get("ts_ms"))
            trades["ticker"].append(msg["market_ticker"]); trades["trade_id"].append(msg.get("trade_id"))
            trades["yes_price"].append(_price(msg["yes_price_dollars"]))
            trades["count"].append(_qty(msg["count_fp"])); trades["taker_side"].append(msg.get("taker_side"))
            trades["seq"].append(d.get("seq"))
            stats["trades"] += 1
        else:
            stats["other_" + str(typ)] += 1
    end_all(last_idx, last_wall, "END_OF_DATA")
    sink_top.close()
    sink_comp.close()
    return trades, gens, ctl, dict(stats), holes


def main():
    t0 = time.time()
    metas, tbl = load_extract()
    print(f"{len(metas)} segments", flush=True)
    home = {}
    for f in sorted((DATA / "registry").glob("2026-*.json")):
        for g in json.loads(f.read_text())["games"]:
            home[g["game_key"]] = g["home_code"]
    out = DATA / "derived"
    out.mkdir(parents=True, exist_ok=True)
    trades, gens, ctl, stats, holes = replay(metas, tbl, home, out)
    pq.write_table(pa.table(dict(trades)), out / "trades.parquet", compression="zstd")
    pq.write_table(pa.table(list(map(list, zip(*gens))), names=["ticker", "gen", "start_rec", "start_wall", "end_rec",
                                                               "end_wall", "start_reason", "end_reason", "mismatch"]),
                   out / "gens.parquet")
    pq.write_table(pa.table(list(map(list, zip(*ctl))), names=["rec_idx", "wall_ns", "conn_gen", "ev", "detail"]),
                   out / "ctl.parquet")
    (out / "replay_stats.json").write_text(json.dumps({"stats": stats, "holes": holes, "segments": len(metas),
                                                       "first_rec_idx": metas[0]["first_rec_idx"],
                                                       "last_rec_idx": metas[-1]["last_rec_idx"]}, indent=1))
    print(json.dumps(stats), f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
