"""Summarise matrix_replay's cell_rows.jsonl into REPLAY_MATRIX.json / .md (per-cell served/total, errors, deadline stats, honest status).

Status rule (fixed before reading results): VALIDATED_MECHANICS = serves >= 98 % of the decisions of its games, 0 exceptions, 0 late forecasts, 0 PIT refusals,
and fewer than half of its forecasts self-declared DEGRADED; DEGRADED = serves >= 50 % but misses one of those, or most forecasts are self-declared DEGRADED;
NOT_RUNNABLE = serves < 50 % or all-error. Runnable is not validated: the descriptive scores below are not skill evidence.
    python -m lcommon.matrix_analyze <cell_rows.jsonl> <out_prefix>
"""
from __future__ import annotations
import collections, json, sys
import numpy as np
from .analyze import ll, boot


def main(src, prefix):
    rows = [json.loads(x) for x in open(src)]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["cell"]].append(r)
    per_game = collections.defaultdict(int)
    for r in rows:
        per_game[r["gid"]] = max(per_game[r["gid"]], len(r["outs"]))
    cells = {}
    for c, rs in sorted(by.items()):
        exp = sum(per_game[r["gid"]] for r in rs)
        outs = [(r, o) for r in rs for o in r["outs"]]
        served = len(outs)
        err = [r for r in rs if r.get("error")]
        late = sum(r.get("late", 0) for r in rs)
        pit = sum(r.get("pit_refused", 0) for r in rs)
        un = collections.Counter()
        for r in rs:
            un.update(r.get("unavail") or {})
        deg = sum(1 for _, o in outs if o["status"] == "DEGRADED")
        rt = np.array([o["runtime_s"] for _, o in outs]) if outs else np.array([0.0])
        st = np.array([r["start_s"] for r in rs if "start_s" in r]) if any("start_s" in r for r in rs) else np.array([0.0])
        flags = collections.Counter(f for _, o in outs for f in o["flags"])
        o_ = {"games": len({r["gid"] for r in rs}), "decisions_expected": exp, "served": served, "served_share": served / max(exp, 1), "exceptions": len(err),
              "exception_examples": sorted({r["error"] for r in err})[:3], "late": late, "pit_refused": pit, "unavailable": dict(un), "degraded_share": deg / max(served, 1),
              "deadline": {"p50_s": float(np.percentile(rt, 50)), "p95_s": float(np.percentile(rt, 95)), "max_s": float(rt.max()), "on_time_share": float(np.mean([bool(o["on_time"]) for _, o in outs])) if outs else None,
                           "adapter_start_p95_s": float(np.percentile(st, 95)), "start_includes": "contract completion, player table, L1 kernel build"},
              "derived_inputs": sorted({d for r in rs for d in (r.get("derived") or [])}), "l1_kernel": sorted({r["l1_kernel"] for r in rs if r.get("l1_kernel")}),
              "top_flags": dict(flags.most_common(6))}
        if c.endswith("L5"):
            o_["market_informed_share"] = float(np.mean([o.get("channel") == "market_informed" for _, o in outs])) if outs else 0.0
        if outs:
            y = np.array([r["y_home"] for r, _ in outs]); p = np.array([o["p"] for _, o in outs]); b = np.array([r["p_pregame"] for r, _ in outs]); g = np.array([r["gid"] for r, _ in outs])
            d = ll(p, y) - ll(b, y)
            lo, hi = boot(d, g, reps=200)
            o_["scores"] = {"logloss": float(ll(p, y).mean()), "logloss_pregame_of_this_M": float(ll(b, y).mean()), "dlogloss_vs_own_pregame": float(d.mean()), "ci95": [lo, hi]}
        s = o_["served_share"]
        if s >= 0.98 and not err and not late and not pit:
            status = "DEGRADED" if o_["degraded_share"] > 0.5 else "VALIDATED_MECHANICS"
        elif s >= 0.5:
            status = "DEGRADED"
        else:
            status = "NOT_RUNNABLE"
        o_["status"] = status
        cells[c] = o_
    out = {"schema": "ncaab-live-replay-matrix/1", "n_cells": len(cells), "cells": cells}
    json.dump(out, open(prefix + ".json", "w"), indent=1, sort_keys=True)
    Ls, Ms = [f"L{i}" for i in range(1, 9)], [f"M{i}" for i in range(1, 9)]
    short = {"VALIDATED_MECHANICS": "VALIDATED_MECH", "DEGRADED": "DEGRADED", "NOT_RUNNABLE": "NOT_RUNNABLE"}
    md = ["| M \\ L | " + " | ".join(Ls) + " |", "|---|" + "---|" * 8]
    for m in Ms:
        md.append(f"| **{m}** | " + " | ".join(short[cells[f"{m}x{l}"]["status"]] + f" ({cells[f'{m}x{l}']['served']}/{cells[f'{m}x{l}']['decisions_expected']})" if f"{m}x{l}" in cells else "-" for l in Ls) + " |")
    md += ["", "| cell | games | served/expected | exceptions | late | p95 s | max s | degraded | derived inputs | dlogloss vs own pregame |", "|---|---|---|---|---|---|---|---|---|---|"]
    for c, o in cells.items():
        sc = o.get("scores", {})
        md.append(f"| {c} | {o['games']} | {o['served']}/{o['decisions_expected']} | {o['exceptions']} | {o['late']} | {o['deadline']['p95_s']:.2f} | {o['deadline']['max_s']:.2f} | {o['degraded_share']:.2f} | "
                  f"{','.join(o['derived_inputs']) or '-'} | {sc.get('dlogloss_vs_own_pregame', float('nan')):+.3f} |")
    open(prefix + ".md", "w").write("\n".join(md) + "\n")
    print("\n".join(md[:11]))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
