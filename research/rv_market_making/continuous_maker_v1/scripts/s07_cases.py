"""Export the replay terminal's data: six kinds of maker events with their full context, the strategy comparison,
and the microstructure tables.  Output: viewer/data.js  (window.CM = {...})

Cases are found by rule in the deterministic replay of the residual-aware policy (FULL, and FULL_HEDGE for the
hedge cases) under the BASE fill rule, scanning games in chronological order:
  cycle        a YES fill and a later NO fill of the same contract that lock a profit
  never_fills  a favourable resting quote (residual >= 1.5c on its side) that rests >= 45 s while the mid moves >= 2c its way, unfilled
  toxic        a fill whose 60 s mark-out is <= -4c
  hedge_ok     a total / margin hedge order that fills within 60 s of a team-total fill
  hedge_fail   a hedge order that rests >= 30 s and ends unfilled
  failed_exit  inventory still open at the end after the run-off quotes did not fill (carried to settlement)
"""
import datetime as dt, glob, json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from cm.mm import NS, Game, Policy, run  # noqa: E402
from jd.common import split_of  # noqa: E402

CM = os.path.expanduser("~/MomentoArchive/rv_mm/cm1")
OUT = os.path.join(HERE, "..", "out")
F = dict(skew=True, cancel=True, inv=True, shock=True)
KINDS = ("cycle", "never_fills", "toxic", "hedge_ok", "hedge_fail", "failed_exit")
TITLE = dict(cycle="Profitable maker cycle", never_fills="Favourable quote that never fills", toxic="Toxic fill", hedge_ok="Passive hedge that filled",
             hedge_fail="Hedge that did not fill", failed_exit="Failed exit: carried to settlement")


