"""SM V1 section 6, checkpoint level, on the supervisor holdout replay batch (141 games). Protocol: validation/protocol.json + protocol_checkpoint_addendum.json (frozen first)."""
from __future__ import annotations
import json, pickle, sys, os, math
from collections import Counter, defaultdict
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S
from ncaab_machine.mm import baselines as B
from pathlib import Path
EXP = Path.home() / "MomentoArchive/ncaab/machine/export/site/v1"; PRED_F = Path.home() / "MomentoArchive/ncaab/machine/v1/predictions_holdout/predictions/predictions.jsonl"
VAL = C.MACHINE / "docs/models/validation"
rows = [json.loads(l) for l in open(PRED_F)]
games = {}
for f in (EXP / "games").glob("*.json"):
    d = json.load(open(f)); games[d["game"]["gid"]] = d
gids = sorted(games)
h = C.hist.History(); G = h.by_gid
dev_games = [g for g in h.games if g["date"] <= "2026-11-17"]
elo = B.fit_elo(dev_games); ELO = B.Elo(elo["k"], elo["hfa"]).run(h.games)
# ---------------- baseline residual sds from TRAIN+DEV checkpoints (DB plays, never the holdout)
con = duckdb.connect(str(C.hist.db_path()), read_only=True); con.execute("pragma memory_limit='1GB'")
dev_ids = [g["gid"] for g in dev_games]
q = f"""with p as (select game_id, seq, period, clock_seconds, type_text, home_score, away_score from plays where season='2026-27' and game_id in ({','.join("'"+g+"'" for g in dev_ids)}))
 select game_id, 'halftime' ck, arg_min(home_score, seq) hs, arg_min(away_score, seq) as_, arg_min(clock_seconds, seq) cl from p where period=1 and type_text='End Period' group by 1
 union all select game_id, 'media_2h', arg_min(home_score, seq), arg_min(away_score, seq), arg_min(clock_seconds, seq) from p where period=2 and type_text='OfficialTVTimeOut' group by 1"""
st = con.execute(q).fetchdf()
mean_total = float(np.mean([g["hs"] + g["as"] for g in dev_games]))
def rfrac(ck, clock): return 0.5 if ck == "halftime" else float(clock) / 2400.0
SD = {}
for ck in ("halftime", "media_2h"):
    s = st[st.ck == ck]; em, et = [], []
    for r in s.itertuples():
        g = G.get(r.game_id)
        if g is None or r.hs is None: continue
        rr = rfrac(ck, r.cl)
        em.append((g["hs"] - g["as"]) - ((r.hs - r.as_) + rr * ELO[g["gid"]])); et.append((g["hs"] + g["as"]) - ((r.hs + r.as_) + rr * mean_total))
    SD[ck] = {"margin_sd": float(np.std(em)), "margin_bias": float(np.mean(em)), "total_sd": float(np.std(et)), "total_bias": float(np.mean(et)), "n": len(em)}
# ---------------- collect arms
def pg(m): return {r["gid"]: r["payload"] for r in rows if r["kind"] == "pregame" and r["model"] == m}
PRE = {m: pg(m) for m in sorted({r["model"] for r in rows if r["kind"] == "pregame"})}
LIVE = defaultdict(dict)   # (arm, ck) -> gid -> payload
for r in rows:
    if r["kind"] == "live": LIVE[(f"{r['model']}x{r['live']}", r["checkpoint"])][r["gid"]] = r["payload"]
y = {g: float(games[g]["game"]["final"]["home"] > games[g]["game"]["final"]["away"]) for g in gids}
am = {g: games[g]["game"]["final"]["home"] - games[g]["game"]["final"]["away"] for g in gids}; at = {g: games[g]["game"]["final"]["home"] + games[g]["game"]["final"]["away"] for g in gids}
state = {(g, ck): games[g]["snapshots"][ck]["state"] for g in gids for ck in ("halftime", "media_2h") if games[g]["snapshots"][ck].get("status") == "ok"}
def K(g, which):
    m = games[g]["market"].get(which); return None if not m or m.get("p_home") is None else float(m["p_home"])
