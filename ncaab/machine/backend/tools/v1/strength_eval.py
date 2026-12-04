"""Spec 3A + 4.1 evidence. (1) store counts, (2) previous-season ratings from the COMPLETE prior season, (3) DEV rolling-origin tuning of tau / carry-over,
(4) walk-forward on EVAL with a saved rating snapshot per as-of date, (5) pregame JOINT baseline (shared pace) scored vs M1 1.1.0 / flat / market on the same games.
Outputs under ROOT/strength/. DEV = games <= DEV_LAST."""
import json, sys, pathlib, math, itertools
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, str(pathlib.Path(__file__).parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from common import *   # noqa
from ncaab_machine import strength as S
OUT = ROOT / "strength"; (OUT / "snapshots").mkdir(parents=True, exist_ok=True)
con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True); con.execute("pragma memory_limit='2GB'")
# ---------------- (1) counts
cnt = {}
for season in ("2024-25", "2025-26", "2026-27"):
    g = con.execute("select count(*), sum(completed::int) from games where season=?", [season]).fetchone()
    di = {r[0] for r in con.execute("select team_id from team_conference where season=? and conference_group_id is not null", [season]).fetchall()}
    sides = con.execute("select home_team_id, away_team_id, completed from games where season=?", [season]).fetchall()
    allt = {t for h, a, c in sides for t in (h, a)}
    nd = allt - di
    usable = con.execute("select count(distinct game_id) from team_game where season=? and fga>0 and points is not null", [season]).fetchone()[0]
    ndg = sum(1 for h, a, c in sides if c and ((h not in di) or (a not in di)))
    both = sum(1 for h, a, c in sides if c and h in di and a in di)
    cnt[season] = {"games": int(g[0]), "completed": int(g[1]), "usable_team_game_games": int(usable), "distinct_D1_teams": len(di), "distinct_team_ids_in_games": len(allt),
                   "distinct_nonD1_opponents": len(nd), "completed_D1_vs_D1": both, "completed_with_nonD1_side": ndg}
print(json.dumps(cnt, indent=1), flush=True)
# ---------------- rows
def season_rows(season):
    q = """select strftime(g.date_et,'%Y-%m-%d') date, g.game_id, t.team_id team, case when t.home then g.away_team_id else g.home_team_id end opp, t.home, g.neutral_site neutral,
           coalesce(case when t.home then g.home_conf_id else g.away_conf_id end,'NONE') team_conf, coalesce(case when t.home then g.away_conf_id else g.home_conf_id end,'NONE') opp_conf,
           t.points, t.fga, t.oreb, t.tov, t.fta, g.periods
           from team_game t join games g using(game_id) where t.season=? and g.completed and t.fga > 0 and t.points is not null"""
    df = con.execute(q, [season]).fetchdf()
    df["poss"] = S.box_poss(df.fga, df.oreb, df.tov, df.fta)
    df = df[(df.poss > 40) & (df.poss < 110)]
    df["eff"] = 100.0 * df.points / df.poss
    df["logposs"] = np.log(df.poss * 40.0 / (40.0 + 5.0 * (df.periods.fillna(2) - 2).clip(lower=0)))
    df["team_conf"] = df.team_conf.astype(str); df["opp_conf"] = df.opp_conf.astype(str)
    return df.to_dict("records")
