"""Honest measurement of NCAAB availability information: what exists, what p_plays (participation-history) predicts on EVAL, and how often a regular is flagged."""
import json, sys
import numpy as np
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S
import duckdb
h, layer, store, dev, ev = C.setup()
con = duckdb.connect(str(C.hist.db_path()), read_only=True)
q = lambda s: con.execute(s).fetchall()
out = {"db": str(C.hist.db_path())}
out["availability_signals"] = [dict(zip(("season", "source", "status", "n"), r)) for r in q("select season,source,status,count(*) from availability_signals group by all order by 1")]
out["dnp_rows_2026_27"] = q("select count(*), count(dnp_reason), count(distinct game_id) from player_game where season='2026-27' and did_not_play")[0]
out["player_game_2026_27"] = q("select count(*), sum(did_not_play::int), sum((minutes is null)::int) from player_game where season='2026-27'")[0]
out["injury_listing_signals_all_seasons"] = q("select count(*) from availability_signals where source='espn_injuries'")[0][0]
# p_plays on EVAL: daily refit (< date), M1 logistic vs constant base rate vs M0 table
pp = C.avail.pplays(); recs = layer.recs
ll = {"M1": [], "M0": [], "base": []}; yv = []; reg = []
for d in ev:
    tr = [r for r in recs if r["date"] < d]; te = [r for r in recs if r["date"] == d]
    if not te: continue
    with np.errstate(over="ignore"):
        m1 = pp.M1().fit(tr)
    m0 = pp.M0().fit(tr); base = np.mean([r["played"] for r in tr])
    y = np.array([r["played"] for r in te]); yv.extend(y); reg.extend([r["reg_flag"] for r in te])
    ll["M1"].extend(S.logloss_each(m1.predict(te), y)); ll["M0"].extend(S.logloss_each(m0.predict(te), y)); ll["base"].extend(S.logloss_each(np.full(len(te), base), y))
yv = np.array(yv); reg = np.array(reg)
out["pplays_eval"] = {"n": int(len(yv)), "play_rate": float(yv.mean()), "regular_play_rate": float(yv[reg == 1].mean()), "n_regular": int((reg == 1).sum()),
                      "logloss": {k: float(np.mean(v)) for k, v in ll.items()},
                      "M1_vs_base": S.paired_boot(np.array(ll["M1"]), np.array(ll["base"])), "M1_vs_M0": S.paired_boot(np.array(ll["M1"]), np.array(ll["M0"]))}
# how often does the layer flag a regular (avg min >= 15) with p_play < 0.5 / not-played regulars: EVAL identity games
ids = [g for g in C.identity_gids() if g in h.by_gid]
fl = []; missing_regs = 0; reg_total = 0
for g in ids:
    f = layer.game_features(h.by_gid[g])
    fl.append(f["home"]["n_reg_low_p"] + f["away"]["n_reg_low_p"])
out["eval_games_flagged"] = {"n_games": len(ids), "games_with_a_regular_p_lt_0.5": int(sum(1 for x in fl if x > 0)), "share": float(np.mean([x > 0 for x in fl]))}
# realised: regulars (l10>=15) who did not play
miss = [r for r in recs if r["date"] >= S.SPLIT["eval_first"] and r["reg_flag"] == 1]
out["eval_regular_absences"] = {"regular_candidate_rows": len(miss), "did_not_play": int(sum(1 for r in miss if r["played"] == 0)), "share": float(np.mean([r["played"] == 0 for r in miss]))}
json.dump(out, open(C.OUT / "availability_measure.json", "w"), indent=1, default=float)
print(json.dumps(out, indent=1, default=float))
