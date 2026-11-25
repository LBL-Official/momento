"""Paired baseline-vs-challenger FILL study, mid-major media timeouts, Nov 11-23 out-of-fold dev data.
The frozen forward tests are not touched. Writes mto/FILLSTUDY.md.

1. Selection overlap: same strike / different strikes / baseline only / challenger only.
2. 100 vs 800 replayed on identical signals and tape. Strict print fills: YES-taker prints that trade THROUGH our
   level, in time order, each filling min(remaining, print size). Nesting is checked. The increment is split into
   extra contracts on the print that completed the 100 vs later prints. Bid markouts at +15/30/60 s are reported
   apart from settlement P&L.
3. Coefficients. At posting: spread, pre-order prints, neighbouring-strike move, model-vs-mid, against the
   incremental $ of 800 vs 100 (unfilled = 0). While resting (15 s slices): NEW neighbour move since posting and time
   since posting, against $ filled in the next slice. Per chronological fold.
   Displayed depth is NOT available (quote sizes are not in the projected extract).
4. Bot comparison: fixed 100, fixed 800, and an adaptive size/cancel rule chosen on early folds, scored on later.

  cd research/ncaab_h2_pace && nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with tabulate python mto/fillstudy.py
"""
from __future__ import annotations

import math
from itertools import product
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
A = Path.home() / "MomentoArchive/ncaab/h2pace"
EXT = A / "ext"
NS = 1_000_000_000
RNG = np.random.default_rng(2611)
HORIZON = 300 * NS
MD: list[str] = []


def md(*s):
    MD.extend(s)


