"""Per-component nine-field status table for M1-M8, L1-L8 and the 64 pairings (NBA parity: docs/v1/release/COMPONENT_STATUS.md).
Fields: specification, implementation, data_support, training, calibration, evaluation, integration, prospective_operation, production_approval.
Rules (same as the NBA generator): IMPLEMENTED != VERIFIED; RECORDED(<repo path or measured value>) cites existing repo evidence; NOT_RECORDED = no repo evidence
found (not a negative finding); production approval is NOT_DECIDED for every component. Numbers are read from the evidence files, never typed.
  python tools/component_status.py [--out-dir ../docs]   -> SM_V1_COMPONENT_STATUS.{md,json}"""
import argparse, glob, json, os, sys  # noqa: E401
from pathlib import Path

HERE = Path(__file__).resolve()
MACH = HERE.parents[2]                       # ncaab/machine
REPO = HERE.parents[4]
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(MACH))
os.environ.setdefault("NCAAB_MACHINE_DATA", "/tmp/ncaab_component_status")


def rel(p) -> str:
    return str(Path(p).resolve().relative_to(REPO))


def rec(*paths, note=""):
    ok = []
    for p in paths:
        ok += sorted(glob.glob(str(MACH / p))) if any(c in p for c in "*?[") else ([str(MACH / p)] if (MACH / p).exists() else [])
    if not ok:
        return "NOT_RECORDED"
    return "RECORDED(" + ", ".join(rel(x) for x in ok[:4]) + (f"; {note}" if note else "") + ")"