def iso(t):
    return dt.datetime.fromtimestamp(t / NS, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def window(G, r, j, ic, kind, note, pol, half=90):
    lo, hi = max(0, ic - half), min(G.N - 1, ic + half)
    num = lambda v: None if (v is None or v != v) else round(float(v), 2)
    s = G.specs[j]
    x = np.array([(-G.slope_at(i, j) * G.sig["dflex"][i, G.team[j]]) if j in G.team else np.nan for i in range(lo, hi + 1)])
    # reference markets: at-the-money total and home-margin contracts at the event
    def atm(var, fam):
        c = [k for k, s2 in enumerate(G.specs) if s2[1] == var and s2[5] == fam and s2[3] > 0 and G.mid[ic, k] == G.mid[ic, k]]
        return min(c, key=lambda k: abs(G.mid[ic, k] - 50)) if c else None
    jt, jm = atm("T", "TOTAL"), atm("M", "SPREAD")
    a, b = G.plo[j, lo], G.plo[j, hi + 1]
    prints = [dict(s=round((G.tt[k] - G.t[ic]) / NS, 2), px=float(G.ty[k]), qty=round(float(G.tn[k]), 2), taker="buy" if G.tk[k] else "sell") for k in range(a, b)]
    ords = [o for o in r["orders"] if o["j"] == j and o["i1"] >= lo and o["i0"] <= hi]
    fl = [f for f in r["fill_list"] if f["j"] == j and lo <= f["i"] <= hi]
    inv = np.zeros(hi - lo + 1)
    for f in r["fill_list"]:
        if f["j"] == j and f["i"] <= hi:
            inv[max(f["i"] - lo, 0):] += f["qty"] if f["side"] == "YES" else -f["qty"]
    other = [f for f in r["fill_list"] if f["j"] != j and lo <= f["i"] <= hi and not f["tt"]]
    other_o = [o for o in r["orders"] if G.specs[o["j"]][5] != "TEAM_TOTAL" and o["i1"] >= lo and o["i0"] <= hi][:40]
    dec = [q for q in r["quotes"] if q["j"] == j and lo <= q["i"] <= hi]
    return dict(kind=kind, title=TITLE[kind], note=note, game=G.meta["game"], home=G.meta["home"], away=G.meta["away"], policy=pol, ticker=s[0],
                contract=f"{'home' if s[1] == 'H' else 'away' if s[1] == 'A' else s[1]} points > {s[2]:g}" if s[5] == "TEAM_TOTAL" else s[0], utc=iso(G.t[ic]),
                score=[int(G.sh[ic]), int(G.sa[ic])], result="yes" if G.result[j] == 1 else "no", game_pnl=num(r["pnl"]),
                s=[int(i - ic) for i in range(lo, hi + 1)], bid=[num(v) for v in G.bid[lo:hi + 1, j]], ask=[num(v) for v in G.ask[lo:hi + 1, j]],
                fair=[num(G.mid[i, j] + 0.33 * xx) if xx == xx else None for i, xx in zip(range(lo, hi + 1), x)], x=[num(v) for v in x],
                shock=[int(i - ic) for i in range(lo, hi + 1) if G.shock[i]],
                tot=dict(ticker=None if jt is None else G.specs[jt][0], mid=[] if jt is None else [num(v) for v in G.mid[lo:hi + 1, jt]]),
                mar=dict(ticker=None if jm is None else G.specs[jm][0], mid=[] if jm is None else [num(v) for v in G.mid[lo:hi + 1, jm]]),
                inv=[round(float(v), 1) for v in inv], eq=[num(v) for v in r["eq_path"][lo:hi + 1]], prints=prints,
                orders=[dict(side=o["side"], px=o["px"], s0=o["i0"] - ic, s1=o["i1"] - ic, queue0=o["queue0"], level=o["level"], filled=o["filled"], end=o["end"]) for o in ords],
                fills=[dict(s=f["i"] - ic, side=f["side"], qty=f["qty"], paid=f["paid_c"], yes_px=f["yes_px"], edge=f["edge_c"], mark=f["mark"], queue0=f["queue0"], age=f["age_s"],
                            x_place=f["x_place"], x_fill=f["x_fill"]) for f in fl],
                hedge_fills=[dict(s=f["i"] - ic, ticker=f["ticker"], side=f["side"], qty=f["qty"], paid=f["paid_c"], mark=f["mark"]) for f in other],
                hedge_orders=[dict(ticker=o["ticker"], side=o["side"], px=o["px"], s0=o["i0"] - ic, s1=o["i1"] - ic, queue0=o["queue0"], filled=o["filled"], end=o["end"]) for o in other_o],
                decisions=[dict(s=q["i"] - ic, pb=q["pb"], pa=q["pa"], x=q["x"], net=q["net"], why=q["why"]) for q in dec][:60],
                positions=r["positions"], worst_case=num(r["worst_case_settlement"]), open_contracts=num(r["settle_open_contracts"]))


def find(G, r, rh):
    out = {}
    N = G.N
    by = {}
    for f in r["fill_list"]:
        by.setdefault(f["j"], []).append(f)
    # cycle
    for j, fs in by.items():
        ys = [f for f in fs if f["side"] == "YES"]; ns = [f for f in fs if f["side"] == "NO"]
        for a in ys:
            for b in ns:
                if 0 < abs(b["i"] - a["i"]) <= 150 and 100 - a["paid_c"] - b["paid_c"] >= 2:
                    q = min(a["qty"], b["qty"])
                    out["cycle"] = (j, (a["i"] + b["i"]) // 2, f"Bought YES at {a['paid_c']:.0f}c and NO at {b['paid_c']:.0f}c ({abs(b['i'] - a['i'])} s apart): {q:g} pairs locked at "
                                    f"{100 - a['paid_c'] - b['paid_c']:.0f}c each = ${q * (100 - a['paid_c'] - b['paid_c']) / 100:.2f}, whatever the result.", "FULL")
                    break
            if "cycle" in out:
                break
        if "cycle" in out:
            break
    # toxic
    tox = [f for f in r["fill_list"] if f["tt"] and f["mark"]["60"] is not None and f["mark"]["60"] <= -4 and 100 < f["i"] < N - 100]
    if tox:
        f = min(tox, key=lambda f: f["mark"]["60"])
        out["toxic"] = (f["j"], f["i"], f"Bought {f['qty']:g} {f['side']} at {f['paid_c']:.0f}c; 60 s later the mid had moved {f['mark']['60']:.1f}c against it "
                        f"({f['mark']['300']}c at 300 s). Queue ahead at placement: {f['queue0']}; the order had rested {f['age_s']:.0f} s.", "FULL")
    # never fills
    for o in r["orders"]:
        if o["filled"] or o["i1"] - o["i0"] < 45 or o["j"] not in G.team or o["i0"] < 100 or o["i1"] > N - 100:
            continue
        j = o["j"]; x0 = -G.slope_at(o["i0"], j) * G.sig["dflex"][o["i0"], G.team[j]]
        sg = 1 if o["side"] == "bid" else -1
        mv = (G.mid[o["i1"], j] - G.mid[o["i0"], j]) * sg
        if x0 == x0 and x0 * sg >= 1.5 and mv == mv and mv >= 2:
            out["never_fills"] = (j, (o["i0"] + o["i1"]) // 2, f"A {o['side']} at {o['px']:.0f}c rested {o['i1'] - o['i0']} s with the residual {x0 * sg:+.1f}c in its favour and "
                                  f"{'' if o['queue0'] is None else f'{o['queue0']:.0f} contracts '}ahead. The mid moved {mv:.1f}c its way and nobody sold to it; it ended: {o['end']}.", "FULL")
            break
    # failed exit
    openp = [p for p in r["positions"] if abs(p["yes"] - p["no"]) >= 1 and "TEAMTOTAL" in p["ticker"]]
    if openp:
        p = max(openp, key=lambda p: abs(p["yes"] - p["no"]))
        j = next(k for k, s in enumerate(G.specs) if s[0] == p["ticker"])
        net = p["yes"] - p["no"]
        out["failed_exit"] = (j, N - 95, f"Ended the game {'long' if net > 0 else 'short'} {abs(net):g} contracts (YES {p['yes']:g} for ${p['cost_yes']:.2f}, NO {p['no']:g} for "
                              f"${p['cost_no']:.2f}). Run-off quotes on the reducing side did not fill; settled {p['result'].upper()} for ${p['settle']:.2f}.", "FULL")
    # hedges (FULL_HEDGE run)
    if rh is not None:
        ttf = [f for f in rh["fill_list"] if f["tt"]]
        for f in rh["fill_list"]:
            if not f["tt"] and any(0 <= f["i"] - g["i"] <= 60 for g in ttf) and 100 < f["i"] < N - 100:
                g = max((g for g in ttf if 0 <= f["i"] - g["i"] <= 60), key=lambda g: g["i"])
                out["hedge_ok"] = (g["j"], g["i"], f"Team-total fill ({g['qty']:g} {g['side']} at {g['paid_c']:.0f}c), then {f['i'] - g['i']} s later a resting hedge filled: "
                                   f"{f['qty']:g} {f['side']} {f['ticker']} at {f['paid_c']:.0f}c (60 s mark-out {f['mark']['60']}c).", "FULL_HEDGE")
                break
        for o in rh["orders"]:
            if G.specs[o["j"]][5] != "TEAM_TOTAL" and not o["filled"] and o["i1"] - o["i0"] >= 30 and 100 < o["i0"] < N - 100:
                g = [g for g in ttf if 0 <= o["i0"] - g["i"] <= 120]
                if g:
                    g = g[-1]
                    out["hedge_fail"] = (g["j"], o["i0"], f"After a team-total fill ({g['qty']:g} {g['side']} at {g['paid_c']:.0f}c) a hedge {o['side']} in {o['ticker']} at {o['px']:.0f}c "
                                         f"rested {o['i1'] - o['i0']} s behind {'' if o['queue0'] is None else f'{o['queue0']:.0f} contracts'} and ended unfilled ({o['end']}): the position stayed unhedged.", "FULL_HEDGE")
                    break
    return out


def main():
    files = sorted(glob.glob(f"{CM}/prep1/*.npz"))
    cases = {}
    for f in files[::9]:
        if len(cases) == len(KINDS):
            break
        gk = os.path.basename(f)[:-4]
        G = Game(f"{CM}/prep/{gk}.npz")
        if np.isnan(G.result[G.tt_idx]).any():
            continue
        r = run(G, Policy("FULL", **F), "BASE", keep_path=True)
        rh = run(G, Policy("FULL_HEDGE", hedge=True, **F), "BASE", keep_path=True) if not {"hedge_ok", "hedge_fail"} <= set(cases) else None
        found = find(G, r, rh)
        for k, (j, ic, note, pol) in found.items():
            if k not in cases:
                cases[k] = window(G, rh if pol == "FULL_HEDGE" else r, j, ic, k, note, pol)
                print("case", k, gk, G.specs[j][0], flush=True)
    res = json.load(open(f"{OUT}/results.json")); micro = json.load(open(f"{OUT}/micro.json"))
    # cumulative P&L per strategy, games in chronological order (CONS)
    cum = {}
    for nm, pol in (("S0 ordinary maker", "INV_SHOCK"), ("S1 residual-aware", "FULL"), ("S2 fair-value", "FV_c3"), ("S3 inventory + maker hedges", "FULL_HEDGE"),
                    ("S4 combined", "COMBINED_HEDGE"), ("one tick inside, no signal", "FIX_IMP")):
        v = []
        for f in sorted(glob.glob(f"{CM}/bt/*.jsonl")):
            for line in open(f):
                if f'"policy": "{pol}", "mode": "CONS"' in line:
                    p = json.loads(line)["pnl"]
                    if p is not None:
                        v.append(p)
        cum[nm] = [round(float(x), 2) for x in np.cumsum(v)]
    data = dict(generated=dt.datetime.now(dt.timezone.utc).isoformat()[:19] + "Z", cases=[cases[k] for k in KINDS if k in cases], five=res["five_strategies"], cum=cum,
                real=micro["real_maker_fills_by_residual_alignment"], real_all=micro["real_maker_fill_cents_per_contract"], imp=micro.get("one_tick_inside_the_touch_on_real_flow"),
                probe={k: v for k, v in micro["simulated_probe_hazard_and_markout"].items() if k.startswith("PROBE") and (k.endswith(":SHARE") or k.endswith(":CONS"))}, power=res.get("power"))
    open(os.path.join(HERE, "..", "viewer", "data.js"), "w").write("window.CM = " + json.dumps(data) + ";\n")
    print("cases", [c["kind"] for c in data["cases"]])


if __name__ == "__main__":
    main()