BL = json.load(open(VAL / "pregame_results.json"))["blend"]
def blend(g):
    p5, k = PRE["M5"].get(g, {}).get("p_home"), K(g, "at_forecast")
    return None if p5 is None or k is None else float(S.sigmoid(BL["a_sm"] * S.logit(p5) + BL["b_kalshi"] * S.logit(k) + BL["c"]))
res = {"n_games": len(gids), "baseline_elo": elo, "checkpoint_baseline_sd": SD, "dev_mean_total": mean_total, "pregame": {}, "checkpoints": {}, "paired": {}, "breakdowns": {}, "ablation": {}, "coverage": {}}
def metrics(name, pm, gs, mu_m=None, sd_m=None, mu_t=None, sd_t=None):
    p = np.array([pm[g] for g in gs]); yy = np.array([y[g] for g in gs]); o = {"n": len(gs), **{k: v for k, v in S.summarize(p, yy).items() if k in ("log_loss", "brier", "accuracy", "slope", "ece10")}}
    ok = lambda d: d is not None and all(g in d and d[g] is not None for g in gs)
    if mu_m is not None and ok(mu_m):
        mm_ = np.array([mu_m[g] for g in gs]); a = np.array([am[g] for g in gs]); o.update(margin_MAE=float(np.mean(abs(a - mm_))), margin_bias=float(np.mean(a - mm_)))
        if sd_m and ok(sd_m): sd = np.array([sd_m[g] for g in gs]); o.update(margin_CRPS=float(S.crps_norm(mm_, sd, a).mean()), margin_cov50=float(np.mean(abs(a - mm_) <= .6745 * sd)), margin_cov90=float(np.mean(abs(a - mm_) <= 1.645 * sd)), margin_w90=float(np.mean(3.29 * sd)))
    if mu_t is not None and ok(mu_t):
        mt = np.array([mu_t[g] for g in gs]); a = np.array([at[g] for g in gs]); o.update(total_MAE=float(np.mean(abs(a - mt))), total_bias=float(np.mean(a - mt)))
        if sd_t and ok(sd_t): sd = np.array([sd_t[g] for g in gs]); o.update(total_CRPS=float(S.crps_norm(mt, sd, a).mean()), total_cov50=float(np.mean(abs(a - mt) <= .6745 * sd)), total_cov90=float(np.mean(abs(a - mt) <= 1.645 * sd)), total_w90=float(np.mean(3.29 * sd)))
    return o
def pair(pa, pb, gs, key="log_loss"):
    f = S.logloss_each if key == "log_loss" else S.brier_each; yy = np.array([y[g] for g in gs])
    return S.paired_boot(f([pa[g] for g in gs], yy), f([pb[g] for g in gs], yy))
# ---------------- PREGAME (all models + Elo + Kalshi + blend)
no_elo = [g for g in gids if g not in ELO]; res["games_without_elo_baseline"] = no_elo   # games the history filter dropped (incomplete box) have no PIT Elo: excluded from baseline-matched sets
elo_p = {g: float(S.ndtr(ELO[g] / elo["sd"])) for g in gids if g in ELO}
arms_pre = {"ELO baseline": (elo_p, {g: ELO[g] for g in elo_p}, None, None, None)}
for m, d in PRE.items():
    arms_pre[m] = ({g: v["p_home"] for g, v in d.items()}, {g: v["margin"]["mean"] for g, v in d.items() if v.get("margin")}, {g: v["margin"]["sd"] for g, v in d.items() if v.get("margin")},
                   {g: v["total"]["mean"] for g, v in d.items() if v.get("total")}, {g: v["total"]["sd"] for g, v in d.items() if v.get("total")})
kal = {g: K(g, "at_forecast") for g in gids if K(g, "at_forecast") is not None}; kclose = {g: K(g, "closing") for g in gids if K(g, "closing") is not None}
bl = {g: blend(g) for g in gids if blend(g) is not None}
matched_pre = [g for g in gids if all(g in arms_pre[m][0] for m in ("M1", "M5", "ELO baseline")) and g in kal]
res["pregame"]["matched_n"] = len(matched_pre); res["pregame"]["matched_rule"] = "M1, M5, Elo and a Kalshi at-forecast mid"
res["pregame"]["matched"] = {}
for m, (p, mu, sd, mt, st_) in arms_pre.items():
    gs = [g for g in matched_pre if g in p]
    res["pregame"]["matched"][m] = metrics(m, p, gs, mu if mu else None, sd, mt if mt else None, st_) if gs else None
