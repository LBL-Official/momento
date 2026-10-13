"""Summarise rows.json: every combination (exit x lead) per dataset, per fill model, plus pooled."""
import json
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent
import os, sys
ABS = os.environ.get("STOP_MODE") == "absolute"
D = json.loads((HERE / ("rows_absolute.json" if ABS else "rows.json")).read_text())
EXITS = ([("hold", "hold to settlement"), ("25", "stop at 25c"), ("20", "stop at 20c"), ("15", "stop at 15c")] if ABS else
         [("hold", "hold to settlement"), ("15", "stop -15"), ("20", "stop -20"), ("25", "stop -25")])
LEADS = [(None, "any lead"), (13, "lead >= 13")]
SIZE = 157


def boot(x, n=4000, seed=7):
    x = np.asarray(x, float)
    if len(x) < 2:
        return [None, None]
    rng = np.random.default_rng(seed)
    m = np.sort(rng.choice(x, size=(n, len(x))).mean(axis=1))
    return [round(float(m[int(.025 * n)]), 2), round(float(m[int(.975 * n)]), 2)]


def combo(rows, model, ex, lead):
    sig = [r for r in rows if lead is None or (r["lead"] is not None and r["lead"] >= lead)]
    fills, stopped, recov, slips, sold = [], 0, 0, [], []
    wins = 0
    for r in sig:
        s = r["sim"][model]
        if not s:
            continue
        v = s["stops"][ex]
        fills.append(v[0])
        wins += r["yes"]
        if ex != "hold" and v[1]:
            stopped += 1
            recov += r["yes"]
            if v[2] is not None:
                slips.append(v[2])
            sold.append(v[3])
    n = len(fills)
    ev = float(np.mean(fills)) if n else None
    return {"signals": len(sig), "fills": n, "fill_rate": round(n / len(sig), 3) if sig else None,
            "win_rate_settle": round(wins / n, 3) if n else None,
            "ev_c_per_contract": round(ev, 2) if ev is not None else None, "ci95": boot(fills),
            "ev_usd_per_trade": round(ev * SIZE / 100, 2) if ev is not None else None,
            "ev_c_per_signal": round(sum(fills) / len(sig), 2) if sig else None,
            "total_usd": round(sum(fills) * SIZE / 100, 2),
            "stopped": stopped, "stopped_would_have_won": recov,
            "mean_slippage_c": round(float(np.mean(slips)), 2) if slips else None,
            "mean_sold_fraction": round(float(np.mean(sold)), 3) if sold else None}


def table(name, rows, model):
    print(f"\n### {name} — fill model: {model} — {len(rows)} in-window signals")
    print(f"{'combination':<34}{'sig':>5}{'fills':>6}{'win%':>7}{'¢/contract':>11}{'95% CI':>17}{'$/trade':>9}{'total $':>10}{'stopped':>8}{'→won':>6}{'slip¢':>7}")
    out = {}
    for lead, ln in LEADS:
        for ex, en in EXITS:
            c = combo(rows, model, ex, lead)
            out[f"{en} | {ln}"] = c
            ci = c["ci95"]
            cis = f"[{ci[0]:+.1f},{ci[1]:+.1f}]" if ci[0] is not None else ""
            print(f"{en + ' | ' + ln:<34}{c['signals']:>5}{c['fills']:>6}"
                  f"{(c['win_rate_settle'] or 0) * 100:>6.1f}%{(c['ev_c_per_contract'] or 0):>+11.2f}{cis:>17}"
                  f"{(c['ev_usd_per_trade'] or 0):>+9.2f}{c['total_usd']:>+10.2f}{c['stopped']:>8}{c['stopped_would_have_won']:>6}"
                  f"{(c['mean_slippage_c'] if c['mean_slippage_c'] is not None else 0):>7.1f}")
    return out


def main():
    res = {}
    pooled = []
    for name, v in D.items():
        pooled += v["rows"]
        res[name] = {m: table(name, v["rows"], m) for m in ("through", "touch")}
        res[name]["skipped"] = v["skipped"]
    nba = [r for n, v in D.items() if n.startswith("NBA") for r in v["rows"]]
    res["ALL NBA"] = {m: table("ALL NBA (regular + both preseasons)", nba, m) for m in ("through", "touch")}
    res["ALL"] = {m: table("ALL DATASETS POOLED", pooled, m) for m in ("through", "touch")}
    (HERE / ("results_absolute.json" if ABS else "results.json")).write_text(json.dumps(res, indent=1))


main()
