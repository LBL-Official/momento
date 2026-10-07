"""``python -m tfx.study``: raw tapes + match metadata -> ledgers -> aggregate_results.json -> the seven reports.

Deterministic: the same raw bytes and the same frozen code produce byte-identical ledgers. Reads the archive root only;
writes only into the study directory. If ``FREEZE.json`` is absent every observation is PRE_STUDY_EXPLORATORY (the safe
default: nothing can leak into the clean sample before the freeze exists).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from . import aggregate as AG
from . import audit as AU
from . import classify as CL
from . import config as C
from . import freeze as FZ
from . import ledger as LG
from . import reports as RP
from .match_engine import iso_ns
from .runner import load_specs, process_root

NEVER_NS = 2 ** 62


def _atomic_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n")
    os.replace(tmp, path)


def static_invariants(study_dir: Path) -> dict:
    inv = {}
    v = FZ.verify(study_dir)
    inv["freeze_intact"] = {"ok": (not v.get("frozen")) or v.get("ok", False),
                            "detail": json.dumps({k: v.get(k) for k in ("frozen", "changed", "missing", "added", "unlogged")})}
    # this module names the forbidden tokens, so it is the one file excluded from its own scan
    src = "\n".join(p.read_text() for p in (study_dir / "src" / "tfx").glob("*.py") if p.name != "study.py")
    bad = [t for t in ("create_order", "submit_order", "amend_order", "/portfolio/orders", "portfolio/orders",
                       "kalshi.com/trade-api/v2/portfolio", "KALSHI-ACCESS-SIGNATURE", "KALSHI-ACCESS-KEY", "KALSHI-ACCESS-TIMESTAMP",
                       "from cryptography", "import rsa", "import hmac", "method=\"POST\"", "requests.post", "\"POST\"") if t in src]
    inv["no_order_or_signing_code_in_study_source"] = {"ok": not bad, "detail": ",".join(bad)}
    inv["frozen_parameters_hash"] = {"ok": True, "detail": C.frozen_hash()}
    tr = study_dir / "tests_summary.json"
    if tr.exists():
        try:
            t = json.loads(tr.read_text())
            inv["all_tests_pass"] = {"ok": t.get("failed", 1) == 0 and t.get("passed", 0) > 0, "detail": json.dumps(t)}
        except ValueError:
            inv["all_tests_pass"] = {"ok": False, "detail": "unreadable tests_summary.json"}
    else:
        inv["all_tests_pass"] = {"ok": False, "detail": "tests_summary.json missing: run tools/run_all.sh"}
    return inv


def persist_checkpoints(study_dir: Path, ex_sorted: list[dict], agg: dict) -> dict:
    """A checkpoint, once reached, is written once and never altered. Later runs verify the first N trades are unchanged."""
    d = study_dir / "checkpoints"
    d.mkdir(exist_ok=True)
    out = {}
    for n, cur in agg["checkpoints"].items():
        if cur.get("status") == "NOT_YET_VALID":          # amendment 8: only written once every earlier-candidate signal is resolved
            out[n] = {"ok": True, "detail": f"{cur.get('status')}: not written yet ({cur.get('unresolved_earlier_candidates')} earlier-candidate signals unresolved)"}
            continue
        p = d / f"checkpoint_{n}.json"
        sig = hashlib.sha256(json.dumps([[r["match_id"], r["barrier_outcome"], r["net_pnl_usd"]] for r in ex_sorted[:int(n)]],
                                        sort_keys=True).encode()).hexdigest()
        if p.exists():
            old = json.loads(p.read_text())
            out[n] = {"ok": old.get("trades_sha256") == sig, "detail": "first-N trades " + ("unchanged" if old.get("trades_sha256") == sig else "CHANGED")}
        else:
            _atomic_json(p, {**cur, "trades_sha256": sig, "frozen_at": datetime.now(timezone.utc).isoformat()})
            AU.write(study_dir, f"checkpoint_{n}")                 # seeded, stratified manual-audit sample for this checkpoint
            out[n] = {"ok": True, "detail": "checkpoint written (first time reached); audit sample written"}
    return out


def run_study(root: str | Path, out_dir: str | Path, *, include_open: bool = False,
              study_start_ns: int | None = None, quiet: bool = False) -> dict:
    root, out = Path(root), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fz = FZ.read_freeze(out)
    if study_start_ns is None:
        study_start_ns = fz["study_start_ns"] if fz else NEVER_NS
    specs = load_specs(root)
    results, stats = process_root(root, specs, study_start_ns, include_open=include_open)
    matches = [r.match_row for r in results]
    signals = [r.signal_row for r in results if r.signal_row]
    capacity = [c for r in results for c in r.capacity_rows]
    trades = [r.trade_row for r in results if r.trade_row]
    for lst, key in ((matches, "match_id"), (signals, "candidate_ns"), (capacity, "match_id"), (trades, "candidate_ts")):
        lst.sort(key=lambda r: (str(r.get(key)), str(r.get("config", ""))))
    LG.write_rows(matches, out / "match_ledger.parquet")
    LG.write_rows(signals, out / "signal_ledger.parquet")
    LG.write_rows(trades, out / "trade_ledger.parquet")
    LG.write_rows(capacity, out / "capacity_ledger.parquet")
    # aggregate from the ledgers AS WRITTEN (so the reports reconcile with the files, not with in-memory objects)
    m_r, s_r, c_r = (LG.read_rows(out / f"{n}_ledger.parquet") for n in ("match", "signal", "capacity"))
    agg = AG.aggregate(m_r, s_r, c_r)
    inv = AG.check_invariants(m_r, s_r, c_r, agg)
    again = AG.aggregate(LG.read_rows(out / "match_ledger.parquet"), LG.read_rows(out / "signal_ledger.parquet"),
                         LG.read_rows(out / "capacity_ledger.parquet"))
    inv["aggregate_reconciles_with_ledgers"] = {"ok": json.dumps(agg, sort_keys=True, default=str) == json.dumps(again, sort_keys=True, default=str), "detail": ""}
    prim = [s for s in s_r if s.get("in_signal_primary")]
    ex, _ = AG.exec_sample(prim)
    ex_sorted = sorted(ex, key=lambda r: r["candidate_ts"])
    for n, v in persist_checkpoints(out, ex_sorted, agg).items():
        inv[f"checkpoint_{n}_stable"] = v
    inv.update(static_invariants(out))
    meta = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "tfx_version": __version__,
            "data_through": iso_ns(stats.get("last_wall_ns") or None), "study_start_utc": (fz or {}).get("study_start_utc"),
            "git_hash": (fz or {}).get("git_head_at_freeze"), "frozen_hash": C.frozen_hash(),
            "tier_mapping_version": CL.MAPPING_VERSION, "tape_stats": {k: v for k, v in stats.items() if not k.startswith(("q_", "ctl_", "kind_", "unclassified_"))},
            "stream_counters": {k: v for k, v in stats.items() if k.startswith("q_")}}
    freeze_commit = out / "FREEZE_COMMIT.txt"
    if freeze_commit.exists():
        meta["freeze_commit"] = freeze_commit.read_text().strip().splitlines()[0]
    extra_cov = None
    audit = root / "metadata" / "audit_missed.jsonl"
    if audit.exists():
        rows = [json.loads(l) for l in audit.read_text().splitlines() if l.strip()]
        extra_cov = {"audits": len(rows), "missed_events": sorted({e for r in rows for e in r.get("missed", [])})[:200]}
    doc = {"meta": meta, "aggregate": agg, "invariants": inv}
    _atomic_json(out / "aggregate_results.json", doc)
    RP.write_all(out, agg, meta, inv, extra_cov)
    if not quiet:
        print(f"matches {len(matches)}  signals {len(signals)}  primary {agg['samples']['signals_primary']}  "
              f"exec-realistic {agg['samples']['execution_realistic']}  conclusion {agg['conclusion']['label']}")
        bad = [k for k, v in inv.items() if not v["ok"]]
        if bad:
            print("INVARIANTS NOT OK:", ", ".join(bad))
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tennis FIRST80 85/65 study: tapes -> ledgers -> reports (SHADOW only).")
    ap.add_argument("--root", default=os.environ.get("MOMENTO_TENNIS_ROOT", str(Path.home() / "MomentoArchive" / "tennis-2026-27")))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--include-open", action="store_true", help="also read unsealed (.mkt.open) segments (live monitoring)")
    ap.add_argument("--study-start-utc", help="override FREEZE.json (testing only; never for the clean sample)")
    a = ap.parse_args(argv)
    ns = None
    if a.study_start_utc:
        ns = int(datetime.fromisoformat(a.study_start_utc.replace("Z", "+00:00")).timestamp() * 1e9)
    run_study(a.root, a.out, include_open=a.include_open, study_start_ns=ns)
    return 0


if __name__ == "__main__":
    sys.exit(main())
