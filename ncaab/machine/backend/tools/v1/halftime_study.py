"""Halftime totals study (SM_V1_SPEC section 5). Step 2: decomposition, persistence, slow/cold, FT-uplift replication, fixture.
DEV = games 2026-11-08..11-17 (thresholds, half level offsets), TEST = 2026-11-18..11-30. Nothing is tuned on TEST: every threshold/offset is a DEV
quantity applied unchanged. Game-level (cluster) bootstrap, B=1000. Output ROOT/halftime/results.json (+ copy under docs/)."""
import sys, pathlib, json, itertools, math
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa

H = ROOT / "halftime"
B = 1000
rng = np.random.default_rng(20261203)
FACT = ["N", "tov", "ftrip", "m2", "m3", "p3", "oreb", "ftp"]

def ppp(f, tov, m2, m3, p3, o, ftp, q3):
    mm = p3 * m3 + (1 - p3) * m2
    efga = (3 * p3 * m3 + 2 * (1 - p3) * m2) / (1 - (1 - mm) * o)
    return (1 - f - tov) * efga + f * ftp * (2 + q3)

def load():
    h = pd.read_parquet(H / "halves.parquet"); pg = pd.read_parquet(H / "pregame.parquet").rename(columns={"tov": "pg_tov", "and1": "pg_and1"})
    fl = pd.read_parquet(H / "fouls.parquet")
    h = h.merge(pg, on=["game_id", "team", "date", "opp"], how="inner")
    # actual rates per team-half
    fga = h.fg2a + h.fg3a
    h["a_tov"] = h.tov / h.poss; h["a_ftrip"] = h.ft_trips / h.poss
    h["a_m2"] = h.fg2m / h.fg2a.clip(lower=1); h["a_m3"] = h.fg3m / h.fg3a.clip(lower=1)
    h["a_p3"] = h.fg3a / fga.clip(lower=1)
    miss = (fga - h.made_fg).clip(lower=1); h["a_oreb"] = h.oreb_cont / miss
    h["a_ftp"] = h.ftm / h.fta.clip(lower=1)
    h["a_efg"] = (h.fg2m + 1.5 * h.fg3m) / fga.clip(lower=1)
    h["a_dur"] = h.dur_sum / h.poss
    h["a_ppp"] = h.pts / h.poss
    h["a_fta_pp"] = h.fta / h.poss
    # starters + 1H foul trouble (starters are known at tip)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True); con.execute("SET memory_limit='1GB'")
    st = con.execute("select game_id, team_id as team, athlete_id as athlete from player_game where starter").fetchdf()
    fl = fl.merge(st, on=["game_id", "team", "athlete"], how="inner")
    ft2 = fl[fl.pf1 >= 2].groupby(["game_id", "team"]).size().rename("starters_2pf")
    ft3 = fl[fl.pf1 >= 3].groupby(["game_id", "team"]).size().rename("starters_3pf")
    h = h.merge(ft2, on=["game_id", "team"], how="left").merge(ft3, on=["game_id", "team"], how="left").fillna({"starters_2pf": 0, "starters_3pf": 0})
    h["split"] = np.where(h.date <= DEV_LAST, "dev", "test")
    # both teams present
    n = h.groupby(["game_id", "half"]).team.transform("count"); h = h[n == 2].copy()
    return h

def expectations(h):
    """Half-specific DEV offsets: expected = pregame model value + (DEV mean actual - DEV mean pregame), per half. Returns offsets dict."""
    dev = h[h.split == "dev"]; off = {}
    for half in (1, 2):
        d = dev[dev.half == half]
        o = {"poss": float((d.poss / d.pace_reg).mean())}          # multiplicative: poss_e = pace_reg * w
        for k, a in (("tov", "a_tov"), ("ftrip", "a_ftrip"), ("m2", "a_m2"), ("m3", "a_m3"), ("p3", "a_p3"), ("oreb", "a_oreb"), ("ftp", "a_ftp")):
            src = {"tov": "pg_tov", "ftrip": "f_trip", "m2": "make2", "m3": "make3", "p3": "p3", "oreb": "oreb", "ftp": "ftp"}[k]
            o[k] = float((d[a] - d[src]).mean())
        off[half] = o
    return off

