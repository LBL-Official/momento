"""``python -m roller.nba_rv_theory <command>``: run | selftest | status | replay | bench | derive."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from roller.nba_rv_theory import BOT_ID, ENGINE_VERSION, LIVE_EXECUTION, MODE
from roller.nba_rv_theory.config import load_config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="nba-rv-theory")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the SHADOW service")
    r.add_argument("--max-seconds", type=float, default=None)
    sub.add_parser("selftest", help="safety barriers + import scan")
    s = sub.add_parser("status", help="print status.json")
    s.add_argument("--path", default=None)
    rp = sub.add_parser("replay", help="deterministic replay of a recorded day")
    rp.add_argument("--root", required=True)
    rp.add_argument("--day", required=True)
    rp.add_argument("--out", default=None)
    sub.add_parser("bench", help="fast-path micro benchmark")
    sm = sub.add_parser("summary", help="prospective-results summary of a store (stdlib only)")
    sm.add_argument("--root", default=None)
    sm.add_argument("--days", nargs="*", default=None)
    dv = sub.add_parser("derive", help="parquet projections of a store day (needs pyarrow)")
    dv.add_argument("--root", required=True)
    dv.add_argument("--day", required=True)
    dv.add_argument("--out", required=True)
    rd = sub.add_parser("report", help="daily/season research report (MODEL_CALIBRATION, MICROSTRUCTURE, EXECUTION)")
    rd.add_argument("--root", default=None)
    rd.add_argument("--days", nargs="*", default=None)
    rd.add_argument("--label", default="daily")
    rd.add_argument("--out", default=None)
    rd.add_argument("--summary-to", default=None, help="also write a concise summary json (e.g. the state dir for the desk)")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    if args.cmd == "selftest":
        from roller.nba_rv_theory.safety import self_test
        from roller.nba_rv_theory.model import active_model_version
        print(json.dumps({"bot_id": BOT_ID, "mode": MODE, "live_execution": LIVE_EXECUTION, "engine": ENGINE_VERSION, "model": active_model_version(cfg.model),
                          "calibration": {"version": cfg.model.calibration_version, "hash": cfg.model.calibration_hash, "file": cfg.model.calibration_file},
                          "safety": self_test(), "config_fingerprint": cfg.engine_fingerprint()}, indent=1))
        return 0
    if args.cmd == "status":
        p = Path(args.path or (Path(cfg.state_dir) / "status.json"))
        print(p.read_text() if p.exists() else "{}")
        return 0
    if args.cmd == "replay":
        from roller.nba_rv_theory.replay import compare, replay_day
        rep = replay_day(args.root, args.day, cfg, out_root=args.out)
        diff = compare(rep["recorded"], rep["replayed"])
        print(json.dumps({**rep, "diff": diff, "deterministic": not diff}, indent=1))
        return 0 if not diff else 2
    if args.cmd == "summary":
        from roller.nba_rv_theory.summary import summarize
        print(json.dumps(summarize(args.root or cfg.store_root, args.days), indent=1, default=str))
        return 0
    if args.cmd == "report":
        from roller.nba_rv_theory.analysis import write_report
        root = args.root or cfg.store_root
        out = args.out or str(Path(root).parent / "reports")
        res = write_report(root, out, args.days, args.label)
        if args.summary_to:
            Path(args.summary_to).write_text(json.dumps(res["summary"], indent=1, default=str))
        print(json.dumps(res, indent=1, default=str))
        return 0
    if args.cmd == "derive":
        from roller.nba_rv_theory.derive import derive_day
        print(json.dumps(derive_day(args.root, args.day, args.out), indent=1))
        return 0
    if args.cmd == "bench":
        import pytest  # noqa: F401
        from tests import test_nba_rv_theory_safety_replay as t
        t.test_fast_path_latency_benchmark()
        return 0
    if args.cmd == "run":
        from roller.nba_rv_theory.safety import assert_shadow
        assert_shadow()
        from roller.nba_rv_theory.service import main_run
        return main_run(cfg, args.max_seconds)
    return 1


if __name__ == "__main__":
    sys.exit(main())