r26, r25, r24 = season_rows("2026-27"), season_rows("2025-26"), season_rows("2024-25")
print("rows", len(r26), len(r25), len(r24), flush=True)
# ---------------- (2) previous-season ratings = the COMPLETE 2025-26 season (ended before 2026-27 began)
last25 = max(r["date"] for r in r25); first26 = min(r["date"] for r in r26)
assert last25 < first26, "previous season must end before the target season starts"
prev = S.fit_ratings(r25, as_of="2026-09-01")
(OUT / "prev_2025-26_full_season.json").write_text(json.dumps(prev.__dict__, default=float))
# returning minutes share: minutes of players on the 2026-27 roster who played for the SAME team in 2025-26 / that team's 2025-26 minutes
mins = con.execute("select team_id, athlete_id, sum(minutes) m from player_game where season='2025-26' and minutes>0 group by 1,2").fetchdf()
ros = con.execute("select team_id, athlete_id from rosters where season='2026-27'").fetchdf()
tot = mins.groupby("team_id").m.sum(); rs = set(zip(ros.team_id, ros.athlete_id))
ret = (mins[[(t, a) in rs for t, a in zip(mins.team_id, mins.athlete_id)]].groupby("team_id").m.sum() / tot).fillna(0).to_dict()
ret = {t: float(ret.get(t, 0.0)) for t in tot.index}
print("returning minutes share: mean", np.mean(list(ret.values())).round(3), "sd", np.std(list(ret.values())).round(3), flush=True)
# ---------------- (3) DEV tuning
dates = sorted({r["date"] for r in r26}); dev_dates = [d for d in dates if d <= DEV_LAST]
origins = [d for d in dev_dates if sum(1 for r in r26 if r["date"] < d) >= 500]
def heldout(h, ds, with_prev=True):
    se_e, se_p, n = 0.0, 0.0, 0
    for d in ds:
        tr = [r for r in r26 if r["date"] < d]; te = [r for r in r26 if r["date"] == d]
        if len(tr) < 100: continue
        rt = S.fit_ratings(tr, as_of=d, hyper=h, prev=prev if with_prev else None, ret=ret)
        z = {"off": 0.0, "def": 0.0, "pace": 0.0}
        for r in te:
            t, o = rt.teams.get(r["team"], z), rt.teams.get(r["opp"], z)
            hx = S._hx(r); pe = rt.mu + hx * rt.home + t["off"] + o["def"]; pp = rt.mu_p + t["pace"] + o["pace"]
            se_e += (r["eff"] - pe) ** 2; se_p += (r["logposs"] - pp) ** 2; n += 1
    return se_e / n, se_p / n
res = {}
best = None
for tau, cc, g0, g1 in itertools.product((2.0, 4.0, 8.0), (0.0, 1.0), (0.0, 0.2, 0.5), (0.0, 1.0, 2.0)):
    e, _ = heldout(S.Hyper(tau=tau, tau_conf=6.0, tau_home=4.0, g0=g0, g1=g1, conf_carry=cc), origins); res[f"eff|{tau}|{cc}|{g0}|{g1}"] = e
    if best is None or e < best[0]: best = (e, tau, cc, g0, g1)
nc = min(heldout(S.Hyper(tau=tau, tau_conf=tc, tau_home=th_), origins, with_prev=False)[0] for tau, tc, th_ in itertools.product((2.0, 4.0, 8.0), (6.0, 12.0, 25.0), (1.5, 4.0)))
res["no_carry_best_over_tau_grid"] = nc
print("DEV eff MSE best", best, "best WITHOUT carry-over", nc, flush=True)
bp = None
EH = dict(tau=best[1], tau_conf=6.0, tau_home=4.0, conf_carry=best[2], g0=best[3], g1=best[4])
for tp, gp0, gp1 in itertools.product((0.03, 0.06, 0.1), (0.0, 0.3, 0.6, 0.9), (0.0, 1.0, 2.0)):
    _, p = heldout(S.Hyper(**EH, tau_pace=tp, gp0=gp0, gp1=gp1), origins); res[f"pace|{tp}|{gp0}|{gp1}"] = p
    if bp is None or p < bp[0]: bp = (p, tp, gp0, gp1)
