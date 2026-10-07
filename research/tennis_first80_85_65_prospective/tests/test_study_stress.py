"""Randomised stress of the whole pipeline: many random-walk matches (faults, partial fills, stops, settlements) through a real
tape -> engine -> ledgers -> aggregate -> reports. Asserts no crash and that every mechanical invariant holds."""
from __future__ import annotations

import json
import random

import pytest

import tfx  # noqa: F401
from tapekit import NS, TapeKit
from tfx import ledger as LG
from tfx import study
from tfx.spec import MatchSpec


def make_spec(i, series="KXATPMATCH", fee="quadratic_with_maker_fees", tour="ATP", name="ATP Shanghai"):
    ev = f"{series}-26OCT06R{i:03d}XX"
    return MatchSpec(event_ticker=ev, series=series, tickers=[ev + "-AAA", ev + "-BBB"],
                     players={ev + "-AAA": f"PA{i % 7}", ev + "-BBB": f"PB{i % 5}"}, tour=tour, tournament_name=name,
                     round="Round Of 32", best_of=3, milestone_id=f"ms-{i}", fee_type=fee, fee_multiplier_milli=1000)


class Book:
    """Mirror of one ticker's book in cents so the random walk emits consistent deltas."""

    def __init__(self):
        self.bids, self.asks = {}, {}


def random_match(k: TapeKit, sp: MatchSpec, rnd: random.Random, kind: str):
    a, b = sp.tickers
    ms = sp.milestone_id
    k.poll(ms, "not_started")
    k.adv(0.01)
    start = rnd.randint(45, 72)
    ba = {start - 1: 800, start - 2: 1200}
    aa = {start + 1: 700, start + 2: 1100}
    k.snapshot(a, ba, aa)
    k.snapshot(b, {100 - (start + 1): 700}, {100 - (start - 1): 800})
    k.quiet(70)
    k.poll(ms, "not_started")
    k.quiet(20)
    k.poll(ms, "started", "live")
    k.adv(1)
    bids, asks = dict(ba), dict(aa)
    mid = float(start)
    gapped = False
    for step in range(rnd.randint(40, 160)):
        k.adv(rnd.choice([0.05, 0.2, 0.5, 2.0, 8.0]))
        mid = max(8.0, min(95.0, mid + rnd.gauss(0.4 if kind == "up" else -0.2 if kind == "down" else 0.0, 2.2)))
        nb, na = int(mid) - 1, int(mid) + 1
        if nb >= na or na >= 100 or nb <= 0:
            continue
        # move the book: remove old best levels, add new ones
        for p in list(bids):
            if p != nb and rnd.random() < 0.7:
                k.bid(a, p, -bids.pop(p))
        for p in list(asks):
            if p != na and rnd.random() < 0.7:
                k.ask(a, p, -asks.pop(p))
        if nb not in bids:
            bids[nb] = rnd.randint(50, 3000)
            k.bid(a, nb, bids[nb])
        if na not in asks:
            asks[na] = rnd.randint(50, 3000)
            k.ask(a, na, asks[na])
        # crossed leftovers would corrupt the replay mirror; drop them
        for p in [p for p in bids if p >= na]:
            k.bid(a, p, -bids.pop(p))
        for p in [p for p in asks if p <= nb]:
            k.ask(a, p, -asks.pop(p))
        if rnd.random() < 0.5 and bids and asks:
            px = rnd.choice(sorted(bids)[-2:] + sorted(asks)[:2])
            k.trade(a, px, rnd.choice([5, 40, 300, 2000]), rnd.choice(["yes", "no"]))
        if rnd.random() < 0.3:
            k.poll(ms, "started", "live")
        if not gapped and rnd.random() < 0.015:                       # a rare sequence gap + resnapshot
            gapped = True
            k.seq += 1
            k.adv(1.0)
            k.snapshot(a, dict(bids), dict(asks))
            k.snapshot(b, {100 - na: 900}, {100 - nb: 900})
    k.adv(5)
    k.poll(ms, "started", "live")
    k.adv(3)
    res_a = "yes" if rnd.random() < max(0.05, min(0.95, mid / 100)) else "no"
    k.lifecycle(a, "settled", res_a)
    k.lifecycle(b, "settled", "no" if res_a == "yes" else "yes")
    k.adv(1)
    k.poll(ms, "closed", "finished")


@pytest.mark.parametrize("seed", [11, 2027])
def test_random_study_runs_clean_and_invariants_hold(tmp_path, seed):
    rnd = random.Random(seed)
    k = TapeKit(tmp_path / "arch")
    k.connect()
    specs = []
    kinds = ["up", "down", "flat", "up"]
    for i in range(36):
        series, fee, tour, name = rnd.choice([("KXATPMATCH", "quadratic_with_maker_fees", "ATP", "ATP Shanghai"),
                                              ("KXITFMATCH", "quadratic", "ITF", "M25 Falun"),
                                              ("KXATPCHALLENGERMATCH", "quadratic", "ATP Challenger", "ATP Challenger Genoa")])
        sp = make_spec(i, series, fee, tour, name)
        specs.append(sp)
        random_match(k, sp, rnd, kinds[i % 4])
        k.quiet(30)
    root = k.close()
    (root / "metadata").mkdir(exist_ok=True)
    with open(root / "metadata" / "matches.jsonl", "w") as fh:
        for sp in specs:
            fh.write(json.dumps({"recorded_at_ns": 1, "spec": sp.to_json()}) + "\n")
    out = tmp_path / "study"
    doc = study.run_study(root, out, study_start_ns=1, quiet=True)
    agg = doc["aggregate"]
    assert agg["samples"]["matches_total"] == 36
    # something must actually have been exercised
    assert agg["samples"]["signals_total"] >= 5, agg["samples"]
    for name, v in doc["invariants"].items():
        if name == "all_tests_pass":
            continue
        assert v["ok"], (name, v)
    sig = LG.read_rows(out / "signal_ledger.parquet")
    for r in sig:
        if r["strategy_trade"]:
            assert r["filled_contracts"] <= r["requested_contracts"] + 1e-9
            assert r["target_fill_qty"] + r["stop_fill_qty"] <= r["filled_contracts"] + 1e-9
            if r["net_pnl_usd"] is not None:
                assert r["net_pnl_usd"] <= r["gross_pnl_usd"] + 1e-9           # fees never help
    # every report renders and mentions the preregistered headline sections
    text = (out / "REPORT.md").read_text()
    for sec in ("PROSPECTIVE COVERAGE", "SIGNAL-LEVEL PATH", "EXECUTION-REALISTIC", "CAPACITY", "RIP-THROUGH", "MICROSTRUCTURE", "CONCLUSION"):
        assert sec in text, sec
