#!/usr/bin/env python3
"""Read-only: build web/ingame_chain.json (in-game remaining-score ladders per game / decision, UNCALIBRATED) from the hash chain ~/MomentoArchive/machine-markets/ingame_chain/rows.jsonl.
Every decision keeps its ladders (lines + P(X>line)) trimmed to +-HALF points around the ladder mean, so the page can show a timeline of all decisions.
No Kalshi price, no outcome, no order. Reader shape: machine/ingame_chain/ingame_chain/reader.py docstring. Atomic write (tmp + os.replace).
Self-check: python3 bin/ingame_chain_data.py --selftest"""
import json, os, sys, hashlib
import bisect
HERE = os.path.dirname(os.path.abspath(__file__))
HALF = 12.0
KEEP = ("key", "trigger_id", "trigger_type", "period", "T_d_ns", "recorded_at_ns", "status", "reason", "label", "state", "cell")
OUT = os.path.join(HERE, "..", "web", "ingame_chain.json")


def trim_ladder(lad, half=HALF):
    """Keep lines within +-half of the ladder mean; None/odd input -> None. p_over stays aligned with lines."""
    if not isinstance(lad, dict) or not lad.get("lines") or not lad.get("p_over"):
        return None
    c = lad["mean"]
    idx = [i for i, x in enumerate(lad["lines"]) if abs(x - c) <= half]
    return {"n": lad.get("n"), "mean": lad["mean"], "sd": lad.get("sd"), "quantiles": lad.get("quantiles"),
            "lines": [lad["lines"][i] for i in idx], "p_over": [lad["p_over"][i] for i in idx]}


FROZEN = os.path.expanduser(os.environ.get("INGAME_CAL_FROZEN", "~/MomentoArchive/machine-markets/ingame_cal/frozen_cal.json"))
REGISTRY = os.path.expanduser("~/Desktop/Momento-machine-v1/docs/v1/evidence/market_eval/ADDENDA_HASHES.json")
CK_OF = {"END_Q1": "END_Q1", "END_Q2": "HALF", "END_Q3": "END_Q3"}
LAD_OF = {"game_total": "game_total", "game_margin": "game_margin", "period_total": "cur_total", "period_margin": "cur_margin", "next_period_total": "nxt_total", "next_period_margin": "nxt_margin"}
UNCAL = "UNCALIBRATED"


def load_frozen(path=FROZEN, registry=REGISTRY):
    """Frozen recalibration file or None. Honoured only if its addendum is registered with the sha256 the file records (else the recorder stays UNCALIBRATED)."""
    try:
        f = json.load(open(path))
        reg = json.load(open(registry))["addenda"]
        if reg[f["addendum_id"]]["sha256"] != f["addendum_sha256"] or not isinstance(f.get("cells"), dict):
            return None
        return f
    except Exception:
        return None


def _interp_p(lad, x):
    """P(X > x) from a stored half-integer ladder by linear interpolation; 1 below the range, 0 above."""
    ls, ps = lad["lines"], lad["p_over"]
    if x <= ls[0]:
        return ps[0] if x == ls[0] else 1.0
    if x >= ls[-1]:
        return ps[-1] if x == ls[-1] else 0.0
    i = bisect.bisect_right(ls, x) - 1
    t = (x - ls[i]) / (ls[i + 1] - ls[i])
    return ps[i] + t * (ps[i + 1] - ps[i])


