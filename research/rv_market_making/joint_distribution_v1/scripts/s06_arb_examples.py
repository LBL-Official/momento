"""Turn every exact-arbitrage hit of the scan into a concrete, checkable transaction (research only).

A hit is NOT called an opportunity here. For each window of consecutive hits (same game, gaps <= 30 s) the first
detection is written out as a trade ticket:
  1 game, UTC time, period / clock / score known at that time, tickers and their settlement conditions
  2 each leg: side, price paid, integer quantity, displayed size at that price
  3 acquisition cost incl. taker fees (exact formula, and ceil-to-cent per leg)
  4 minimum settlement value over EVERY feasible final score, by direct enumeration of the score lattice
    (independent of the LP), with and without the 3-point score-review buffer
  5 proof: exhaustive case table over the regions cut by the legs' thresholds
  6 executability: (a) IOC at the detected price arriving 0.5 s and 2 s later, filled only against the size then
    displayed at that price or better; incomplete baskets are carried to settlement at the real result;
    (b) public prints on each leg in the following 10 s; (c) all legs posted passively (join) for 60 s under the
    CONS and BASE queue scenarios, again settled at the real result whatever filled.
Outputs: out/arb_examples.json (all windows), out/arb_summary.json
"""
import collections, datetime as dt, glob, json, os, sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import NS, OUT, WORK, fee, hours_for, load, load_trades, split_of, universe  # noqa: E402
from jd.payoff import contract_specs, yes_payoff  # noqa: E402
from jd.sim import Ledger, Market  # noqa: E402

BUF = 3


def cond(s):
    v = {"T": "home + away points", "M": "home minus away points", "H": "home points", "A": "away points"}[s.var]
    if s.family == "WINNER":
        return "home team wins" if s.sign > 0 else "away team wins"
    if s.var == "M" and s.sign < 0:
        return f"away team wins by more than {abs(s.k):g} (home minus away < {s.k:g})"
    return f"{v} > {s.k:g}"


def windows(hits):
    out, cur = [], []
    for h in hits:
        if cur and h["t"] - cur[-1]["t"] > 30 * NS:
            out.append(cur); cur = []
        cur.append(h)
    if cur:
        out.append(cur)
    return out


def lattice_min(legs, specs_by, sh, sa, buf, U=330):
    H, A = np.meshgrid(np.arange(max(0, sh - buf), U), np.arange(max(0, sa - buf), U), indexing="ij")
    ok = H != A
    pay = np.zeros(H.shape)
    vecs = []
    for tk, side, q in legs:
        y = yes_payoff(specs_by[tk], H, A)
        p = y if side == "YES" else ~y
        pay += q * p; vecs.append(p)
    return H, A, ok, pay, vecs


