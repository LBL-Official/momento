"""End to end: synthetic multi-match tape -> metadata -> replay -> engine -> ledgers -> aggregate -> reports -> replay CLI."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import tfx  # noqa: F401
from tapekit import NS, TapeKit
from tfx import config as C
from tfx import ledger as LG
from tfx import replay_cli, study
from tfx.spec import MatchSpec


def spec_for(i, tag):
    ev = f"KXATPMATCH-26OCT06M{i}{tag}"
    return MatchSpec(event_ticker=ev, series="KXATPMATCH", tickers=[ev + "-AAA", ev + "-BBB"],
                     players={ev + "-AAA": f"P{i}A", ev + "-BBB": f"P{i}B"}, tour="ATP", tournament_name="ATP Shanghai",
                     round="Round Of 128", best_of=3, milestone_id=f"ms-{i}", fee_type="quadratic_with_maker_fees",
                     fee_multiplier_milli=1000)


def play(k: TapeKit, s: MatchSpec, kind: str):
    a, b = s.tickers
    ms = s.milestone_id
    k.poll(ms, "not_started")
    k.adv(0.01)
    k.snapshot(a, {76: 1000}, {78: 1000})
    k.snapshot(b, {22: 1000}, {24: 1000})
    k.quiet(90)
    k.poll(ms, "not_started")
    k.quiet(30)
    k.poll(ms, "live", "live")
    k.adv(1)
    if kind == "nosignal":
        k.bid(a, 74, 500); k.adv(5); k.poll(ms, "live", "live")
        k.quiet(300); k.lifecycle(a, "settled", "no"); k.lifecycle(b, "settled", "yes"); k.poll(ms, "closed", "finished")
        return
    # trigger 78/80 (mid 79)
    k.bid(a, 78, 1000); k.bid(a, 76, -1000); k.ask(a, 80, 1000); k.ask(a, 78, -1000)
    k.bid(b, 20, 1000); k.ask(b, 22, 1000)
    if kind == "rip":
        k.adv(0.4)
        k.bid(a, 89, 1000); k.bid(a, 78, -1000); k.ask(a, 91, 1000); k.ask(a, 80, -1000)   # escape, no print
        k.adv(2); k.poll(ms, "live", "live"); k.adv(5)
        k.lifecycle(a, "settled", "yes"); k.lifecycle(b, "settled", "no"); k.poll(ms, "closed", "finished")
        return
    k.adv(0.1)
    k.bid(a, 79, 600); k.bid(a, 78, -1000); k.ask(a, 81, 1000); k.ask(a, 80, -1000)          # mid 80 -> climb
    k.adv(0.6)
    k.trade(a, 80, 3000, "no")                                                               # fill at 80
    k.adv(0.3)
    if kind == "win":
        k.bid(a, 84, 1000); k.bid(a, 79, -600); k.ask(a, 86, 1000); k.ask(a, 81, -1000)
        k.adv(0.01); k.trade(a, 85, 4000, "yes")
        k.adv(5); k.poll(ms, "live", "live"); k.adv(5)
        k.lifecycle(a, "settled", "yes"); k.lifecycle(b, "settled", "no")
    else:                                                                                  # stop
        k.bid(a, 62, 100000); k.bid(a, 79, -600); k.ask(a, 64, 1000); k.ask(a, 81, -1000)
        k.adv(3); k.poll(ms, "live", "live"); k.adv(3)
        k.lifecycle(a, "settled", "no"); k.lifecycle(b, "settled", "yes")
    k.poll(ms, "closed", "finished")


def build_root(tmp_path):
    k = TapeKit(tmp_path / "arch")
    k.connect()
    specs = []
    for i, kind in enumerate(["win", "rip", "stop", "nosignal"]):
        s = spec_for(i, kind[:2].upper())
        specs.append((s, kind))
        play(k, s, kind)
        k.quiet(60)
    root = k.close()
    meta = root / "metadata"
    meta.mkdir(exist_ok=True)
    with open(meta / "matches.jsonl", "w") as fh:
        for s, _ in specs:
            fh.write(json.dumps({"recorded_at_ns": 1, "reason": "NEW", "spec": s.to_json()}) + "\n")
    return root, specs


def test_end_to_end_ledgers_aggregates_and_reports(tmp_path):
    root, specs = build_root(tmp_path)
    out = tmp_path / "study"
    doc = study.run_study(root, out, study_start_ns=1, quiet=True)
    agg = doc["aggregate"]
    assert agg["samples"]["matches_total"] == 4 and agg["samples"]["signals_total"] == 3
    assert agg["samples"]["signals_primary"] == 3
    sig = {r["match_id"]: r for r in LG.read_rows(out / "signal_ledger.parquet")}
    by = {s.event_ticker: sig.get(s.event_ticker) for s, _ in specs}
    assert by[specs[0][0].event_ticker]["barrier_outcome"] == "TARGET_ALL"
    assert by[specs[1][0].event_ticker]["execution_outcome"] == "NO_FILL" and by[specs[1][0].event_ticker]["rip_through_flag"]
    assert by[specs[2][0].event_ticker]["barrier_outcome"] == "STOP_ALL"
    assert by[specs[3][0].event_ticker] is None
    # the false candle win is quantified: the rip-through is a NAIVE_WIN but NO TRADE
    amb = agg["ambiguity"]
    assert amb["naive_winners"] >= 1 and amb["naive_winners_that_are_NO_TRADE"] >= 1
    assert agg["no_fill"]["RIP_THROUGH_80_NO_FILL"] == 1 and agg["no_fill"]["MISSED_WIN_NO_FILL"] == 1
    assert agg["execution"]["wins"] == 1 and agg["execution"]["losses"] == 1
    assert agg["conclusion"]["label"] == "INSUFFICIENT_DATA"
    # every report file exists and the invariants that do not depend on the freeze all pass
    for f in ("REPORT.md", "DATA_COVERAGE.md", "EXECUTION_QUALITY.md", "ORDERBOOK_ANALYSIS.md", "AMBIGUITY_REPORT.md",
              "CAPACITY_REPORT.md", "TOUR_BREAKDOWN.md", "aggregate_results.json"):
        assert (out / f).stat().st_size > 100, f
    for name, v in doc["invariants"].items():
        if name in ("all_tests_pass",):
            continue
        assert v["ok"], (name, v)
    assert "1. PROSPECTIVE COVERAGE" in (out / "REPORT.md").read_text()
    # trade ledger holds only strategy trades
    trades = LG.read_rows(out / "trade_ledger.parquet")
    assert {t["match_id"] for t in trades} == {specs[0][0].event_ticker, specs[2][0].event_ticker}


def test_study_is_deterministic_on_the_same_raw_bytes(tmp_path):
    root, _ = build_root(tmp_path)
    a, b = tmp_path / "a", tmp_path / "b"
    study.run_study(root, a, study_start_ns=1, quiet=True)
    study.run_study(root, b, study_start_ns=1, quiet=True)
    ra = LG.read_rows(a / "signal_ledger.parquet")
    rb = LG.read_rows(b / "signal_ledger.parquet")
    assert json.dumps(ra, sort_keys=True, default=str) == json.dumps(rb, sort_keys=True, default=str)


def test_no_freeze_means_everything_is_pre_study(tmp_path):
    root, _ = build_root(tmp_path)
    out = tmp_path / "study"
    doc = study.run_study(root, out, quiet=True)                   # no FREEZE.json, no override
    agg = doc["aggregate"]
    assert agg["samples"]["matches_prospective"] == 0 and agg["samples"]["signals_primary"] == 0
    assert agg["samples"]["matches_pre_study"] == 4


def test_empty_archive_renders_insufficient_data_without_crashing(tmp_path):
    out = tmp_path / "study"
    doc = study.run_study(tmp_path / "nothing", out, study_start_ns=1, quiet=True)
    assert doc["aggregate"]["conclusion"]["label"] == "INSUFFICIENT_DATA"
    assert (out / "REPORT.md").exists()


def test_replay_cli_reproduces_the_ledger_row(tmp_path, capsys):
    root, specs = build_root(tmp_path)
    out = tmp_path / "study"
    study.run_study(root, out, study_start_ns=1, quiet=True)
    (out / "FREEZE.json").write_text(json.dumps({"study_start_ns": 1, "study_start_utc": "1970-01-01T00:00:00Z"}))
    rc = replay_cli.main(["--market", specs[0][0].tickers[0], "--root", str(root), "--study-dir", str(out)])
    text = capsys.readouterr().out
    assert rc == 0 and "LEDGER COMPARISON: REPRODUCED" in text
    assert "FILL" in text and "TARGET_SUBMIT" in text
    rc = replay_cli.main(["--market", specs[1][0].event_ticker, "--root", str(root), "--study-dir", str(out)])
    text = capsys.readouterr().out
    assert rc == 0 and "NO STRATEGY TRADE" in text and "TARGET_REACHED_BEFORE_ENTRY_FILL" in text