def load(p):
    f = MACH / p
    return json.loads(f.read_text()) if f.exists() else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(MACH / "docs"))
    a = ap.parse_args()
    from ncaab_machine import registry as REG
    reg = REG.get()
    cmp_ = load("docs/V1_MODEL_COMPARISON.json")
    mx = load("docs/V1_MATRIX_RESULT.json")
    sh = Path(os.environ.get("NCAAB_MACHINE_DATA", "")) / "shadow" / "model_forecasts.jsonl"
    shadow_n = {}
    if sh.exists():
        for line in sh.read_text().splitlines():
            r = json.loads(line)
            shadow_n[r["model_id"]] = shadow_n.get(r["model_id"], 0) + 1
    out = {"contract": "ncaab-component-status/1.0", "rules": ["IMPLEMENTED != VERIFIED", "RECORDED(...) cites an existing repo path or a measured value", "NOT_RECORDED = no repo evidence found, not a negative finding",
                                                              "production approval NOT_DECIDED for every component"], "models": {}, "frameworks": {}, "pairings": {}}
    for i in range(1, 9):
        m = f"M{i}"
        mod = reg.models.get(m)
        impl = f"registry_status={mod.status}; version={mod.version}" if mod else "NOT_REGISTERED"
        d = {}
        d["specification"] = rec(f"docs/models/{m}.md") if i > 1 else rec("README.md", "docs/V1_RUNTIME.md")
        d["implementation"] = impl + ("; " + rec(f"m{i}/model.py") if i > 1 else "; " + rec("backend/ncaab_machine/runner.py", "backend/ncaab_machine/engine.py"))
        cm = (cmp_ or {}).get("models", {}).get(m)
        d["data_support"] = (f"RECORDED(docs/V1_MODEL_COMPARISON.json: scored {cm['n_scored']}/{cm['n_games_attempted']} finished games, cold_start {cm['cold_start_count']})" if cm else "NOT_RECORDED")
        d["training"] = (rec("releases/ncaab-machine-mcs1/REGISTRY.json", "releases/ncaab-machine-mcs1/coefficients/*.json") if i == 1 else
                         rec(f"m{i}/artifacts/*.json", f"docs/models/validation/*{m.lower()}*", f"docs/models/evidence/*{m.lower()}*"))
        d["calibration"] = rec("docs/models/CALIBRATION.md", "docs/models/COLDSTART_AND_CALIBRATION.md") if i > 1 else "NOT_RECORDED"
        d["evaluation"] = (f"RECORDED(docs/V1_MODEL_COMPARISON.json: Brier {cm['metrics']['brier']:.4f} on {cm['metrics']['n']} games, chronological PIT, 2026-11)" if cm and cm["metrics"].get("n") else "NOT_RECORDED")
        cells = [c for c in (mx or {}).get("cells", {}).values() if c["m"] == m]
        d["integration"] = (f"RECORDED(docs/V1_MATRIX_RESULT.json: {sum(c['status'] == 'RUNS' for c in cells)}/8 live cells RUN on {mx['n_games']} real games)" if mx else "NOT_RECORDED")
        d["prospective_operation"] = f"RECORDED(shadow store: {shadow_n[m]} frozen forecasts)" if shadow_n.get(m) else "NOT_RECORDED"
        d["production_approval"] = "NOT_DECIDED"
        out["models"][m] = d
    for i in range(1, 9):
        l = f"L{i}"
        ad = reg.live.get(l)
        d = {}
        d["specification"] = rec("docs/live/LIVE_METHODS.md")
        d["implementation"] = (f"registry_status={ad.status}; version={ad.version}; declared_pairs={list(ad.pairs_with)}" if ad else "NOT_REGISTERED") + "; " + rec(f"l{i}/method.py")
        d["data_support"] = rec("lcommon/constants_dev.json", "docs/live/LIVE_POLLER_SPEC.md", note="constants fitted on 2026-27 DEV PBP; live receipt times need the poller")
        d["training"] = rec(f"l{i}/artifacts/*.json", f"l{i}/fit.py") if i in (6, 8) else rec("lcommon/constants_dev.json")
        d["calibration"] = rec("l8/artifacts/l8_models.json") if i == 8 else "NOT_RECORDED"
        d["evaluation"] = rec("docs/live/REPLAY_2026-12-03.md", "docs/live/replay_results.json", "docs/live/direct_eval.json") if i != 1 else rec("docs/live/REPLAY_2026-12-03.md", "docs/live/replay_results.json")
        cells = [c for c in (mx or {}).get("cells", {}).values() if c["l"] == l]
        d["integration"] = (f"RECORDED(docs/V1_MATRIX_RESULT.json: {sum(c['status'] == 'RUNS' for c in cells)}/8 model cells RUN on {mx['n_games']} real games; max update {max((c['deadline']['max_s'] or 0) for c in cells if 'deadline' in c):.2f}s vs 105s)" if mx else "NOT_RECORDED")
        d["prospective_operation"] = "NOT_RECORDED"
        d["production_approval"] = "NOT_DECIDED"
        out["frameworks"][l] = d
    for m in range(1, 9):
        for l in range(1, 9):
            k = f"M{m}xL{l}"
            c = (mx or {}).get("cells", {}).get(k)
            d = {"specification": rec("docs/live/PAIRING_TABLE.md"),
                 "implementation": (f"matrix_status={c['status']}; declared={c['declared']}" if c else "NOT_RECORDED"),
                 "data_support": (f"RECORDED(docs/V1_MATRIX_RESULT.json: served {c['served']}/{c['total']} games)" if c else "NOT_RECORDED"),
                 "training": "INHERITED_FROM_COMPONENTS", "calibration": "INHERITED_FROM_COMPONENTS",
                 "evaluation": ("evidence_class=MECHANICS_REPLAY (stored plays, reconstructed receipt times; not skill)" if c and c["status"] in ("RUNS", "PARTIAL") else
                                f"evidence_class=NONE ({c['status']})" if c else "NOT_RECORDED"),
                 "integration": (f"matrix_status={c['status']}; errors={c.get('errors', [])[:1]}" if c else "NOT_RECORDED"),
                 "prospective_operation": "NOT_RECORDED", "production_approval": "NOT_DECIDED"}
            out["pairings"][k] = d
    od = Path(a.out_dir)
    (od / "SM_V1_COMPONENT_STATUS.json").write_text(json.dumps(out, indent=1))
    F = ["specification", "implementation", "data_support", "training", "calibration", "evaluation", "integration", "prospective_operation", "production_approval"]
    L = ["# SM V1 NCAAB per-component status (nine fields; generated by tools/component_status.py - do not edit by hand)", ""] + [f"- {r}" for r in out["rules"]] + [""]
    for title, key in (("models (8)", "models"), ("frameworks (8)", "frameworks"), ("pairings (64)", "pairings")):
        L += [f"## {title}", "", "| id | " + " | ".join(F) + " |", "|---|" + "---|" * len(F)]
        for k, d in out[key].items():
            L.append(f"| {k} | " + " | ".join(str(d[f]).replace("|", "/") for f in F) + " |")
        L.append("")
    (od / "SM_V1_COMPONENT_STATUS.md").write_text("\n".join(L))
    print("wrote", od / "SM_V1_COMPONENT_STATUS.md", "mx" if mx else "(no matrix result yet)")


if __name__ == "__main__":
    main()