def do_game(gk):
    f = f"{WORK}/arb/{gk}.json"
    r = json.load(open(f))
    if not r.get("hits"):
        return []
    cs, reg, _, _ = universe()
    g = load(gk)
    specs = contract_specs(g.contracts)
    by = {s.ticker: s for s in specs}; jx = {s.ticker: j for j, s in enumerate(specs)}
    tr = load_trades(gk, hours_for(reg[gk]))
    mk = {m: Market(g, tr, specs, m) for m in ("CONS", "BASE")}
    results = {s.ticker: g.contracts[s.ticker].result for s in specs}
    out = []
    for w in windows(r["hits"]):
        h = w[0]
        t = h["t"]
        si = int(np.searchsorted(g.state_t, t, side="right")) - 1
        per = float(g.state["period"][si]) if si >= 0 else None; clk = float(g.state["clock_ms"][si]) / 1000 if si >= 0 else None
        wts = [l[2] for l in h["legs"]]
        scale = 1.0 / min(wts)
        legs = [(l[0], l[1], int(round(l[2] * scale))) for l in h["legs"]]
        ok_int = all(abs(l[2] * scale - round(l[2] * scale)) < 1e-3 for l in h["legs"])
        rows, cost, cost_ceil, units = [], 0.0, 0.0, 1e9
        for tk, side, q in legs:
            x = mk["BASE"].top(jx[tk], t)
            if x is None:
                rows = None; break
            bid, bq, ask, aq = x
            px = ask if side == "YES" else 100 - bid
            size = aq if side == "YES" else bq
            fe = fee(by[tk].series, q, px, maker=False); fc = fee(by[tk].series, q, px, maker=False, round_cent=True)
            cost += q * px / 100 + fe; cost_ceil += q * px / 100 + fc
            units = min(units, size / q)
            rows.append(dict(ticker=tk, side=side, settles_yes_if=cond(by[tk]), price_c=px, qty=q, displayed_size=size,
                             yes_bid=bid, yes_ask=ask, taker_fee=round(fe, 5), result=results.get(tk)))
        if rows is None:
            continue
        Uu = int(np.floor(units))
        cost_U = sum(Uu * q * r_["price_c"] / 100 + fee(by[tk].series, Uu * q, r_["price_c"], maker=False, round_cent=True)
                     for (tk, side, q), r_ in zip(legs, rows)) if Uu >= 1 else None
        H, A, okm, pay, vecs = lattice_min(legs, by, h["sh"], h["sa"], BUF)
        H0, A0, ok0, pay0, _ = lattice_min(legs, by, h["sh"], h["sa"], 0)
        gmin = float(pay[okm].min()); gmin0 = float(pay0[ok0].min())
        # proof table: regions with identical leg outcomes
        code = np.zeros(H.shape, np.int64)
        for k, v in enumerate(vecs):
            code |= v.astype(np.int64) << k
        table = []
        for c in np.unique(code[okm]):
            m = okm & (code == c)
            table.append(dict(payoff=float(pay[m].min()), n_scores=int(m.sum()),
                              legs_paying=[legs[k][0].split("-")[-1] + ":" + legs[k][1] for k in range(len(legs)) if (c >> k) & 1],
                              H=[int(H[m].min()), int(H[m].max())], A=[int(A[m].min()), int(A[m].max())],
                              T=[int((H + A)[m].min()), int((H + A)[m].max())], M=[int((H - A)[m].min()), int((H - A)[m].max())]))
        table.sort(key=lambda d: (d["payoff"], -d["n_scores"]))
        worst = [(int(H[i, j]), int(A[i, j])) for i, j in zip(*np.where(okm & (pay <= gmin + 1e-9)))][:6]
        # realised settlement of the full basket
        full_settle = sum(q * (1.0 if results.get(tk) == ("yes" if side == "YES" else "no") else 0.0) for tk, side, q in legs) \
            if all(results.get(tk) in ("yes", "no") for tk, _, _ in legs) else None
        ex = dict(game=gk, split=split_of(gk), home=g.home, away=g.away, t_ns=t, utc=dt.datetime.utcfromtimestamp(t / NS).isoformat() + "Z",
                  period=per, clock_s=clk, score_home=h["sh"], score_away=h["sa"], final=[float(np.nan_to_num(g.state["score_home"][-1])), float(np.nan_to_num(g.state["score_away"][-1]))],
                  cls=h["cls"], n_legs=len(legs), integer_weights=ok_int, legs=rows, cost=round(cost, 4), cost_fee_ceil_cent=round(cost_ceil, 4),
                  min_settlement=gmin, min_settlement_no_buffer=gmin0, locked_profit=round(gmin - cost, 4), locked_profit_fee_ceil=round(gmin - cost_ceil, 4),
                  locked_profit_no_buffer=round(gmin0 - cost, 4), worst_scores=worst, proof_regions=table[:14], n_regions=len(table),
                  units_at_displayed_size=float(np.floor(units)),
                  locked_profit_at_displayed_units_fee_ceil=None if cost_U is None else round(Uu * gmin - cost_U, 4), window_s=(w[-1]["t"] - w[0]["t"]) / NS + 10, window_hits=len(w),
                  max_leg_quote_age_s=h["max_leg_age_s"], lp_value=h["v"], full_basket_settlement=full_settle,
                  full_basket_pnl_if_filled_at_detected=None if full_settle is None else round(full_settle - cost, 4))
        # (a) IOC at the detected price, one basket unit
        for lat, tag in ((NS // 2, "ioc_0p5s"), (2 * NS, "ioc_2s")):
            led = Ledger(); m_ = Market(g, tr, specs, "BASE", lat_ns=lat); filled = []
            for tk, side, q in legs:
                j = jx[tk]; x = m_.top(j, t + lat)
                px0 = next(r_["price_c"] for r_ in rows if r_["ticker"] == tk and r_["side"] == side)
                if x is None:
                    filled.append(0.0); continue
                px = x[2] if side == "YES" else 100 - x[0]
                if px > px0 + 1e-9:
                    filled.append(0.0); continue                       # limit price no longer available
                fl = m_.take(j, side, "BUY", q, t); led.add(fl); filled.append(sum(f.qty for f in fl))
            sv = led.settle(specs, results)
            ex[tag] = dict(filled=filled, complete=all(abs(a - l[2]) < 1e-9 for a, l in zip(filled, legs)), cash=round(led.cash(), 4),
                           settlement=sv, pnl=None if sv is None else round(led.cash() + sv, 4))
        # (a2) sequential: the scarcest leg first (IOC at 0.5 s); only if it fills completely are the others sent (1.0 s)
        order = sorted(range(len(legs)), key=lambda k: rows[k]["displayed_size"] / legs[k][2])
        led = Ledger(); filled = [0.0] * len(legs)

        def ioc(k, lat):
            tk, side, q = legs[k]; j = jx[tk]; m_ = Market(g, tr, specs, "BASE", lat_ns=lat)
            x = m_.top(j, t + lat)
            if x is None or (x[2] if side == "YES" else 100 - x[0]) > rows[k]["price_c"] + 1e-9:
                return
            fl = m_.take(j, side, "BUY", q, t); led.add(fl); filled[k] = sum(f.qty for f in fl)
        ioc(order[0], NS // 2)
        if abs(filled[order[0]] - legs[order[0]][2]) < 1e-9:
            for k in order[1:]:
                ioc(k, NS)
        sv = led.settle(specs, results)
        ex["ioc_scarce_first"] = dict(filled=filled, first_leg=legs[order[0]][0], complete=all(abs(a - l[2]) < 1e-9 for a, l in zip(filled, legs)),
                                      cash=round(led.cash(), 4), settlement=sv, pnl=None if sv is None else round(led.cash() + sv, 4))
        # (b) prints in the next 10 s on each leg, on the side we would need
        pr = []
        for tk, side, q in legs:
            T_ = tr.get(tk); n_ = 0.0
            if T_ is not None:
                a, b = np.searchsorted(T_.t, [t, t + 10 * NS])
                want = T_.taker_yes[a:b] if side == "YES" else ~T_.taker_yes[a:b]
                n_ = float(T_.n[a:b][want].sum())
            pr.append(n_)
        ex["same_side_taker_volume_next_10s"] = pr
        # (c) passive: all legs join for 60 s
        for mode in ("CONS", "BASE"):
            led = Ledger(); os_ = [mk[mode].post(jx[tk], side, "BUY", q, t) for tk, side, q in legs]
            for o in os_:
                mk[mode].advance(o, t + 60 * NS); mk[mode].cancel(o, t + 60 * NS); led.add(o.fills)
            sv = led.settle(specs, results)
            join_cost = sum(q * ((r_["yes_bid"] if side == "YES" else 100 - r_["yes_ask"]) / 100) for (tk, side, q), r_ in zip(legs, rows))
            ex["maker_" + mode] = dict(filled=[round(o.qty - o.rem, 3) for o in os_], rejected=[o.status == "REJECTED" for o in os_],
                                       complete=all(o.status == "FILLED" for o in os_), cost_if_all_filled_at_join=round(join_cost, 4),
                                       cash=round(led.cash(), 4), settlement=sv, pnl=None if sv is None else round(led.cash() + sv, 4))
        out.append(ex)
    return out


def main():
    files = sorted(glob.glob(f"{WORK}/arb/*.json"))
    games, tot_grid, skipped = [], 0, 0
    vq = []; cls = collections.Counter(); nh = 0; live_h = 0; dec = 0
    bounds = collections.defaultdict(list); maker = []
    for f in files:
        r = json.load(open(f))
        if r.get("skipped"):
            skipped += 1; continue
        tot_grid += r["n_grid"]; dec += r["score_decreases"]
        vq += [u[1] for u in r["unit"] if u[1] is not None]
        nh += len(r["hits"]); live_h += sum(h["live"] for h in r["hits"])
        for h in r["hits"]:
            cls[h["cls"]] += 1
        if r["hits"]:
            games.append(r["game"])
        for b in r["bounds"]:
            if "L_cross" in b and "L_all" in b:
                bounds[b["var"]].append((b["L_all"] - b["bid"], b["ask"] - b["U_all"], b["L_cross"] - b["bid"], b["ask"] - b["U_cross"], b["ask"] - b["bid"],
                                         b["U_cross"] - b["L_cross"], b["U_all"] - b["L_all"]))
        maker += [(m[1], m[2]) for m in r["maker"]]
    with ProcessPoolExecutor(5) as ex:
        examples = [e for lst in ex.map(do_game, games) for e in lst]
    vq = np.array(vq)
    qs = lambda a: [round(float(x), 4) for x in np.quantile(a, [0.001, 0.01, 0.1, 0.5, 0.9, 0.99])]
    summ = dict(games_scanned=len(files) - skipped, games_skipped=skipped, snapshots_10s=int(tot_grid), lp_solved=int(len(vq)),
                unit_cost_quantiles=dict(q=[0.001, 0.01, 0.1, 0.5, 0.9, 0.99], v=qs(vq)), hits=nh, hits_live=live_h, hit_share=nh / max(1, len(vq)),
                hit_classes=dict(cls), games_with_hits=len(games), windows=len(examples), score_decreases_seen=dec,
                bounds_cents={v: dict(n=len(a), L_all_minus_bid_med=float(np.median(np.array(a)[:, 0])), ask_minus_U_all_med=float(np.median(np.array(a)[:, 1])),
                                      L_cross_minus_bid_med=float(np.median(np.array(a)[:, 2])), ask_minus_U_cross_med=float(np.median(np.array(a)[:, 3])),
                                      spread_med=float(np.median(np.array(a)[:, 4])), cross_bound_width_med=float(np.median(np.array(a)[:, 5])),
                                      all_bound_width_med=float(np.median(np.array(a)[:, 6])),
                                      share_L_all_above_bid=float(np.mean(np.array(a)[:, 0] > 0)), share_L_cross_above_bid=float(np.mean(np.array(a)[:, 2] > 0)))
                              for v, a in bounds.items()},
                maker_all_join=dict(n=len(maker), locked_if_all_fill_med_c=round(100 * (1 - float(np.median([m[0] for m in maker]))), 2),
                                    classes=dict(collections.Counter(m[1] for m in maker))))
    ok = [e for e in examples if e["locked_profit"] > 0]
    def agg(tag, key="pnl"):
        v = [e[tag][key] for e in examples if e[tag][key] is not None]
        c = [e[tag]["complete"] for e in examples]
        return dict(n=len(v), complete=int(sum(c)), total_pnl=round(float(np.sum(v)), 3), mean_pnl=round(float(np.mean(v)), 4) if v else None,
                    worst=round(float(np.min(v)), 3) if v else None, losers=int(np.sum(np.array(v) < 0)))
    summ["windows_summary"] = dict(
        n=len(examples), locked_positive=len(ok), locked_positive_fee_ceil=sum(e["locked_profit_fee_ceil"] > 0 for e in examples),
        locked_positive_without_buffer_only=sum(e["locked_profit"] <= 0 < e["locked_profit_no_buffer"] for e in examples),
        total_locked_at_displayed_units_fee_ceil=round(float(sum(max(0.0, e["locked_profit_at_displayed_units_fee_ceil"] or 0.0) for e in examples)), 2),
        n_positive_at_displayed_units_fee_ceil=sum((e["locked_profit_at_displayed_units_fee_ceil"] or 0) > 0 for e in examples),
        median_locked_per_unit=float(np.median([e["locked_profit"] for e in examples])) if examples else None,
        median_legs=float(np.median([e["n_legs"] for e in examples])) if examples else None,
        le4_legs=sum(e["n_legs"] <= 4 for e in examples), median_window_s=float(np.median([e["window_s"] for e in examples])) if examples else None,
        by_period=dict(collections.Counter(str(e["period"]) for e in examples)),
        last2min_or_ot=sum((e["period"] or 0) >= 4 and ((e["clock_s"] or 999) <= 120 or (e["period"] or 0) > 4) for e in examples),
        by_split=dict(collections.Counter(e["split"] for e in examples)),
        ioc_0p5s=agg("ioc_0p5s"), ioc_2s=agg("ioc_2s"), ioc_scarce_first=agg("ioc_scarce_first"), maker_CONS=agg("maker_CONS"), maker_BASE=agg("maker_BASE"))
    sfx = "_forward" if os.environ.get("JD_FORWARD") == "1" else ""
    json.dump(examples, open(f"{OUT}/arb_examples{sfx}.json", "w"), indent=1)
    json.dump(summ, open(f"{OUT}/arb_summary{sfx}.json", "w"), indent=1)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
