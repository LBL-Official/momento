#!/usr/bin/env python3
"""Read-only: build web/ingame_chain.json (in-game remaining-score ladders per game / decision, UNCALIBRATED) from the hash chain ~/MomentoArchive/machine-markets/ingame_chain/rows.jsonl.
Every decision keeps its ladders (lines + P(X>line)) trimmed to +-HALF points around the ladder mean, so the page can show a timeline of all decisions.
No Kalshi price, no outcome, no order. Reader shape: machine/ingame_chain/ingame_chain/reader.py docstring. Atomic write (tmp + os.replace).
Self-check: python3 bin/ingame_chain_data.py --selftest"""
import json, os, sys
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


def slim(row):
    out = {k: row.get(k) for k in KEEP}
    L = row.get("ladders")
    if isinstance(L, dict):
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
        by = {}
        for r in sorted(rows, key=lambda r: (r["T_d_ns"], r["trigger_id"])):
            by.setdefault(r["game_id"], []).append(slim(r))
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
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main(sys.argv)