def apply_expectations(h, off):
    w = h.half.map(lambda x: off[x]["poss"]); h["e_poss"] = h.pace_reg * w
    for k, src in (("tov", "pg_tov"), ("ftrip", "f_trip"), ("m2", "make2"), ("m3", "make3"), ("p3", "p3"), ("oreb", "oreb"), ("ftp", "ftp")):
        h["e_" + k] = (h[src] + h.half.map(lambda x: off[x][k])).clip(1e-4, 1 - 1e-4)
    h["e_ppp_raw"] = ppp(h.e_ftrip, h.e_tov, h.e_m2, h.e_m3, h.e_p3, h.e_oreb, h.e_ftp, h.q3)
    # dev intercept on PPP so DEV residuals have mean zero
    dev = h[h.split == "dev"]
    ic = {half: float((dev[dev.half == half].a_ppp - dev[dev.half == half].e_ppp_raw).mean()) for half in (1, 2)}
    h["e_ppp"] = h.e_ppp_raw + h.half.map(ic); h["e_pts"] = h.e_poss * h.e_ppp
    h["e_dur_raw"] = 1200.0 / h.e_poss                       # expected game-clock seconds per possession
    h["e_efg_raw"] = h.e_m2 * (1 - h.e_p3) + 1.5 * h.e_m3 * h.e_p3
    h["e_fta_raw"] = h.e_ftrip * (2 + h.q3)
    dd = h[h.split == "dev"]
    def icp(a, e): return {half: float((dd[dd.half == half][a] - dd[dd.half == half][e]).mean()) for half in (1, 2)}
    dic, efg_ic, fic = icp("a_dur", "e_dur_raw"), icp("a_efg", "e_efg_raw"), icp("a_fta_pp", "e_fta_raw")
    h["e_dur"] = h.e_dur_raw + h.half.map(dic); h["e_efg"] = h.e_efg_raw + h.half.map(efg_ic); h["e_fta_pp"] = h.e_fta_raw + h.half.map(fic)
    return ic, dic, efg_ic, fic

def shapley(h):
    """Per team-half: contribution of each factor to (model(actual) - model(expected)) in points. 256 subsets, vectorised."""
    act = {"N": h.poss.values, "tov": h.a_tov.values, "ftrip": h.a_ftrip.values, "m2": h.a_m2.values, "m3": h.a_m3.values, "p3": h.a_p3.values, "oreb": h.a_oreb.values, "ftp": h.a_ftp.values}
    exp = {"N": h.e_poss.values, "tov": h.e_tov.values, "ftrip": h.e_ftrip.values, "m2": h.e_m2.values, "m3": h.e_m3.values, "p3": h.e_p3.values, "oreb": h.e_oreb.values, "ftp": h.e_ftp.values}
    q3 = h.q3.values; k = len(FACT); cache = {}
    def V(mask):
        if mask in cache: return cache[mask]
        v = {f: (act[f] if mask >> i & 1 else exp[f]) for i, f in enumerate(FACT)}
        cache[mask] = v["N"] * ppp(v["ftrip"], v["tov"], v["m2"], v["m3"], v["p3"], v["oreb"], v["ftp"], q3); return cache[mask]
    contrib = {f: np.zeros(len(h)) for f in FACT}
    for i, f in enumerate(FACT):
        for mask in range(1 << k):
            if mask >> i & 1: continue
            s = bin(mask).count("1"); wgt = math.factorial(s) * math.factorial(k - s - 1) / math.factorial(k)
            contrib[f] += wgt * (V(mask | 1 << i) - V(mask))
    return contrib, V((1 << k) - 1), V(0)

def cluster_boot_mean(vals, gids, B=B):
    """Game-level bootstrap CI of the mean of per-game values."""
    ug, inv = np.unique(gids, return_inverse=True); s = np.bincount(inv, weights=vals); c = np.bincount(inv).astype(float)
    idx = rng.integers(0, len(ug), (B, len(ug)))
    m = s[idx].sum(1) / c[idx].sum(1); return float(s.sum() / c.sum()), [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]