pnc = min(heldout(S.Hyper(**EH, tau_pace=tp), origins, with_prev=False)[1] for tp in (0.03, 0.06, 0.1))
print("DEV pace MSE best", bp, "best WITHOUT carry-over", pnc, flush=True)
H = S.Hyper(**EH, tau_pace=bp[1], gp0=bp[2], gp1=bp[3])
Hnone = S.Hyper(**{**EH, "g0": 0.0, "g1": 0.0}, tau_pace=bp[1])       # same priors, no carry-over (ablation reference)
# ---------------- JointSpec from DEV held-out residuals (same walk-forward, frozen H)
def walk(ds, hyper, with_prev, save=False):
    recs = []
    for d in ds:
        tr = [r for r in r26 if r["date"] < d]; te = [r for r in r26 if r["date"] == d]
        if len(tr) < 100: continue
        rt = S.fit_ratings(tr, as_of=d, hyper=hyper, prev=prev if with_prev else None, ret=ret)
        if save:
            (OUT / "snapshots" / f"{d}.json").write_text(json.dumps(rt.__dict__, default=float))
        gm = {}
        for r in te: gm.setdefault(r["game_id"], []).append(r)
        for gid, v in gm.items():
            if len(v) != 2: continue
            hm = next(x for x in v if x["home"]); aw = next(x for x in v if not x["home"])
            pm = S.predict_means(rt, hm["team"], aw["team"], bool(hm["neutral"]))
            recs.append(dict(game_id=gid, date=d, home=hm["team"], away=aw["team"], neutral=bool(hm["neutral"]), act_home=int(hm["points"]), act_away=int(aw["points"]),
                             act_poss=float(np.exp(0.5 * (hm["logposs"] + aw["logposs"]))), eff_h=hm["eff"], eff_a=aw["eff"], snapshot_sha256=rt.sha256,
                             n_home=pm["n_games_home"], n_away=pm["n_games_away"], **{k: pm[k] for k in ("poss", "eff_home", "eff_away", "mu_home", "mu_away")}))
    return pd.DataFrame(recs)
dev_pred = walk(origins, H, True)
rp = np.log(dev_pred.act_poss / dev_pred.poss); eh = dev_pred.eff_h - dev_pred.eff_home; ea = dev_pred.eff_a - dev_pred.eff_away
spec = S.JointSpec(sigma_logposs=float(rp.std()), sigma_eff=float(np.sqrt(0.5 * (eh.var() + ea.var()))), rho_eff=float(np.corrcoef(eh, ea)[0, 1]))
print("JointSpec (DEV held-out)", spec, flush=True)
ev_dates = [d for d in dates if d > DEV_LAST]
ev_pred = walk(ev_dates, H, True, save=True)
ev_none = walk(ev_dates, Hnone, False)
# ---------------- joint samples + scoring on matched games
def crps_ens(x, y):
    x = np.sort(np.asarray(x, float)); n = x.size
    return float(np.abs(x - y).mean() - ((2 * np.arange(1, n + 1) - n - 1) * x).sum() / n ** 2)
def score(pred, label):
    rows = []
    for r in pred.itertuples():
        h, a = S.joint_samples({"poss": r.poss, "eff_home": r.eff_home, "eff_away": r.eff_away}, spec, 4000, int(r.game_id) % (2 ** 31))
        tot, mar = h + a, h - a
        rows.append(dict(game_id=r.game_id, crps_t=crps_ens(tot, r.act_home + r.act_away), crps_m=crps_ens(mar, r.act_home - r.act_away),
                         p_home=float((mar > 0).mean()), m_total=float(tot.mean()), m_margin=float(mar.mean()), sd_total=float(tot.std()), sd_margin=float(mar.std()),
                         corr_hw=float(np.corrcoef(h, a)[0, 1]), q05_t=float(np.quantile(tot, .05)), q95_t=float(np.quantile(tot, .95)), q05_m=float(np.quantile(mar, .05)), q95_m=float(np.quantile(mar, .95))))
    d = pred.merge(pd.DataFrame(rows), on="game_id")
    d["brier"] = (d.p_home - (d.act_home > d.act_away)) ** 2; d["ll"] = -np.log(np.clip(np.where(d.act_home > d.act_away, d.p_home, 1 - d.p_home), 1e-4, 1))
    d["ae_t"] = (d.m_total - d.act_home - d.act_away).abs(); d["ae_m"] = (d.m_margin - (d.act_home - d.act_away)).abs()
    d.to_parquet(OUT / f"joint_baseline_{label}.parquet"); return d
J = score(ev_pred, "carry"); Jn = score(ev_none, "nocarry"); Jd = score(dev_pred, "dev_heldout")
m1 = pd.read_parquet(ROOT / "eval/eval_games_scored_1.1.0.parquet").set_index("game_id")
Jm = J.set_index("game_id").join(m1[["crps_t_model", "crps_m_model", "brier_model", "ll_model", "crps_t_flat", "crps_m_flat", "brier_flat", "crps_t_mkt", "crps_m_mkt", "brier_mkt", "has_line"]], how="inner")
rng = np.random.default_rng(20261203)
def pb(d):
    d = np.asarray(d, float); d = d[~np.isnan(d)]
    bm = d[rng.integers(0, d.size, (2000, d.size))].mean(1); return {"n": int(d.size), "mean": float(d.mean()), "lo": float(np.percentile(bm, 2.5)), "hi": float(np.percentile(bm, 97.5))}
