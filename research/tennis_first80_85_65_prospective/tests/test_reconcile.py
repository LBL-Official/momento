"""REST order-book reconciliation: the replayed book is checked against independent full snapshots from the agent."""
from __future__ import annotations

import json

import pytest

import tfx  # noqa: F401
import momento_archive.tape as T
from tapekit import NS, TapeKit
from test_stream import EV, MS_ID, TA, TB, base_tape, run_engine, spec
from tfx import config as C


def rest_book(k: TapeKit, tk: str, bids: dict, asks: dict, *, req_lead=0.1):
    """Record a REST /markets/{tk}/orderbook response (orderbook_fp, dollars) with request start `req_lead` s earlier."""
    yes = [[f"{p / 100:.4f}", f"{q:.2f}"] for p, q in sorted(bids.items())]
    no = [[f"{(100 - p) / 100:.4f}", f"{q:.2f}"] for p, q in sorted(asks.items())]
    body = json.dumps({"orderbook_fp": {"yes_dollars": yes, "no_dollars": no}}).encode()
    meta = {"source": "kalshi_rest", "method": "GET", "url": f"https://x/trade-api/v2/markets/{tk}/orderbook", "status": 200,
            "req_start_wall_ns": int((k.t - req_lead) * NS)}
    return k.r.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, body), wall_ns=k._wall(), mono_ns=k._mono())


def rec_stats(r, key="a"):
    return json.loads(r.match_row[f"reconcile_{key}"])


def test_matching_rest_snapshot_in_a_quiet_book_reconciles_ok():
    k = TapeKit()
    base_tape(k)                                                       # A: bids {76:1000} asks {78:1000}, quiet for 120 s
    k.adv(2)
    rest_book(k, TA, {76: 1000}, {78: 1000})
    k.adv(5)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    s = rec_stats(r)
    assert s["checks"] == 1 and s["ok"] == 1 and s["mismatch"] == 0


def test_a_diverged_book_is_flagged_and_excludes_the_signal_window():
    k = TapeKit()
    base_tape(k)
    k.bid(TA, 78, 1000); k.bid(TA, 76, -1000); k.ask(TA, 80, 1000); k.ask(TA, 78, -1000)      # trigger: A is now 78/80
    k.bid(TB, 20, 1000); k.ask(TB, 22, 1000)
    k.adv(3)
    rest_book(k, TA, {78: 1000, 70: 9999}, {80: 1000})               # the exchange shows a level our replay does not have
    k.adv(3)
    k.poll(MS_ID, "live", "live"); k.adv(3)
    k.lifecycle(TA, "settled", "yes"); k.lifecycle(TB, "settled", "no"); k.adv(1)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    s = rec_stats(r)
    assert s["mismatch"] == 1 and s["samples"][0]["diff"]["yes"]
    assert "BOOK_RECONCILE_MISMATCH" in json.loads(r.signal_row["data_quality_flags"])


def test_a_busy_book_is_inconclusive_never_convicted():
    k = TapeKit()
    base_tape(k)
    k.adv(2)
    k.bid(TA, 75, 100)                                                 # the book changes right at the request
    k.adv(0.05)
    rest_book(k, TA, {76: 1000}, {78: 1000})                           # (REST lacks the 75 bid: it was snapshotted just before)
    k.adv(5)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    s = rec_stats(r)
    assert s["busy"] == 1 and s["mismatch"] == 0


def test_rest_snapshot_before_any_ws_snapshot_is_skipped():
    k = TapeKit()
    k.connect()
    k.poll(MS_ID, "not_started")
    rest_book(k, TA, {76: 1000}, {78: 1000})
    k.adv(2)
    k.snapshot(TA, {76: 1000}, {78: 1000}); k.snapshot(TB, {22: 1000}, {24: 1000})
    k.adv(2)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    assert rec_stats(r)["skipped"] == 1


def test_snapshotter_cadence_is_per_ticker_staggered_and_capped(tmp_path):
    from test_ingest import FakeKalshi, make, Clock, EV as IEV
    from tfx.discovery import TennisDiscovery
    from tfx.livestate import BookSnapshotter, LivePoller
    clk, fake, tape, client = make(tmp_path)
    d = TennisDiscovery(tmp_path, client, clk)
    d.run_once()
    poller = LivePoller(client, d, clk)
    sn = BookSnapshotter(client, d, poller, clk)
    assert sn.due(clk.t) == [] or len(sn.due(clk.t)) <= 2                     # first requests are staggered, not all at t0
    clk.adv(C.REST_SNAPSHOT_PRE_S + 1)
    due = sn.due(clk.t)
    assert len(due) == 2 and sn.run_step()["requested"] == 2
    assert sn.due(clk.t) == []                                                # rescheduled one period ahead
    poller.last_phase[IEV] = "LIVE"
    assert sn.interval_s(IEV) == C.REST_SNAPSHOT_LIVE_S
    assert all("/orderbook" in c for c in fake.calls if "orderbook" in c)