def wls_boot(X, y, gids, names, B=B):
    ug, inv = np.unique(gids, return_inverse=True); G = len(ug)
    def fit(w):
        sw = np.sqrt(w)[:, None]; beta, *_ = np.linalg.lstsq(X * sw, y * sw[:, 0], rcond=None); return beta
    b0 = fit(np.ones(len(y))); bs = np.empty((B, X.shape[1]))
    for i in range(B):
        cnt = np.bincount(rng.integers(0, G, G), minlength=G).astype(float); bs[i] = fit(cnt[inv])
    return {n: dict(beta=float(b0[j]), ci95=[float(np.percentile(bs[:, j], 2.5)), float(np.percentile(bs[:, j], 97.5))]) for j, n in enumerate(names)}

def main():
    h = load(); off = expectations(h); ic, dic, efg_ic, fic = apply_expectations(h, off)
    res = {"design": {"dev": "2026-11-08..2026-11-17", "test": "2026-11-18..2026-11-30", "bootstrap": f"game-level, B={B}", "forecast": "ncaab-machine-mcs1/1.0.0 rates, PIT (fit on games dated before each game)",
                      "half_offsets_dev_only": off, "ppp_intercepts_dev": ic}}
    h["res_pts"] = h.pts - h.e_pts
    contrib, mact, mexp = shapley(h)
    for f in FACT: h["c_" + f] = contrib[f]
    h["c_model_total"] = mact - mexp; h["c_unmodelled"] = h.pts - h.e_pts - h.c_model_total
    G = h.groupby(["game_id", "half", "split"], as_index=False).agg(date=("date", "first"), pts=("pts", "sum"), e_pts=("e_pts", "sum"), poss=("poss", "sum"), e_poss=("e_poss", "sum"),
                                                                    ftm=("ftm", "sum"), **{"c_" + f: ("c_" + f, "sum") for f in FACT}, c_unmodelled=("c_unmodelled", "sum"), c_model_total=("c_model_total", "sum"))
    G["ppp"] = G.pts / G.poss; G["e_ppp"] = G.e_pts / G.e_poss
    g1 = G[G.half == 1].set_index("game_id"); g2 = G[G.half == 2].set_index("game_id")
    GG = g1.join(g2, lsuffix="_1", rsuffix="_2", how="inner")
    GG["split"] = GG.split_1
    GG["r1_pts"] = GG.pts_1 - GG.e_pts_1; GG["r2_pts"] = GG.pts_2 - GG.e_pts_2
    GG["r1_poss"] = GG.poss_1 - GG.e_poss_1; GG["r2_poss"] = GG.poss_2 - GG.e_poss_2
    GG["r1_ppp"] = GG.ppp_1 - GG.e_ppp_1; GG["r2_ppp"] = GG.ppp_2 - GG.e_ppp_2
    res["n_games"] = {s: int((GG.split == s).sum()) for s in ("dev", "test")}
    dev = GG[GG.split == "dev"]
    # ---------- slow / cold thresholds on DEV only (terciles)
    q_p = float(dev.r1_poss.quantile(1 / 3)); q_e = float(dev.r1_ppp.quantile(1 / 3)); q_t = float(dev.r1_pts.quantile(1 / 3))
    res["thresholds_dev"] = {"slow_if_1H_possession_residual_le": q_p, "cold_if_1H_ppp_residual_le": q_e, "low_scoring_if_1H_points_residual_le": q_t,
                             "rule": "bottom DEV tercile of each continuous residual; categories: slow_cold (both), slow_only, cold_only, neither; residuals kept continuous"}
    GG["slow"] = GG.r1_poss <= q_p; GG["cold"] = GG.r1_ppp <= q_e; GG["low"] = GG.r1_pts <= q_t
    GG["cat"] = np.select([GG.slow & GG.cold, GG.slow, GG.cold], ["slow_cold", "slow_only", "cold_only"], "neither")
    # ---------- 1. shortfall decomposition of low-scoring first halves
    comp = {"possessions": ["c_N"], "turnovers": ["c_tov"], "ft_trips": ["c_ftrip"], "ft_pct": ["c_ftp"], "shot_conversion_2pt_3pt": ["c_m2", "c_m3"], "shot_mix_3pa_share": ["c_p3"],
            "offensive_rebounds": ["c_oreb"], "unmodelled_and1_etc": ["c_unmodelled"]}
    dec = {}
    for s in ("dev", "test"):
        for lab, mask in (("low_1H", GG.low), ("all_1H", GG.low | True)):
            d = GG[(GG.split == s) & mask]
            row = {"n_games": int(len(d)), "mean_1H_total_points": float(d.pts_1.mean()), "mean_expected_1H_points": float(d.e_pts_1.mean())}
            m, ci = cluster_boot_mean(d.r1_pts.values, d.index.values); row["points_vs_expectation"] = {"mean": m, "ci95": ci}
            for name, cols in comp.items():
                v = sum(d[c + "_1"] for c in cols).values
                m, ci = cluster_boot_mean(v, d.index.values); row[name] = {"mean": m, "ci95": ci, "share_of_shortfall": float(m / d.r1_pts.mean()) if abs(d.r1_pts.mean()) > 1e-9 else None}
            dec[f"{s}/{lab}"] = row
    res["shortfall_decomposition_first_half"] = dec
    # ---------- 2. persistence by component (team level, own 1H residual -> own 2H residual)
    T = h[["game_id", "team", "opp", "half", "split", "home", "neutral", "e_poss", "poss", "e_dur", "a_dur", "e_tov", "a_tov", "e_ftrip", "a_ftrip", "e_oreb", "a_oreb", "e_efg", "a_efg", "e_fta_pp", "a_fta_pp",
              "e_ftp", "a_ftp", "e_p3", "a_p3", "e_ppp", "a_ppp", "e_pts", "pts", "starters_2pf", "starters_3pf", "pf", "dur_sum", "ftm", "fta"]].copy()
    comps = {"possession_duration_s": ("a_dur", "e_dur"), "possessions": ("poss", "e_poss"), "turnover_rate": ("a_tov", "e_tov"), "offensive_rebound_rate": ("a_oreb", "e_oreb"),
             "shooting_efg": ("a_efg", "e_efg"), "foul_drawing_fta_per_poss": ("a_fta_pp", "e_fta_pp"), "ft_trip_rate": ("a_ftrip", "e_ftrip"), "ft_pct": ("a_ftp", "e_ftp"),
             "shot_mix_3pa_share": ("a_p3", "e_p3"), "points_per_possession": ("a_ppp", "e_ppp"), "points": ("pts", "e_pts")}
    W = T.pivot_table(index=["game_id", "team"], columns="half", values=list(dict.fromkeys([v for ab in comps.values() for v in ab] + ["starters_2pf", "starters_3pf", "pf", "dur_sum", "ftm", "fta", "poss"])))
    W.columns = [f"{a}_{b}" for a, b in W.columns]; W = W.reset_index()
    meta = T[T.half == 1][["game_id", "team", "opp", "split", "home", "neutral"]]; W = W.merge(meta, on=["game_id", "team"])
    # game context at half: signed margin (team view), pregame game total (expected both teams 2H+1H), opponent 1H residuals
    pts1 = W.pts_1; W["opp_pts_1"] = W.groupby("game_id").pts_1.transform("sum") - pts1
    W["margin_1"] = pts1 - W.opp_pts_1; W["abs_margin_1"] = W.margin_1.abs()
    W["pre_total"] = W.groupby("game_id").apply(lambda d: (d.e_pts_1 + d.e_pts_2).sum()).reindex(W.game_id).values
    W["opp_starters_3pf_1"] = W.groupby("game_id").starters_3pf_1.transform("sum") - W.starters_3pf_1
    pers = {}
    for name, (a, e) in comps.items():
        W["r1"] = W[f"{a}_1"] - W[f"{e}_1"]; W["r2"] = W[f"{a}_2"] - W[f"{e}_2"]
        W["opp_r1"] = W.groupby("game_id").r1.transform("sum") - W.r1
        for s in ("dev", "test", "pooled"):
            d = W[W.split == s] if s != "pooled" else W
            X = np.column_stack([np.ones(len(d)), d.r1, d.opp_r1, d.pre_total - d.pre_total.mean(), d.margin_1, d.abs_margin_1, d.home.astype(float), d.neutral.astype(float),
                                 d.starters_2pf_1, d.starters_3pf_1, d.pf_1])
            nm = ["intercept", "own_1H_residual", "opp_1H_residual", "pregame_total", "margin_1H", "abs_margin_1H", "home", "neutral", "starters_2pf", "starters_3pf", "team_fouls_1H"]
            full = wls_boot(X, d.r2.values, d.game_id.values, nm)
            X0 = np.column_stack([np.ones(len(d)), d.r1]); simple = wls_boot(X0, d.r2.values, d.game_id.values, ["intercept", "own_1H_residual"])
            pers.setdefault(name, {})[s] = {"n_team_games": int(len(d)), "n_games": int(d.game_id.nunique()), "sd_1H_residual": float(d.r1.std()),
                                            "persistence_unadjusted": simple["own_1H_residual"], "persistence_adjusted": full["own_1H_residual"],
                                            "opp_1H_residual_coef": full["opp_1H_residual"], "adjusted_controls": {k: full[k] for k in ("pregame_total", "margin_1H", "abs_margin_1H", "starters_3pf")}}
    res["persistence_team_level"] = pers
    # game-level total points
    gp = {}
    for s in ("dev", "test", "pooled"):
        d = GG if s == "pooled" else GG[GG.split == s]
        X = np.column_stack([np.ones(len(d)), d.r1_pts]); gp[s] = {"n": int(len(d)), "total_points_persistence": wls_boot(X, d.r2_pts.values, d.index.values, ["intercept", "slope"])["slope"]}
        X = np.column_stack([np.ones(len(d)), d.r1_poss, d.r1_ppp * d.e_poss_1]); gp[s]["pace_vs_efficiency_points"] = wls_boot(X, d.r2_pts.values, d.index.values, ["intercept", "poss_1H_residual", "ppp_residual_pts"])
    res["persistence_game_level_points"] = gp
    # ---------- 3. slow / cold categories
    cats = {}
    for s in ("dev", "test"):
        for c in ("slow_cold", "slow_only", "cold_only", "neither"):
            d = GG[(GG.split == s) & (GG.cat == c)]
            if len(d) < 5: cats[f"{s}/{c}"] = {"n": int(len(d))}; continue
            r = {"n": int(len(d))}
            for lab, col in (("1H_points_residual", "r1_pts"), ("2H_points_residual", "r2_pts"), ("1H_possession_residual", "r1_poss"), ("2H_possession_residual", "r2_poss"), ("1H_ppp_residual", "r1_ppp"), ("2H_ppp_residual", "r2_ppp")):
                m, ci = cluster_boot_mean(d[col].values, d.index.values); r[lab] = {"mean": m, "ci95": ci}
            cats[f"{s}/{c}"] = r
    res["slow_cold_categories"] = cats
    # ---------- 4. FT replication of the 2H uplift
    up = {}
    GG["d_pts"] = GG.pts_2 - GG.pts_1; GG["d_ft"] = GG.ftm_2 - GG.ftm_1; GG["d_poss"] = GG.poss_2 - GG.poss_1
    GG["d_fg"] = GG.d_pts - GG.d_ft; GG["d_ppp_pts"] = (GG.ppp_2 - GG.ppp_1) * (GG.poss_1 + GG.poss_2) / 2; GG["d_poss_pts"] = GG.d_poss * (GG.ppp_1 + GG.ppp_2) / 2
    for s in ("dev", "test", "all"):
        d = GG if s == "all" else GG[GG.split == s]
        row = {"n_games": int(len(d))}
        for k in ("d_pts", "d_ft", "d_fg", "d_poss", "d_poss_pts", "d_ppp_pts"):
            m, ci = cluster_boot_mean(d[k].values, d.index.values); row[k] = {"mean": m, "ci95": ci}
        # ratio of means with bootstrap
        ug, inv = np.unique(d.index.values, return_inverse=True); sa = np.bincount(inv, weights=d.d_ft.values); sb = np.bincount(inv, weights=d.d_pts.values)
        idx = rng.integers(0, len(ug), (B, len(ug))); rr = sa[idx].sum(1) / sb[idx].sum(1)
        row["ft_share_of_uplift"] = {"est": float(sa.sum() / sb.sum()), "ci95": [float(np.percentile(rr, 2.5)), float(np.percentile(rr, 97.5))]}
        up[s] = row
    res["second_half_uplift_replication"] = {"earlier_study": "research/ncaab_h2_pace/REPORT.md: +7.8 points 2H-1H, free throws +7.5, pace flat (Nov 2-23, EVAL block now overlaps this sample)", **up,
        "note": "regulation periods only; overlap with the earlier sample, so not an independent confirmation"}
    # ---------- 5. fixture (descriptive) + conditional probability
    need = 144.5 - 60; fx = {"halftime_score": "31-29", "line": 144.5, "first_half_points": 60, "points_needed_second_half": 85.0 if True else None,
                             "per_remaining_regulation_minute": 85 / 20, "first_half_rate_per_min": 60 / 20, "rate_increase_pct": (85 / 20) / (60 / 20) - 1}
    fx["check"] = {"85_over_20": 4.25, "60_over_20": 3.0, "ratio_minus_1": round(4.25 / 3.0 - 1, 4)}
    dv = GG[GG.split == "dev"].copy(); GG["pre_tot"] = GG.e_pts_1 + GG.e_pts_2
    def fitcond(d):
        X = np.column_stack([np.ones(len(d)), d.e_pts_2, d.pts_1 - d.e_pts_1]); beta, *_ = np.linalg.lstsq(X, d.pts_2.values, rcond=None); r = d.pts_2.values - X @ beta
        return beta, r
    beta, r = fitcond(dv); fx["conditional_model"] = {"fit_on": "DEV", "form": "2H total points = a + b*(model expected 2H points) + c*(1H points - model expected 1H points)", "beta": beta.tolist(), "resid_sd": float(r.std(ddof=3)), "n": int(len(dv))}
    pmt = {}
    from math import erf, sqrt
    for exp2 in (66.0, 70.0, 72.0, 75.0):
        pr = []
        for tot1 in (60,):
            for e1 in (66.0, 70.0, 72.0):
                mu = beta[0] + beta[1] * exp2 + beta[2] * (tot1 - e1)
                emp = float((np.array(r) + mu >= 85).mean()); nor = 1 - 0.5 * (1 + erf((85 - mu) / (r.std(ddof=3) * sqrt(2))))
                pr.append({"expected_1H_pts": e1, "expected_2H_pts": exp2, "mu_2H": float(mu), "P_2H_ge_85_empirical_resid": emp, "P_2H_ge_85_normal": float(nor)})
        pmt[str(exp2)] = pr
    fx["P_2H_points_ge_85_given_1H_60_by_expectations"] = pmt
    tt = GG[GG.split == "test"]; Xt = np.column_stack([np.ones(len(tt)), tt.e_pts_2, tt.pts_1 - tt.e_pts_1]); mu = Xt @ beta
    sd = r.std(ddof=3); thr = (tt.e_pts_1 + tt.e_pts_2).median() / 2 + 0  # evaluate calibration of P(2H >= its model-mean + 4) as a descriptive check
    for dlt in (-5, 0, 5):
        p = 1 - 0.5 * (1 + np.vectorize(erf)((mu + dlt - mu) / (sd * sqrt(2))))
        fx.setdefault("test_calibration_of_normal_conditional", {})[f"P(2H >= mu{dlt:+d}) predicted vs observed"] = [float(p.mean()), float((tt.pts_2.values >= mu + dlt).mean())]
    fx["status"] = "descriptive: the ratio is a feature; the probability comes from the conditional distribution (regulation only; OT is a separate, contract-defined add-on)"
    res["fixture_144_5"] = fx
    # ---------- 6. priors for the live session
    prior = {}
    for name in ("possession_duration_s", "possessions", "turnover_rate", "offensive_rebound_rate", "shooting_efg", "foul_drawing_fta_per_poss", "ft_trip_rate", "ft_pct", "shot_mix_3pa_share", "points_per_possession", "points"):
        p = pers[name]["pooled"]; prior[name] = {"persistence_adjusted_pooled": p["persistence_adjusted"], "persistence_unadjusted_pooled": p["persistence_unadjusted"],
                                                 "dev": pers[name]["dev"]["persistence_adjusted"]["beta"], "test": pers[name]["test"]["persistence_adjusted"]["beta"]}
    res["priors_for_live"] = {"how_to_use": "2H residual of a component ~ persistence * (1H residual vs M1 pregame expectation, per team); residual = actual - expected where expected = M1 pregame rate + half-specific DEV offset", "values": prior}
    json.dump(res, open(H / "results.json", "w"), indent=1, default=float)
    print(json.dumps({k: res[k] for k in ("n_games", "thresholds_dev")}, indent=1))
    return res

if __name__ == "__main__":
    main()