def affine_ladder(lad, par):
    """X' = c + scale*(X - m), c = alpha + beta*m, m = ladder mean (the transform the fit used on the path-weighted mean); needs full lines/p_over."""
    m = lad["mean"]; c = par["alpha"] + par["beta"] * m; sc = par["scale"]
    lo, hi = c + sc * (lad["lines"][0] - m), c + sc * (lad["lines"][-1] - m)
    n0 = int(-(-(lo - 0.5) // 1)); lines = []; x = n0 + 0.5
    while x <= hi + 1e-9:
        lines.append(round(x, 1)); x += 1.0
    q = lad.get("quantiles") or {}
    return {"n": lad.get("n"), "mean": round(c, 4), "sd": round(sc * lad["sd"], 4) if lad.get("sd") is not None else None,
            "quantiles": {k: round(c + sc * (v - m), 3) for k, v in q.items()}, "lines": lines, "p_over": [round(_interp_p(lad, m + (L - c) / sc), 5) for L in lines]}


def apply_frozen(row, frozen):
    """Return {ladder name: (ladder dict, label)} for a full-ladder row. CALIBRATED only where the frozen gate passed and the decision is at a period boundary; BASELINE = flat state-aware
    distribution where flat beat the raw engine; everything else (and every TIMEOUT decision) stays UNCALIBRATED."""
    out = {}; ck = CK_OF.get(row.get("trigger_type")); cells = (frozen or {}).get("cells", {}).get(ck, {}) if ck else {}
    for k, v in (row.get("ladders") or {}).items():
        if not (isinstance(v, dict) and "lines" in v):
            out[k] = (v, None); continue
        c = cells.get(LAD_OF.get(k), {}); st = c.get("status")
        try:
            if st == "CALIBRATED":
                out[k] = (affine_ladder(v, c["params"]), "CALIBRATED"); continue
            if st == "BASELINE":
                out[k] = (dict(c["baseline"], n=None), "BASELINE"); continue
        except Exception:
            pass
        out[k] = (v, UNCAL)
    return out


def slim(row, frozen=None):
    out = {k: row.get(k) for k in KEEP}
    L = row.get("ladders")
    if isinstance(L, dict):
        if frozen:
            a = apply_frozen(row, frozen)
            out["ladders"] = {k: (trim_ladder(v) if isinstance(v, dict) and "lines" in v else v) for k, (v, _) in a.items()}
            out["ladder_labels"] = {k: lab for k, (_, lab) in a.items() if lab}
            out["calibration"] = {"frozen_addendum": frozen["addendum_id"], "served_where_gate_passed_only": True}
        else:
            out["ladders"] = {k: (trim_ladder(v) if isinstance(v, dict) and "lines" in v else v) for k, v in L.items()}
    else:
        out["ladders"] = None
    return out


def main(argv):
    sys.path.insert(0, os.path.expanduser("~/Desktop/Momento-machine-v1/machine/ingame_chain"))
    from ingame_chain import reader, store, LABEL                         # noqa: E402
    from ingame_chain.chain import Chain                                  # noqa: E402
    src = argv[1] if len(argv) > 1 else str(store.STORE)
    out = argv[2] if len(argv) > 2 else OUT
    d = reader.build(src)
    if d["chain"]["verified"]:
        rows = [b for b in Chain(os.path.join(src, "rows.jsonl"), "key").read() if not b.get("_genesis") and b.get("label") == LABEL]
        by = {}; frozen = load_frozen()
        for r in sorted(rows, key=lambda r: (r["T_d_ns"], r["trigger_id"])):
            by.setdefault(r["game_id"], []).append(slim(r, frozen))
        d["games"] = [{"game_id": g, "n_ladders": sum(1 for x in rs if x["status"] == "LADDER"), "n_skips": sum(1 for x in rs if x["status"] != "LADDER"), "decisions": rs}
                      for g, rs in sorted(by.items(), key=lambda kv: -kv[1][-1]["T_d_ns"])]
    tmp = out + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(tmp, out)
    print(f"wrote {out}: games={len(d['games'])} chain_ok={d['chain']['verified']} n={d['chain']['n']}")


def selftest():
    lad = {"n": 4, "mean": 10.0, "sd": 1, "quantiles": {}, "lines": [-30.5, 0.5, 9.5, 10.5, 22.5, 23.5], "p_over": [1, .9, .55, .5, .01, 0]}
    t = trim_ladder(lad)
    assert t["lines"] == [0.5, 9.5, 10.5] and t["p_over"] == [.9, .55, .5], t
    assert trim_ladder(None) is None and trim_ladder({"lines": []}) is None
    s = slim({"key": "k", "status": "SKIP", "reason": "x", "ladders": None})
    assert s["ladders"] is None and s["status"] == "SKIP"
    s = slim({"key": "k", "ladders": {"game_total": lad, "period": 2, "next_period_total": None}})
    assert s["ladders"]["period"] == 2 and s["ladders"]["next_period_total"] is None and len(s["ladders"]["game_total"]["lines"]) == 3
    fz = {"addendum_id": "A", "addendum_sha256": "x", "cells": {"HALF": {"game_total": {"status": "CALIBRATED", "params": {"alpha": 1.0, "beta": 1.0, "scale": 1.0}}, "cur_total": {"status": "BASELINE", "baseline": {"mean": 5, "sd": 2, "quantiles": {}, "lines": [4.5, 5.5], "p_over": [.6, .4]}}}}}
    lad2 = {"n": 4, "mean": 10.0, "sd": 1, "quantiles": {"0.5": 10.0}, "lines": [8.5, 9.5, 10.5, 11.5], "p_over": [.95, .7, .3, .05]}
    r = {"trigger_type": "END_Q2", "ladders": {"game_total": lad2, "period_total": lad2, "game_margin": lad2}}
    a = apply_frozen(r, fz)
    assert a["game_total"][1] == "CALIBRATED" and abs(a["game_total"][0]["mean"] - 11.0) < 1e-9 and a["game_total"][0]["p_over"][a["game_total"][0]["lines"].index(11.5)] == .3, a["game_total"][0]
    assert a["period_total"][1] == "BASELINE" and a["game_margin"][1] == UNCAL
    assert all(l == UNCAL for _, l in apply_frozen(dict(r, trigger_type="TIMEOUT"), fz).values())
    assert load_frozen("/nonexistent") is None
    assert "calibration" not in slim(r) and slim(r, fz)["ladder_labels"]["game_total"] == "CALIBRATED"
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main(sys.argv)
