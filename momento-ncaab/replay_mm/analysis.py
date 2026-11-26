"""Aggregate per-game replay rows into per-policy metrics, paired comparisons (game-clustered bootstrap), selection on DEV, EVAL report, capacity/latency."""
import glob, json, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from replay_mm import policies

OUT = Path.home() / "MomentoArchive" / "ncaab" / "replay_mm"
RESULTS = Path(__file__).resolve().parents[1] / "hist" / "replay_mm_results.json"
REPS = 2000
SPLIT_DAYS = {"DEV": 15, "EVAL": 6}          # calendar schedule dates 11-03..11-17 and 11-18..11-23

def load(tag):
    fs = sorted(glob.glob(str(OUT / tag / "*.parquet")))
    return pd.concat([pd.read_parquet(f) for f in fs], ignore_index=True) if fs else pd.DataFrame()

def boot_ci(d, seed=7):
    d = np.asarray(d, float)
    if len(d) == 0: return [None, None, None]
    rng = np.random.default_rng(seed); idx = rng.integers(0, len(d), (REPS, len(d))); m = d[idx].mean(axis=1)
    return [float(d.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]

def metrics(g, split):
    """g: rows of ONE configuration over a set of games (eligible games only)."""
    n = len(g); ent = g[g.entered]; acq = g.acq.sum(); days = SPLIT_DAYS.get(split, None)
    def med(c):
        x = ent[c].dropna(); return float(x.median()) if len(x) else None
    mk = {h: (float(g[f"mo{h}_num"].sum() / g[f"mo{h}_den"].sum()) if g[f"mo{h}_den"].sum() > 0 else None) for h in (15, 30, 60)}
    nl = g.net_liq; ns = g.net_settle
    top = nl.max() if n else 0
    out = {"eligible_games": int(n), "opportunities": int(g.opps.sum()), "entered_games": int(g.entered.sum()), "fully_closed_games": int((g.closed & g.entered).sum()),
           "p_entry_fill_given_eligible": float(g.entered.mean()) if n else None, "e_net_liq_given_entry": float(nl[g.entered].mean()) if g.entered.any() else None,
           "net_usd_per_eligible_game_liq": float(nl.mean()) if n else None, "net_usd_per_eligible_game_settle": float(ns.mean()) if n else None,
           "net_usd_total_liq": float(nl.sum()), "net_usd_total_settle": float(ns.sum()),
           "net_usd_per_week_liq": float(nl.sum() / (days / 7)) if days else None, "net_usd_per_week_settle": float(ns.sum() / (days / 7)) if days else None,
           "contracts_acquired": float(acq), "net_c_per_acquired_liq": float(100 * nl.sum() / acq) if acq > 0 else None, "net_c_per_acquired_settle": float(100 * ns.sum() / acq) if acq > 0 else None,
           "pct_acquired_resold": float(100 * g.sold.sum() / acq) if acq > 0 else None, "median_s_to_first_exit": med("t_first_exit"), "median_s_to_full_exit": med("t_full_exit"),
           "round_trips": {c: int(g[c].sum()) for c in g.columns if c.startswith("rt_")}, "markout_c_15s": mk[15], "markout_c_30s": mk[30], "markout_c_60s": mk[60],
           "mean_max_adverse_excursion_c": float(ent.mae_c.mean()) if len(ent) else None, "worst_mae_c": float(ent.mae_c.min()) if len(ent) else None,
           "forced_exit_loss_usd": float(g.forced_loss.sum()), "worst_game_usd_liq": float(nl.min()) if n else None, "best_game_usd_liq": float(top),
           "net_usd_liq_ex_largest_winner": float(nl.sum() - top), "games_with_liquidation_shortfall": int((g.shortfall > 1e-9).sum()), "shortfall_contracts": float(g.shortfall.sum()),
           "settlement_carry_contracts_resid": float(g.resid.sum()), "fees_usd": float(g.fees.sum()),
           "attribution_usd": {"spread_capture": float(g.cap.sum()), "resale_drift": float(g.drift.sum()), "settlement_carry": float(g.carry.sum()), "fees": float(-g.fees.sum()),
                               "label": "model-dependent: fair = neighbour-implied NO value (mid fallback) at the fill"},
           "taker_attempts": int(g.taker_attempts.sum()), "taker_failed": int(g.taker_fail.sum()), "taker_contracts_unsupported": float(g.taker_short.sum())}
    return out

def per_config(df, split, key=("policy", "fill", "lat", "qty", "depth")):
    d = df[df.split == split]; res = {}
    for k, g in d[d.eligible].groupby(list(key)): res[k] = (g, metrics(g, split))
    return res

def pair(g, g0):
    m = g.merge(g0[["event", "net_liq", "net_settle"]], on="event", suffixes=("", "_v1"))
    out = {"n": int(len(m))}
    for nm, col in (("liq", "net_liq"), ("settle", "net_settle")):
        mean, lo, hi = boot_ci(m[col] - m[col + "_v1"]); out[f"d_{nm}_per_game"] = mean; out[f"d_{nm}_ci95"] = [lo, hi]
    out["share_games_better"] = float(((m.net_liq - m.net_liq_v1) > 1e-9).mean()) if len(m) else None
    out["share_games_worse"] = float(((m.net_liq - m.net_liq_v1) < -1e-9).mean()) if len(m) else None
    return out

def main_tables(df):
    """policy x fill at latency 1.0, qty 25 for DEV and EVAL, with paired comparison to V1 of the same fill bound."""
    res = {}
    for split in ("DEV", "EVAL"):
        if not (df.split == split).any(): continue
        cfg = per_config(df[(df.lat == 1.0) & (df.qty == 25) & (df.depth == df.fill)], split); tab = {}
        for fl in ("cons", "opt"):
            v1 = cfg[(policies.V1_NAME, fl, 1.0, 25, fl)][0]
            for (pn, f, lat, q, dep), (g, m) in cfg.items():
                if f != fl: continue
                m = dict(m); m["paired_vs_v1"] = pair(g, v1) if pn != policies.V1_NAME else None; tab[f"{pn}@{fl}"] = m
        res[split] = tab
    return res

def choose(main):
    """Predeclared rule: highest DEV net $ per eligible game (liquidation basis), conservative fill bound, among all challengers (V1 excluded)."""
    cand = {k: v for k, v in main["DEV"].items() if k.endswith("@cons") and not k.startswith(policies.V1_NAME)}
    best = max(cand, key=lambda k: cand[k]["net_usd_per_eligible_game_liq"]); return best.split("@")[0]

if __name__ == "__main__":
    df = load("main"); df["entered"] = df.entered.astype(bool); df["eligible"] = df.eligible.astype(bool); df["closed"] = df.closed.astype(bool)
    main = main_tables(df); chosen = choose(main)
    print("chosen", chosen)
    for split in [x for x in ("DEV", "EVAL") if x in main]:
        rows = []
        for k, m in main[split].items():
            if not k.endswith("@cons"): continue
            p = m["paired_vs_v1"]
            rows.append((k, m["eligible_games"], m["entered_games"], round(m["net_usd_per_eligible_game_liq"], 3), round(m["net_usd_per_eligible_game_settle"], 3),
                         None if p is None else round(p["d_liq_per_game"], 3), None if p is None else [round(x, 3) for x in p["d_liq_ci95"]], round(m["pct_acquired_resold"] or 0, 1)))
        rows.sort(key=lambda r: -r[3]); print(split); [print(r) for r in rows[:12]]; print("...V1:", [r for r in rows if r[0].startswith(policies.V1_NAME)])
    json.dump({"chosen": chosen, "main": main}, open(OUT / "main_summary.json", "w"), default=str)