res["pregame"]["matched"]["KALSHI at forecast"] = metrics("k", kal, matched_pre); res["pregame"]["matched"]["KALSHI at close (ref)"] = metrics("kc", kclose, [g for g in matched_pre if g in kclose])
res["pregame"]["matched"]["SM-KALSHI blend (M5xKalshi)"] = metrics("b", bl, [g for g in matched_pre if g in bl])
res["pregame"]["full_sample"] = {m: metrics(m, p, [g for g in gids if g in p], mu if mu else None, sd, mt if mt else None, st_) for m, (p, mu, sd, mt, st_) in arms_pre.items() if m in ("M1", "M5", "ELO baseline", "M6", "M7", "M8", "M2", "M3", "M4")}
for m in ("M1", "M5", "ELO baseline"):
    res["paired"][f"pregame {m} - Kalshi"] = pair(arms_pre[m][0], kal, matched_pre)
res["paired"]["pregame M5 - ELO"] = pair(arms_pre["M5"][0], arms_pre["ELO baseline"][0], matched_pre); res["paired"]["pregame blend - Kalshi"] = pair(bl, kal, [g for g in matched_pre if g in bl])
res["paired"]["pregame M5 - M1"] = pair(arms_pre["M5"][0], arms_pre["M1"][0], matched_pre)
# ---------------- CHECKPOINTS
for ck in ("halftime", "media_2h"):
    base_p, base_mm, base_mt = {}, {}, {}
    for g in gids:
        if (g, ck) not in state or g not in ELO: continue
        s_ = state[(g, ck)]; rr = rfrac(ck, s_["clock_s"]); mn = s_["home"] - s_["away"]; tn = s_["home"] + s_["away"]
        base_mm[g] = mn + rr * ELO[g] + SD[ck]["margin_bias"]; base_mt[g] = tn + rr * mean_total + SD[ck]["total_bias"]; base_p[g] = float(S.ndtr(base_mm[g] / SD[ck]["margin_sd"]))
    arms = {"ELO-state baseline": (base_p, base_mm, {g: SD[ck]["margin_sd"] for g in base_p}, base_mt, {g: SD[ck]["total_sd"] for g in base_p})}
    for (arm, c), d in LIVE.items():
        if c != ck: continue
        arms[arm] = ({g: v["p_home"] for g, v in d.items()}, {g: v["margin"]["mean"] for g, v in d.items() if v.get("margin")}, {g: v["margin"]["sd"] for g, v in d.items() if v.get("margin")},
                     {g: v["total"]["mean"] for g, v in d.items() if v.get("total")}, {g: v["total"]["sd"] for g, v in d.items() if v.get("total")})
    prim = ["M5xL2", "M1xL2"]
    matched = [g for g in gids if all(g in arms[a][0] for a in ["ELO-state baseline"] + prim)]
    res["checkpoints"][ck] = {"matched_n": len(matched), "matched_rule": "baseline + M5xL2 + M1xL2 present", "arms": {}, "all_arms_on_matched": {}}
    for a, (p, mu, sd, mt, st_) in arms.items():
        gs = [g for g in matched if g in p]
        res["checkpoints"][ck]["arms"][a] = metrics(a, p, gs, mu, sd, mt, st_) if gs else None
    pre_carried = {g: PRE["M5"][g]["p_home"] for g in matched if g in PRE["M5"]}; pre1 = {g: PRE["M1"][g]["p_home"] for g in matched if g in PRE["M1"]}
    res["checkpoints"][ck]["arms"]["M5 pregame carried forward"] = metrics("c5", pre_carried, list(pre_carried)); res["checkpoints"][ck]["arms"]["M1 pregame carried forward"] = metrics("c1", pre1, list(pre1))
    kk = {g: kal[g] for g in matched if g in kal}; res["checkpoints"][ck]["arms"]["KALSHI pregame mid (STALE reference, hours old)"] = metrics("ks", kk, list(kk))
    for a in arms:
        if a == "ELO-state baseline": continue
        gs = [g for g in matched if g in arms[a][0]]
        res["paired"][f"{ck} {a} - ELO-state baseline"] = pair(arms[a][0], arms["ELO-state baseline"][0], gs)
    for mname, car in (("M5", pre_carried), ("M1", pre1)):
        for a in arms:
            if a.startswith(mname + "x"):
                gs = [g for g in matched if g in arms[a][0] and g in car]
                res["paired"][f"{ck} {a} - {mname} pregame carried forward"] = pair(arms[a][0], car, gs)
    res["checkpoints"][ck]["_arms_full"] = None
    res["_arms_" + ck] = {a: (p, mu, sd, mt, st_) for a, (p, mu, sd, mt, st_) in arms.items()}
    res["_matched_" + ck] = matched