def fee(p, n=100):
    return math.ceil(0.0175 * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def select(k: pd.DataFrame, src: str) -> pd.DataFrame:
    x = k[k.no_bid.between(0.25, 0.60)].copy()
    x["edge"] = x[src] - x.no_bid - x.no_bid.map(fee)
    x = x.sort_values(["espn_id", "edge"], ascending=[True, False]).groupby("espn_id").head(1)
    return x[x.edge >= 0.03]


def load_tape(con, d: str, tickers: list[str]):
    days = [str((pd.Timestamp(d) + pd.Timedelta(days=i)).date()) for i in (0, 1)]
    tp = [str(EXT / "trades" / f"date={x}" / "*.parquet") for x in days if (EXT / "trades" / f"date={x}").exists()]
    qp = [str(EXT / "ticker_updates" / f"date={x}" / "*.parquet") for x in days if (EXT / "ticker_updates" / f"date={x}").exists()]
    con.execute("create or replace temp table tk(t varchar)"); con.executemany("insert into tk values (?)", [(t,) for t in tickers])
    tr = con.sql(f"select ticker, wall_ns, yes_price_e4, count_h, taker_side from read_parquet({tp!r}) where ticker in (select t from tk)").df()
    q = con.sql(f"select ticker, wall_ns, yes_bid_e4, yes_ask_e4 from read_parquet({qp!r}) where ticker in (select t from tk) "
                f"and yes_bid_e4 is not null and yes_ask_e4 is not null").df()
    return {t: g.sort_values("wall_ns") for t, g in tr.groupby("ticker")}, {t: g.sort_values("wall_ns") for t, g in q.groupby("ticker")}


def asof(q: pd.DataFrame | None, ns: int, col: str):
    if q is None or not len(q):
        return np.nan
    i = np.searchsorted(q.wall_ns.to_numpy(), ns, side="right") - 1
    return float(q[col].iloc[i]) / 1e4 if i >= 0 else np.nan


def fill_seq(tr: pd.DataFrame | None, t: int, level_e4: int, size: int):
    """Strict fills: list of (wall_ns, qty, print_index)."""
    if tr is None:
        return []
    w = tr[(tr.wall_ns > t) & (tr.wall_ns <= t + HORIZON) & (tr.taker_side == "yes") & (tr.yes_price_e4 > level_e4 + 0.5)]
    out, rem = [], float(size)
    for i, r in enumerate(w.itertuples()):
        if rem <= 0:
            break
        qq = min(rem, r.count_h / 100); out.append((int(r.wall_ns), qq, i)); rem -= qq
    return out


def neighbours(k_game: pd.DataFrame, strike: float) -> list[str]:
    s = k_game.sort_values("strike")
    lo = s[s.strike < strike].tail(1).ticker.tolist(); hi = s[s.strike > strike].head(1).ticker.tolist()
    return lo + hi


def nb_mid(qd, tks, ns):
    v = [(asof(qd.get(t), ns, "yes_bid_e4") + asof(qd.get(t), ns, "yes_ask_e4")) / 2 for t in tks]
    v = [x for x in v if not np.isnan(x)]
    return float(np.mean(v)) if v else np.nan


def main():
    k = pd.read_parquet(A / "mto/oof_strikes.parquet")
    k = k[k.mid_major]
    elig = k.espn_id.nunique()
    sb, sc = select(k, "p_b"), select(k, "p_c")
    md("# Paired baseline-vs-challenger fill study: mid-major media timeouts (dev, out-of-fold Nov 11–23)\n",
       f"Eligible mid-major games {elig}; baseline signals {len(sb)}, challenger signals {len(sc)}. Strict print fills within 300 s. "
       "Frozen forward tests untouched. Displayed depth is not available in our projected quotes; pre-order prints stand in for liquidity.\n")
    sig = pd.concat([sb.assign(model="baseline"), sc.assign(model="challenger")])
    con = duckdb.connect(); con.sql("set memory_limit='1500MB'; set threads=2")
    rows, slices = [], []
    for d, sd in sig.groupby("sched_date"):
        kd = k[k.espn_id.isin(sd.espn_id)]
        nbs = {r.Index: neighbours(kd[kd.espn_id == r.espn_id], r.strike) for r in sd.itertuples()}
        tick = sorted(set(sd.ticker) | {t for v in nbs.values() for t in v})
        trd, qd = load_tape(con, d, tick)
        for r in sd.itertuples():
            lvl = round((1 - r.no_bid) * 1e4)
            f8 = fill_seq(trd.get(r.ticker), r.t_dec, lvl, 800)
            f1 = fill_seq(trd.get(r.ticker), r.t_dec, lvl, 100)
            pnl_c = 100 * (r.under - r.no_bid - fee(r.no_bid))          # cents per filled contract (settlement)
            q1, q8 = sum(x[1] for x in f1), sum(x[1] for x in f8)
            # nesting: the 100 sequence must equal the 800 sequence truncated at 100 contracts
            cum, trunc = 0.0, []
            for ts, qq, i in f8:
                if cum >= 100: break
                take = min(qq, 100 - cum); trunc.append((ts, take, i)); cum += take
            nested = len(trunc) == len(f1) and all(abs(a[1] - b[1]) < 1e-9 and a[0] == b[0] for a, b in zip(trunc, f1))
            same_print = later = 0.0
            if f1 and q1 >= 100:
                last_i = f1[-1][2]
                for ts, qq, i in f8:
                    if i == last_i: same_print = qq - f1[-1][1]
                    elif i > last_i: later += qq
            else:
                later = q8 - q1
            mk = {}
            for h in (15, 30, 60):
                vals = [((1 - asof(qd.get(r.ticker), ts + h * NS, "yes_ask_e4")) - r.no_bid) * 100 * qq for ts, qq, _ in f8]
                vals = [v for v in vals if not np.isnan(v)]
                mk[f"mk{h}_c_sum"] = float(np.sum(vals)) if vals else 0.0
            inc_mk60 = sum(((1 - asof(qd.get(r.ticker), ts + 60 * NS, "yes_ask_e4")) - r.no_bid) * 100 * qq
                           for ts, qq, i in f8[len(f1):] if True) if q8 > q1 else 0.0
            pre = trd.get(r.ticker)
            pre_ct = float(pre[(pre.wall_ns > r.t_dec - 120 * NS) & (pre.wall_ns <= r.t_dec)].count_h.sum() / 100) if pre is not None else 0.0
            nb0, nbm = nb_mid(qd, nbs[r.Index], r.t_dec), nb_mid(qd, nbs[r.Index], r.t_dec - 60 * NS)
            rows.append({"model": r.model, "espn_id": r.espn_id, "sched_date": d, "fold": r.fold, "ticker": r.ticker, "strike": r.strike,
                         "no_bid": r.no_bid, "under": r.under, "p_mkt": r.p_under_mkt, "p_model": r.p_b if r.model == "baseline" else r.p_c,
                         "spread_c": 100 * (r.yes_ask - r.yes_bid), "pre_prints_120s": pre_ct, "nb_move_pre60_c": 100 * (nb0 - nbm),
                         "q100": q1, "q800": q8, "nested": nested, "inc_same_print": same_print, "inc_later": later,
                         "pnl_c": pnl_c, "usd100": pnl_c * q1 / 100, "usd800": pnl_c * q8 / 100, "inc_usd": pnl_c * (q8 - q1) / 100,
                         "inc_mk60_c_sum": inc_mk60, **mk})
            # resting slices for the 800 order
            rem, j = 800.0, 0
            for s0 in range(0, 300, 15):
                a0, a1 = r.t_dec + s0 * NS, r.t_dec + (s0 + 15) * NS
                if rem <= 0: break
                got = sum(qq for ts, qq, _ in f8 if a0 < ts <= a1)
                slices.append({"espn_id": r.espn_id, "model": r.model, "fold": r.fold, "secs": s0,
                               "nb_move_since_post_c": 100 * (nb_mid(qd, nbs[r.Index], a0) - nb0) if not np.isnan(nb0) else np.nan,
                               "rem": rem, "filled": got, "usd": pnl_c * got / 100})
                rem -= got
        print(d, len(sd), flush=True)
    R, S = pd.DataFrame(rows), pd.DataFrame(slices)
    R.to_parquet(A / "mto/fillstudy_signals.parquet"); S.to_parquet(A / "mto/fillstudy_slices.parquet")

    # ---------------- 1 selection overlap
    b, c = R[R.model == "baseline"].set_index("espn_id"), R[R.model == "challenger"].set_index("espn_id")
    grp = {}
    for gid in set(b.index) | set(c.index):
        if gid in b.index and gid in c.index:
            grp[gid] = "same strike" if b.loc[gid, "ticker"] == c.loc[gid, "ticker"] else "different strikes"
        else:
            grp[gid] = "baseline only" if gid in b.index else "challenger only"
    R["group"] = R.espn_id.map(grp)
    rows = []
    for (g, m), x in R.groupby(["group", "model"]):
        f = x[x.q800 > 0]
        for size, qc, uc in ((100, "q100", "usd100"), (800, "q800", "usd800")):
            fx = x[x[qc] > 0]
            rows.append({"group": g, "model": m, "size": size, "games": len(x), "filled games": len(fx), "contracts": x[qc].sum(),
                         "¢ per filled contract": 100 * x[uc].sum() / x[qc].sum() if x[qc].sum() else np.nan,
                         "equal-wt ¢ per filled game": fx.pnl_c.mean() if len(fx) else np.nan,
                         "$ total": x[uc].sum(), "$ per eligible game": x[uc].sum() / elig})
    md("## 1. Selection overlap\n", f"Games: {pd.Series(grp).value_counts().to_dict()}\n", pd.DataFrame(rows).round(2).to_markdown(index=False))
    for m in ("baseline", "challenger"):
        x = R[R.model == m]
        for size, uc, qc in ((100, "usd100", "q100"), (800, "usd800", "q800")):
            top = x.loc[x[uc].idxmax()] if len(x) else None
            if top is not None:
                rest = x.drop(top.name)
                md(f"\n{m} {size}: total ${x[uc].sum():+.2f} ({100 * x[uc].sum() / max(x[qc].sum(), 1):+.2f}¢/filled); largest winning game "
                   f"{top.espn_id} ${top[uc]:+.2f}; without it ${rest[uc].sum():+.2f} ({100 * rest[uc].sum() / max(rest[qc].sum(), 1):+.2f}¢/filled).")

    # ---------------- 2 replay 100 vs 800
    md("\n\n## 2. 100 vs 800 on identical signals and tape\n")
    md(f"Nested (100 sequence = 800 sequence truncated): {R.nested.mean():.0%} of {len(R)} signals.\n")
    rows = []
    for m, x in R.groupby("model"):
        inc = x.q800 - x.q100
        rows.append({"model": m, "signals": len(x), "orders with fill": int((x.q800 > 0).sum()), "contracts 100": x.q100.sum(), "contracts 800": x.q800.sum(),
                     "increment contracts": inc.sum(), "of which same print": x.inc_same_print.sum(), "of which later prints": x.inc_later.sum(),
                     "increment $": x.inc_usd.sum(), "increment ¢/contract": 100 * x.inc_usd.sum() / inc.sum() if inc.sum() else np.nan,
                     "$ on same-print extras": (x.pnl_c * x.inc_same_print / 100).sum(), "$ on later-print extras": (x.pnl_c * x.inc_later / 100).sum(),
                     "markout +15 s ¢/contract (all 800 fills)": x.mk15_c_sum.sum() / max(x.q800.sum(), 1),
                     "markout +30 s": x.mk30_c_sum.sum() / max(x.q800.sum(), 1), "markout +60 s": x.mk60_c_sum.sum() / max(x.q800.sum(), 1),
                     "markout +60 s on increment only": x.inc_mk60_c_sum.sum() / max(inc.sum(), 1),
                     "settlement ¢/contract (800)": 100 * x.usd800.sum() / max(x.q800.sum(), 1)})
    md(pd.DataFrame(rows).round(2).T.to_markdown())
    w = R[R.model == "challenger"].assign(inc=lambda t: t.q800 - t.q100).sort_values("inc_usd")
    md("\nChallenger games driving the increment (worst five by incremental $):\n",
       w[["espn_id", "sched_date", "ticker", "no_bid", "under", "q100", "q800", "inc_same_print", "inc_later", "inc_usd"]].head(5).round(2).to_markdown(index=False))

    # ---------------- 3 coefficients
    md("\n\n## 3. Actionable coefficients (data available before the post / cancel decision)\n")
    md("Posting: OLS of incremental $ (800 vs 100, unfilled = 0) on standardized predictors; per-fold sign; game bootstrap CI (pooled).\n")
    X = R.assign(disagree_c=100 * (R.p_model - R.p_mkt)).copy()
    feats = ["spread_c", "pre_prints_120s", "nb_move_pre60_c", "disagree_c"]
    Z = X.dropna(subset=feats)
    zs = (Z[feats] - Z[feats].mean()) / Z[feats].std().replace(0, 1)
    def ols(Xm, y):
        X1 = np.column_stack([np.ones(len(y)), Xm]); return np.linalg.lstsq(X1, y, rcond=None)[0][1:]
    b0 = ols(zs.to_numpy(), Z.inc_usd.to_numpy())
    bs = [ols(zs.to_numpy()[i], Z.inc_usd.to_numpy()[i]) for i in (RNG.integers(0, len(Z), len(Z)) for _ in range(1000))]
    lo, hi = np.percentile(bs, [2.5, 97.5], axis=0)
    folds = sorted(Z.fold.unique())
    signs = {f: [("+" if v > 0 else "−") for v in ols(zs[Z.fold == fd].to_numpy(), Z[Z.fold == fd].inc_usd.to_numpy())] if (Z.fold == fd).sum() > 8 else ["·"] * 4
             for f, fd in zip(folds, folds)}
    md(pd.DataFrame({"predictor (per 1 SD)": feats, "SD": Z[feats].std().round(2).to_numpy(), "$ per signal": b0, "lo": lo, "hi": hi,
                     **{f"fold {f}": [signs[f][i] for i in range(4)] for f in folds}}).round(2).to_markdown(index=False))
    md(f"\n{len(Z)} signals ({Z.espn_id.nunique()} games, both models pooled; a game picked by both counts twice).\n")
    Sx = S.dropna(subset=["nb_move_since_post_c"])
    md("\nResting: $ filled in the next 15 s on the remaining quantity vs NEW neighbour move since posting (¢, + = toward the over) "
       "and seconds since posting.\n")
    zs2 = (Sx[["nb_move_since_post_c", "secs"]] - Sx[["nb_move_since_post_c", "secs"]].mean()) / Sx[["nb_move_since_post_c", "secs"]].std()
    b2 = ols(zs2.to_numpy(), Sx.usd.to_numpy())
    ids = Sx.espn_id.unique(); pos = {g: np.where(Sx.espn_id.to_numpy() == g)[0] for g in ids}
    bs2 = []
    for _ in range(500):
        ii = np.concatenate([pos[g] for g in RNG.choice(ids, len(ids))]); bs2.append(ols(zs2.to_numpy()[ii], Sx.usd.to_numpy()[ii]))
    lo2, hi2 = np.percentile(bs2, [2.5, 97.5], axis=0)
    md(pd.DataFrame({"predictor (per 1 SD)": ["neighbour move since posting", "seconds since posting"], "SD": Sx[["nb_move_since_post_c", "secs"]].std().round(2).to_numpy(),
                     "$ per slice": b2, "lo": lo2, "hi": hi2}).round(3).to_markdown(index=False))
    adv = Sx[Sx.nb_move_since_post_c >= 2]
    md(f"\nSlices after the neighbours moved ≥ 2¢ toward the over: {len(adv)} slices, fills {adv.filled.sum():.0f} contracts, ${adv.usd.sum():+.2f} "
       f"({100 * adv.usd.sum() / max(adv.filled.sum(), 1):+.2f}¢/contract) vs all other slices ${Sx.usd.sum() - adv.usd.sum():+.2f} "
       f"({100 * (Sx.usd.sum() - adv.usd.sum()) / max(Sx.filled.sum() - adv.filled.sum(), 1):+.2f}¢/contract).\n")

    # ---------------- 4 bot comparison
    md("\n## 4. Bot comparison (fit adaptive rule on folds before 2026-11-20, score on 2026-11-20 onward)\n")
    def policy(x, sl, size_big, spread_max, cancel_c):
        usd, vol, per_game = 0.0, 0.0, {}
        for r in x.itertuples():
            size = size_big if r.spread_c <= spread_max else 100
            s = sl[(sl.espn_id == r.espn_id) & (sl.model == r.model)].sort_values("secs")
            rem, u, v = float(size), 0.0, 0.0
            for z in s.itertuples():
                if rem <= 0: break
                if cancel_c is not None and not np.isnan(z.nb_move_since_post_c) and z.nb_move_since_post_c >= cancel_c: break
                got = min(rem, z.filled); u += r.pnl_c * got / 100; v += got; rem -= got
            usd += u; vol += v; per_game[r.espn_id] = u
        return usd, vol, per_game
    early, late = R[R.sched_date < "2026-11-20"], R[R.sched_date >= "2026-11-20"]
    elig_late = k[k.sched_date >= "2026-11-20"].espn_id.nunique()
    weeks = max((pd.Timestamp("2026-11-23") - pd.Timestamp("2026-11-20")).days + 1, 1) / 7
    grid = list(product([800], [1, 2, 3, 99], [1, 2, 3, None]))
    out = []
    for m in ("baseline", "challenger"):
        best = max(grid, key=lambda gp: policy(early[early.model == m], S, *gp)[0])
        for lab, gp in (("fixed 100", (100, 99, None)), ("fixed 800", (800, 99, None)),
                        (f"adaptive (800 if spread ≤ {best[1]}¢ else 100; " + (f"cancel if neighbours move ≥ {best[2]}¢ toward over)" if best[2] is not None else "no cancel)"), best)):
            usd, vol, pg = policy(late[late.model == m], S, *gp)
            out.append({"model": m, "policy": lab, "signals": int((late.model == m).sum()), "contracts filled": vol, "$ total": usd,
                        "$ per eligible game": usd / max(elig_late, 1), "$ per calendar week": usd / weeks,
                        "worst game $": min(pg.values()) if pg else np.nan})
    md(f"Scored block: {late.sched_date.min()} … {late.sched_date.max()}, {elig_late} eligible mid-major games.\n", pd.DataFrame(out).round(2).to_markdown(index=False))
    (HERE / "FILLSTUDY.md").write_text("\n".join(MD))
    print("\n".join(MD))


if __name__ == "__main__":
    main()
