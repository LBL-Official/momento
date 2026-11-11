"""Export replay data for the viewer: winning, losing and incompletely filled baskets of the frozen strategies,
plus the exact-arbitrage tickets. Output: viewer/data.js (window.JD = {...}), out/examples.json
"""
import collections, datetime as dt, glob, json, os, sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.basket import Leg, exposures  # noqa: E402
from jd.common import NS, OUT, PKG, WORK  # noqa: E402
from jd.dist import LiveModel, fair_yes, sens  # noqa: E402
from jd.engine import Ctx, Episode, paper, run  # noqa: E402

N_EACH = 3


def pick(strategy, thr, mode="BASE"):
    b, e, c, x = strategy.split("|")
    rows = []
    for f in sorted(glob.glob(f"{WORK}/bt*/*.jsonl")):
        for line in open(f):
            if '"kind": "run"' not in line or f'"builder": "{b}"' not in line or f'"entry": "{e}"' not in line:
                continue
            r = json.loads(line)
            if r["thr"] == thr and not r["control"] and r["complete"] == c and r["exit"] == x and r["mode"] == mode and r["status"] == "TRADED":
                rows.append(r)
    rows.sort(key=lambda r: r["pnl"])
    part = [r for r in rows if not (r["fill_P"] > 0.99 and (r.get("fill_H") is None or r["fill_H"] != r["fill_H"] or r["fill_H"] > 0.8))]
    full = [r for r in rows if r not in part]
    sel = rows[:N_EACH] + rows[-N_EACH:] + sorted(full, key=lambda r: -r["pnl"])[:2] + part[len(part) // 2: len(part) // 2 + 2]
    seen, out = set(), []
    for r in sel:
        k = (r["game"], r["i"], r["team"])
        if k not in seen:
            seen.add(k); out.append(r)
    return out


def episode_view(ctx, D, anchors, r, strategy, mode="BASE"):
    b, e, c, x = strategy.split("|")
    ep = Episode(r["game"], r["i"], r["team"], r["dir"], r["d"], r["z"], r["thr"])
    rec = run(ctx, ep, b, e, c, x, mode)
    pp = paper(ctx, ep, b)
    i0 = ep.i
    specs = ctx.specs
    a = anchors.get(ctx.gk)
    thD = lambda i: D.theta(ctx.tau[i], a["T0"], a["M0"], ctx.sh[i], ctx.sa[i]) if a else None
    lo = max(0, i0 - 40); hi = min(ctx.N - 1, max(rec.get("exit_i", i0) + 40, i0 + 80))
    fills = rec.get("fills", [])
    # P&L path: cash from fills so far + open position at mid
    path = []
    for i in range(lo, hi + 1):
        cash, pos = 0.0, collections.defaultdict(float)
        for (t, j, side, action, qty, px, maker, fee_) in fills:
            if t <= ctx.t[i]:
                cash += (-qty * px / 100 if action == "BUY" else qty * px / 100) - fee_
                pos[(j, side)] += qty if action == "BUY" else -qty
        v, ok = 0.0, True
        for (j, side), q in pos.items():
            m = ctx.mid[i, j]
            if abs(q) > 1e-9:
                if not np.isfinite(m):
                    ok = False; break
                v += q * ((m if side == "YES" else 100 - m) / 100)
        path.append(round(cash + v, 4) if ok else None)
    fC = fair_yes(ctx.C[i0], specs); fD = fair_yes(thD(i0), specs) if a else [None] * len(specs)
    strikes = []
    for j, s in enumerate(specs):
        if np.isfinite(ctx.bid[i0, j]):
            strikes.append(dict(j=j, ticker=s.ticker, var=s.var, k=s.k, sign=s.sign, fam=s.family, bid=float(ctx.bid[i0, j]), ask=float(ctx.ask[i0, j]),
                                C=round(100 * float(fC[j]), 2), D=None if not a else round(100 * float(fD[j]), 2), result=ctx.results.get(s.ticker)))
    legs = []
    Dm = sens(ctx.C[i0], specs)
    leg_list = list(rec.get("legs", []))
    have = {(l[0], l[1]) for l in leg_list}
    for f in fills:                                   # dynamic re-solves add contracts that were not in the first basket
        if (f[1], f[2]) not in have and f[3] == "BUY":
            have.add((f[1], f[2])); leg_list.append([f[1], f[2], sum(x[4] for x in fills if x[1] == f[1] and x[2] == f[2] and x[3] == "BUY"), "D"])
    for (j, side, qty, role) in leg_list:
        fl = [f for f in fills if f[1] == j and f[2] == side]
        buy = [f for f in fl if f[3] == "BUY"]; sell = [f for f in fl if f[3] == "SELL"]
        res = ctx.results.get(specs[j].ticker)
        legs.append(dict(ticker=specs[j].ticker, var=specs[j].var, k=specs[j].k, side=side, qty=qty, role=role,
                         bid=float(ctx.bid[i0, j]), ask=float(ctx.ask[i0, j]), fair_c=round(100 * float(fC[j]), 2),
                         join_price=float(ctx.bid[i0, j]) if side == "YES" else float(100 - ctx.ask[i0, j]),
                         filled=round(sum(f[4] for f in buy), 3), avg_px=round(float(np.average([f[5] for f in buy], weights=[f[4] for f in buy])), 2) if buy else None,
                         maker_share=round(float(np.average([f[6] for f in buy], weights=[f[4] for f in buy])), 2) if buy else None,
                         sold=round(sum(f[4] for f in sell), 3), sell_px=round(float(np.average([f[5] for f in sell], weights=[f[4] for f in sell])), 2) if sell else None,
                         fees=round(sum(f[7] for f in fl), 4), result=res, wins=(res == ("yes" if side == "YES" else "no")),
                         delta_H=round(float((1 if side == "YES" else -1) * qty * Dm[j, 0]), 4), delta_A=round(float((1 if side == "YES" else -1) * qty * Dm[j, 1]), 4)))
    iso = lambda t: dt.datetime.utcfromtimestamp(t / NS).strftime("%Y-%m-%d %H:%M:%SZ")
    clk = lambda i: (f"Q{int(ctx.period[i])} {int(ctx.clock_ms[i] // 60000)}:{int(ctx.clock_ms[i] % 60000 // 1000):02d}" if np.isfinite(ctx.period[i]) else "pre")
    num = lambda v: None if v is None or not np.isfinite(v) else round(float(v), 3)
    out = dict(kind="basket", id=f"{ctx.gk}:{i0}:{ep.team}:{strategy}", game=ctx.gk, home=ctx.meta["home"], away=ctx.meta["away"], strategy=strategy, mode=mode,
               utc=iso(ctx.t[i0]), clock=clk(i0), score=[int(ctx.sh[i0]), int(ctx.sa[i0])], final=[ctx.meta["final_home"], ctx.meta["final_away"]],
               team=ep.team, dir=ep.dir, d=num(ep.d), z=num(ep.z), thr=ep.thr, status=rec["status"], pnl=num(rec.get("pnl")), fees=num(rec.get("fees")),
               fill_P=num(rec.get("fill_P")), fill_H=num(rec.get("fill_H")), exit_kind=rec.get("exit_kind"), capital=num(rec.get("capital")),
               settle_value=num(rec.get("settle_value")), delta_after=[num(rec.get("delta_H")), num(rec.get("delta_A"))],
               anchor=a and dict(T0=a["T0"], M0=a["M0"], source=a["source"]),
               theta=dict(C=[num(v) for v in ctx.C[i0]], D=[num(v) for v in thD(i0)] if a else None,
                          A=[num(ctx.m[v][i0, k]) for v in "TM" for k in (0, 1)], B=[num(ctx.m[v][i0, k]) for v in "HA" for k in (0, 1)]),
               paper={k: num(v) if isinstance(v, (float, np.floating)) else v for k, v in (pp or {}).items() if k not in ("game",)},
               legs=legs, strikes=strikes,
               fills=[dict(t=round((f[0] - ctx.t[i0]) / NS, 1), ticker=specs[f[1]].ticker, side=f[2], action=f[3], qty=f[4], px=f[5], maker=bool(f[6]), fee=f[7]) for f in fills],
               series=dict(s=[round((ctx.t[i] - ctx.t[i0]) / NS) for i in range(lo, hi + 1)], clock=[clk(i) for i in range(lo, hi + 1)],
                           sh=[int(ctx.sh[i]) for i in range(lo, hi + 1)], sa=[int(ctx.sa[i]) for i in range(lo, hi + 1)],
                           dH=[num(ctx.d["H"][i]) for i in range(lo, hi + 1)], dA=[num(ctx.d["A"][i]) for i in range(lo, hi + 1)],
                           pnl=path, exit_s=None if "exit_i" not in rec else round((ctx.t[rec["exit_i"]] - ctx.t[i0]) / NS)))
    return out


def main():
    spec = json.load(open(f"{OUT}/frozen_spec.json"))
    anchors = json.load(open(f"{OUT}/anchors.json"))["anchors"]
    D = LiveModel(json.load(open(f"{OUT}/live_model.json")))
    want = [(f["strategy"], f["thr"]) for f in spec["frozen"] if "|TAKER|" not in f["strategy"]]
    for extra in (("JDOPT|SIMUL|NONE|PASSIVE_SETTLE", 1.0), ("SENSBAL|SIMUL|NONE|PASSIVE_SETTLE", 1.0)):
        if extra not in want:
            want.append(extra)
    views, ctxs = [], {}
    for strat, thr in want:
        for r in pick(strat, thr):
            if r["game"] not in ctxs:
                if len(ctxs) > 6:
                    ctxs.pop(next(iter(ctxs)))
                ctxs[r["game"]] = Ctx(r["game"])
            views.append(episode_view(ctxs[r["game"]], D, anchors, r, strat))
            print("view", views[-1]["id"], views[-1]["pnl"], flush=True)
    arbs = json.load(open(f"{OUT}/arb_examples.json")) if os.path.exists(f"{OUT}/arb_examples.json") else []
    arbs = sorted(arbs, key=lambda e: -(e["locked_profit_at_displayed_units_fee_ceil"] or -9))
    worked = [("CHIMIL", "22:42:07"), ("UTAMEM", "02:35:47"), ("PHINYK", "02:00:02"), ("GSWPHX", "04:28:07")]   # REPORT.md tickets A-D
    first = [e for g, t in worked for e in arbs if g in e["game"] and t in e["utc"]]
    arbs = first + [e for e in arbs if e not in first][:10]
    arb_views = [dict(kind="arb", id=f"ARB:{e['game']}:{e['utc']}", **e) for e in arbs]
    res = json.load(open(f"{OUT}/results.json")); summ = json.load(open(f"{OUT}/arb_summary.json")); cal = json.load(open(f"{OUT}/calibration.json"))
    data = dict(generated=dt.datetime.now(dt.timezone.utc).isoformat()[:19] + "Z", frozen=spec["frozen"], views=views, arbs=arb_views,
                leaderboard=res["leaderboard_thr1"], frozen_on_test=res["frozen_on_test"], arb_summary=summ["windows_summary"],
                calib=dict(variance=cal["variance_disagreement"], mean=cal["mean_disagreement"], corr=cal["correlation"]))
    json.dump(views, open(f"{OUT}/examples.json", "w"), indent=1)
    open(f"{PKG}/viewer/data.js", "w").write("window.JD = " + json.dumps(data) + ";\n")
    print("views", len(views), "arbs", len(arb_views))


if __name__ == "__main__":
    main()