# ---------------- breakdowns for the primary live arm (M5xL2) vs baseline, and pregame M5 vs Kalshi
def terc(vals):
    q = np.quantile(list(vals.values()), [1 / 3, 2 / 3]); return lambda g: "slow (low)" if vals[g] <= q[0] else ("fast (high)" if vals[g] >= q[1] else "middle")
for ck in ("halftime", "media_2h"):
    arms, matched = res["_arms_" + ck], res["_matched_" + ck]
    exp_pts = {g: (rfrac(ck, state[(g, ck)]["clock_s"]) * 0 + (1 - rfrac(ck, state[(g, ck)]["clock_s"])) * PRE["M5"][g]["total"]["mean"]) if g in PRE["M5"] else None for g in matched}
    slow = {g: (state[(g, ck)]["home"] + state[(g, ck)]["away"]) - exp_pts[g] for g in matched if exp_pts[g] is not None}
    tc = terc(slow)
    def cats(g):
        s_ = state[(g, ck)]; gm = games[g]["game"]; hg = G[g]
        c = {"game_class": gm["game_class"], "conference_game": "conference" if hg["conf"] else "non-conference", "venue": "neutral" if gm["neutral"] else "home/away", "day": gm["date_et"],
             "mismatch |M5 pregame margin|": "<10" if abs(PRE["M5"][g]["margin"]["mean"]) < 10 else ("10-20" if abs(PRE["M5"][g]["margin"]["mean"]) < 20 else ">=20"),
             "scoring pace vs pregame expectation (tercile)": tc(g) if g in slow else "n/a", "margin_now": "close (<=5)" if abs(s_["home"] - s_["away"]) <= 5 else ("blowout (>=15)" if abs(s_["home"] - s_["away"]) >= 15 else "middle"),
             "bonus_state": "a team in bonus (>=7 fouls)" if max(s_["team_fouls"]) >= 7 else "no bonus", "input_flags": "availability unreported" if "AVAILABILITY_UNREPORTED" in json.dumps(LIVE[("M5xL2", ck)].get(g, {}).get("provenance", {}).get("flags", [])) else "other/none"}
        return c
    out = {}
    for dim in cats(matched[0]):
        d_ = {}
        for lab in sorted({cats(g)[dim] for g in matched}):
            gs = [g for g in matched if cats(g)[dim] == lab]
            a5, bb = arms["M5xL2"][0], arms["ELO-state baseline"][0]
            l5 = S.logloss_each([a5[g] for g in gs], [y[g] for g in gs]); lb = S.logloss_each([bb[g] for g in gs], [y[g] for g in gs])
            ctf = S.logloss_each([PRE["M5"][g]["p_home"] for g in gs], [y[g] for g in gs])
            d_[lab] = {"n": len(gs), "M5xL2_LL": float(l5.mean()), "baseline_LL": float(lb.mean()), "M5_pregame_carried_LL": float(ctf.mean()), "M5xL2_minus_baseline": float(np.mean(l5 - lb)), "M5xL2_minus_pregame": float(np.mean(l5 - ctf)),
                       "M5xL2_margin_MAE": float(np.mean(abs(np.array([am[g] - arms['M5xL2'][1][g] for g in gs]))))}
        out[dim] = d_
    res["breakdowns"][ck] = out