summ = {"counts": cnt, "prev_season": {"as_of": prev.as_of, "n_games": prev.n_games, "last_game_date": last25, "first_target_date": first26, "connectivity": prev.connectivity},
        "returning_minutes_share": {"mean": float(np.mean(list(ret.values()))), "sd": float(np.std(list(ret.values()))), "n_teams": len(ret)},
        "hyper": H.__dict__, "dev_grid_best_eff": {"mse": best[0], "tau": best[1], "conf_carry": best[2], "g0": best[3], "g1": best[4], "best_no_carry_mse": nc, "grid": {k: v for k, v in res.items() if k.startswith("eff|")}},
        "dev_grid_best_pace": {"mse": bp[0], "tau_pace": bp[1], "gp0": bp[2], "gp1": bp[3], "best_no_carry_mse": pnc},
        "joint_spec": spec.__dict__, "n_eval_games": int(len(J)), "n_dev_heldout_games": int(len(Jd)),
        "eval": {"carry": {c: float(J[c].mean()) for c in ("crps_t", "crps_m", "brier", "ll", "ae_t", "ae_m")}, "nocarry": {c: float(Jn[c].mean()) for c in ("crps_t", "crps_m", "brier", "ll", "ae_t", "ae_m")}},
        "carry_minus_nocarry": {c: pb(J.set_index("game_id")[c] - Jn.set_index("game_id")[c]) for c in ("crps_t", "crps_m", "brier", "ll")},
        "carry_minus_nocarry_early(<=4 games either team)": {c: pb((J.set_index("game_id")[c] - Jn.set_index("game_id")[c])[(J.set_index("game_id").n_home <= 4) | (J.set_index("game_id").n_away <= 4)]) for c in ("crps_t", "crps_m", "brier")},
        "vs_M1_1.1.0_all": {"crps_t": pb(Jm.crps_t - Jm.crps_t_model), "crps_m": pb(Jm.crps_m - Jm.crps_m_model), "brier": pb(Jm.brier - Jm.brier_model), "ll": pb(Jm.ll - Jm.ll_model)},
        "vs_flat_all": {"crps_t": pb(Jm.crps_t - Jm.crps_t_flat), "crps_m": pb(Jm.crps_m - Jm.crps_m_flat), "brier": pb(Jm.brier - Jm.brier_flat)},
        "vs_market_lined": {"crps_t": pb((Jm.crps_t - Jm.crps_t_mkt)[Jm.has_line]), "crps_m": pb((Jm.crps_m - Jm.crps_m_mkt)[Jm.has_line]), "brier": pb((Jm.brier - Jm.brier_mkt)[Jm.has_line])},
        "mean_bias": {"total": float((J.m_total - J.act_home - J.act_away).mean()), "margin": float((J.m_margin - (J.act_home - J.act_away)).mean())},
        "coverage_90": {"total": float(((J.act_home + J.act_away >= J.q05_t) & (J.act_home + J.act_away <= J.q95_t)).mean()), "margin": float((((J.act_home - J.act_away) >= J.q05_m) & ((J.act_home - J.act_away) <= J.q95_m)).mean())},
        "mean_corr_between_team_scores": float(J.corr_hw.mean()), "actual_corr_between_team_scores_eval": float(np.corrcoef(J.act_home, J.act_away)[0, 1]),
        "snapshots_saved": len(list((OUT / "snapshots").glob("*.json"))), "m1_1.1.0_means": {c: float(Jm[c].mean()) for c in ("crps_t_model", "crps_m_model", "brier_model")}}
(OUT / "strength_summary.json").write_text(json.dumps(summ, indent=1, default=float))
print(json.dumps({k: summ[k] for k in ("hyper", "joint_spec", "eval", "carry_minus_nocarry", "vs_M1_1.1.0_all", "vs_market_lined", "mean_bias", "coverage_90")}, indent=1, default=float))
