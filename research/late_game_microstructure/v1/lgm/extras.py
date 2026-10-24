"""Remaining development analyses as reproducible functions (each writes one CSV in artifacts/).

momentum_slopes  unconditional momentum / reversal: slope of the next H s mid change on the last L s change, by regime
repricing        event-aligned repricing profile around made baskets (Hypothesis E)
twin_book        crossed composite book (HOME bid > HOME ask across the two winner markets) and its latency survival
classifier       Family 5: leave-one-game-out follow / fade / ignore classifier on shock triggers
p1_dev           the pre-registered primary test P1 on development games
cross_book_lag   lead-lag between the two winner books (stale-book check)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import DATA, V1
from . import data as D
from . import events as E
from . import fam_e as FE
from . import fam_f as FF
from . import grid as GR
from . import strategies as ST
from . import study as S

ART = V1 / "artifacts"


def momentum_slopes(n_boot: int = 500, seed: int = 1) -> pd.DataFrame:
    p = pd.read_parquet(DATA / "panel_dev.parquet")
    h = p[(p.side == "home") & p.mid.between(3, 97) & (p.spread <= 3)]
    regs = {"Q1-Q3": h.period <= 3, "Q4 >5m": (h.period >= 4) & (h.late_clock > 300),
            "Q4 2-5m": (h.late_clock > 120) & (h.late_clock <= 300), "Q4 1-2m": (h.late_clock > 60) & (h.late_clock <= 120),
            "Q4 <=60s": h.late_clock <= 60}
    rng = np.random.default_rng(seed)
    rows = []
    for name, m in regs.items():
        x = h[m]
        grp = {k: v for k, v in x.groupby("game_key")}
        keys = list(grp)
        for L, H in ((1, 1), (1, 5), (2, 5), (5, 5), (5, 10), (10, 30)):
            d = x[[f"d{L}", f"fm{H}"]].dropna()
            est = np.polyfit(d[f"d{L}"], d[f"fm{H}"], 1)[0]
            bs = []
            for _ in range(n_boot):
                s = pd.concat([grp[k] for k in rng.choice(keys, len(keys))])[[f"d{L}", f"fm{H}"]].dropna()
                if s[f"d{L}"].var() > 0:
                    bs.append(np.polyfit(s[f"d{L}"], s[f"fm{H}"], 1)[0])
            big = x[x[f"d{L}"].abs() >= 3]
            rows.append({"regime": name, "n": len(x), "L": L, "H": H, "slope": est, "lo95": np.percentile(bs, 2.5),
                         "hi95": np.percentile(bs, 97.5), "n_abs_ge3": len(big),
                         "signed_cont_abs_ge3": float((np.sign(big[f"d{L}"]) * big[f"fm{H}"]).mean()) if len(big) else np.nan})
    out = pd.DataFrame(rows)
    out.to_csv(ART / "momentum_slopes.csv", index=False)
    return out


def repricing() -> pd.DataFrame:
    df = FE.aligned_paths(D.dev_games())
    df.to_parquet(DATA / "aligned_dev.parquet")
    df["regime"] = np.select([df.period <= 3, df.late_clock > 300, df.late_clock > 60], ["Q1-Q3", "Q4>5m", "Q4 1-5m"], "last60s")
    df["kind"] = np.where(df.type.isin(["2pt", "3pt"]), "FG", "FT")
    offs = (-5, -2, -1, 0, 0.5, 1, 2, 3, 5, 10, 20, 30)
    rows = []
    for (r, k), x in df.groupby(["regime", "kind"]):
        tot = x["o30.0"].mean()
        rows.append({"regime": r, "kind": k, "n": len(x), "move30_c": tot,
                     **{f"share_{o}s": x[f"o{float(o)}"].mean() / tot for o in offs}})
    out = pd.DataFrame(rows)
    out.to_csv(ART / "repricing_profile.csv", index=False)
    return out


def twin_book(latencies=(0.0, 0.05, 0.1, 0.25)) -> pd.DataFrame:
    rows = []
    for gk in D.dev_games():
        _, raw = GR.load(gk)
        end = D.games().loc[gk, "end_ns"]
        r = raw[(raw.wall_ns < end) & raw.bid.notna() & raw.ask.notna()]
        w, b, a = r.wall_ns.to_numpy(), r.bid.to_numpy(), r.ask.to_numpy()
        bq, aq = r.bid_q.to_numpy(), r.ask_q.to_numpy()
        m = b > a
        starts = np.flatnonzero(m & ~np.r_[False, m[:-1]])
        for i in starts:
            for lat in latencies:
                j = np.searchsorted(w, w[i] + int(lat * 1e9), "right") - 1
                net = b[j] - a[j] - E.fee_c(a[j]) - E.fee_c(100 - b[j])
                rows.append({"game_key": gk, "start_ns": int(w[i]), "latency_s": lat, "cross_c": b[i] - a[i],
                             "net_c": net, "qty": min(bq[j], aq[j])})
    ep = pd.DataFrame(rows)
    ep["positive"] = ep.net_c > 0
    s = ep.groupby("latency_s").apply(lambda d: pd.Series({
        "episodes": d.start_ns.nunique(), "positive_episodes": int(d.positive.sum()),
        "mean_net_if_positive_c": d.net_c[d.positive].mean(),
        "dollars_total_size_le_100": float((d.net_c[d.positive] * d.qty[d.positive].clip(upper=100)).sum() / 100)}),
        include_groups=False).reset_index()
    s.to_csv(ART / "fam6_twin_book.csv", index=False)
    return s


def classifier() -> pd.DataFrame:
    ev = pd.read_parquet(DATA / "triggers" / "abs_L1_2.parquet").reset_index(drop=True)
    fo = ST.simulate(ev, {"latency": 0.25, "mode": "follow", "exit": {"type": "time", "h": 5}})
    fa = ST.simulate(ev, {"latency": 0.25, "mode": "fade", "exit": {"type": "time", "h": 5}})
    x = FF.prep(ev)
    x["pf"], x["pa"] = fo.pnl.to_numpy(), fa.pnl.to_numpy()
    x = x[x.pf.notna() & x.pa.notna()].reset_index(drop=True)
    x["p_fo"] = FF.logo_predict(x, (x.pf > 0).astype(int).to_numpy())
    x["p_fa"] = FF.logo_predict(x, (x.pa > 0).astype(int).to_numpy())
    rows = [{"tau": "all follow", "trades": len(x), "mean_pnl_c": x.pf.mean()},
            {"tau": "all fade", "trades": len(x), "mean_pnl_c": x.pa.mean()}]
    for tau in (0.2, 0.3, 0.4, 0.5):
        act = np.where((x.p_fo >= x.p_fa) & (x.p_fo > tau), "follow", np.where((x.p_fa > x.p_fo) & (x.p_fa > tau), "fade", "ignore"))
        pnl = np.where(act == "follow", x.pf, np.where(act == "fade", x.pa, np.nan))
        t = x.assign(pnl=pnl)[act != "ignore"]
        est, lo, hi, p, n = S.cluster_boot(t, "pnl", 2000) if len(t) else (np.nan,) * 5
        rows.append({"tau": tau, "trades": len(t), "follow": int((act == "follow").sum()), "fade": int((act == "fade").sum()),
                     "mean_pnl_c": est, "lo95": lo, "hi95": hi})
    out = pd.DataFrame(rows)
    out.to_csv(ART / "fam5_classifier_logo.csv", index=False)
    return out


def p1_dev() -> pd.DataFrame:
    spec = {"kind": "rel", "L": [0.5, 1, 2], "thr": 0.08, "regime": {"p_max": 50, "late_max": 60, "margin_abs_max": 6}}
    ev = S.triggers(spec, D.dev_games())
    ev.to_parquet(DATA / "p1_dev.parquet")
    out = S.summarize(ev, ["fm1", "fm2", "fm5", "fm10", "fm30", "pnl_L0.25_h1", "pnl_L0.25_h5", "pnl_L0.25_h10",
                           "hold_L0.25"], 10_000)
    out.to_csv(ART / "p1_dev.csv", index=False)
    return out


def cross_book_lag() -> pd.DataFrame:
    rows = []
    for gk in D.dev_games():
        g, _ = GR.load(gk)
        g = g[~g.after_end & g.period.notna()]
        hm, am = (g.h_bid + g.h_ask) / 2, 100 - (g.a_bid + g.a_ask) / 2
        ok = hm.notna() & am.notna() & ((g.h_ask - g.h_bid) <= 3) & ((g.a_ask - g.a_bid) <= 3)
        x = pd.DataFrame({"dh": hm.diff(), "da": am.diff()})[ok]
        rows.append({"game_key": gk, **{f"lag{k}": x.dh.corr(x.da.shift(-k)) for k in range(-5, 6)},
                     "crossed_frac": float(((g.bid > g.ask) & g.bid.notna()).mean())})
    out = pd.DataFrame(rows)
    out.to_csv(ART / "cross_book_leadlag.csv", index=False)
    return out