# ---------------- ablation on the same games (halftime matched)
ck = "halftime"; matched = res["_matched_" + ck]; arms = res["_arms_" + ck]
none5 = pickle.load(open(C.OUT / "preds.pkl", "rb"))[0]
steps = [("1 strength + pace: M5 pregame, availability off", {g: none5["M5:none"][g]["p"] for g in matched if g in none5["M5:none"]}),
         ("2 + roster/minutes proxy: M5 pregame, recency availability", {g: PRE["M5"][g]["p_home"] for g in matched if g in PRE["M5"]}),
         ("3 (closest) matchup features: M2 pregame", {g: PRE["M2"][g]["p_home"] for g in matched if g in PRE["M2"]}), ("3 (closest) matchup features: M3 pregame", {g: PRE["M3"][g]["p_home"] for g in matched if g in PRE["M3"]}),
         ("3 (closest) matchup features: M4 pregame", {g: PRE["M4"][g]["p_home"] for g in matched if g in PRE["M4"]}),
         ("4 + live pace/efficiency: M5xL3 at halftime", arms["M5xL3"][0]), ("4b M5xL2 at halftime", arms["M5xL2"][0]), ("4c M5xL7 at halftime", arms["M5xL7"][0]), ("4d M5xL8 at halftime", arms["M5xL8"][0])]
prev = None
for lab, p in steps:
    gs = [g for g in matched if g in p]; yy = np.array([y[g] for g in gs]); l = S.logloss_each([p[g] for g in gs], yy)
    row = {"n": len(gs), "log_loss": float(l.mean()), "brier": float(S.brier_each([p[g] for g in gs], yy).mean())}
    if lab.startswith("2"): row["vs_step1"] = S.paired_boot(l, S.logloss_each([steps[0][1][g] for g in gs], yy))
    if lab.startswith("4"): row["vs_step2 (pregame M5 carried)"] = S.paired_boot(l, S.logloss_each([steps[1][1][g] for g in gs], yy))
    res["ablation"][lab] = row
res["ablation"]["5 foul/FT and 6 endgame"] = "NOT RUN: L6 (lineup/foul-aware) is not in the exported batch and no endgame variant exists as a separate arm"
res["coverage"] = {"pregame_models": {m: len(d) for m, d in PRE.items()}, "kalshi_at_forecast": len(kal), "kalshi_closing": len(kclose), "kalshi_mapping": dict(Counter(games[g]["market"].get("mapping_confidence", games[g]["market"].get("mapping", "?")) if isinstance(games[g]["market"].get("mapping_confidence", None), str) else "?" for g in gids)),
                   "checkpoints_ok": {ck: sum(1 for g in gids if (g, ck) in state) for ck in ("halftime", "media_2h")}, "kalshi_age_min_at_forecast": {q: float(np.percentile([games[g]['market']['at_forecast']['age_min'] for g in kal], q)) for q in (50, 90, 100)},
                   "game_class": dict(Counter(games[g]["game"]["game_class"] for g in gids)), "ladder": "null in every game file (not wired into the replay); strike Brier/log loss NOT RUN"}
for k in [k for k in res if k.startswith(("_arms_", "_matched_"))]: del res[k]
res["checkpoints"] = {ck: {a: b for a, b in v.items() if a != "_arms_full"} for ck, v in res["checkpoints"].items()}
json.dump(res, open(VAL / "checkpoint_results.json", "w"), indent=1, default=float)
print("baseline sd", {k: {a: round(b, 2) for a, b in v.items()} for k, v in SD.items()})
print("pregame matched", res["pregame"]["matched_n"]); [print("  ", m, None if v is None else {a: round(b, 4) if isinstance(b, float) else b for a, b in v.items() if a in ("n", "log_loss", "brier", "margin_MAE", "total_MAE")}) for m, v in res["pregame"]["matched"].items()]
for ck, v in res["checkpoints"].items():
    print(ck, "matched", v["matched_n"]); [print("  ", a, None if b is None else {k: round(x, 3) if isinstance(x, float) else x for k, x in b.items() if k in ("n", "log_loss", "brier", "margin_MAE", "total_MAE", "margin_cov90", "total_cov90")}) for a, b in v["arms"].items()]
for k, v in res["paired"].items(): print(k, round(v["mean_diff"], 4), [round(x, 3) for x in v["ci95"]], v["n"])
for k, v in res["ablation"].items(): print(k, v if isinstance(v, str) else {a: (round(b, 4) if isinstance(b, float) else (b if not isinstance(b, dict) else [round(b['mean_diff'], 4), [round(x, 3) for x in b['ci95']]])) for a, b in v.items()})
