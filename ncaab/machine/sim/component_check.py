"""League-level component check: neutral-tilt simulation from the tip vs the real EVAL games (>= 2026-11-18, tables fitted on DEV only)."""
from __future__ import annotations
import json, os, sys, pathlib
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sim import api, kernel as K, fit as F  # noqa: E402
D = os.path.expanduser("~/MomentoArchive/ncaab/sim/")


def real(after):
    seg = pd.read_parquet(D + "segments.parquet"); gm = pd.read_parquet(D + "games.parquet"); gm["date_et"] = gm.date_et.astype(str)
    s = seg.merge(gm[["game_id", "periods"]], on="game_id"); s = s[s.date_et > after]
    s = s[s.cens == 0]; n = s.game_id.nunique()
    fga = s.outcome.isin(["m2", "m3", "x2", "x3"]); h1 = s.period == 1
    pb = lambda x: (x.outcome.isin(["m2", "m3", "x2", "x3"]).sum() - (x.oreb + x.ft_oreb).sum() + (x.outcome == "tov").sum() + 0.44 * x.nft.sum())
    g2 = gm[gm.date_et > after]
    return {"games": n, "box_poss_per_team": pb(s) / n / 2, "fga": fga.sum() / n, "three_share_of_fga": s.outcome.isin(["m3", "x3"]).sum() / fga.sum(), "tov": (s.outcome == "tov").sum() / n,
            "fta": s.nft.sum() / n, "ft_pts": s.ftm.sum() / n, "oreb_fg": s.oreb.sum() / n, "oreb_ft": s.ft_oreb.sum() / n, "pts_total_games_table": float((g2.home_final + g2.away_final).mean()),
            "poss_h1_share": pb(s[h1]) / pb(s), "fta_h2_share": s[~h1].nft.sum() / s.nft.sum(), "pts_h2_share": s[~h1].pts.sum() / s.pts.sum(), "p_ot": float((g2.periods > 2).mean()),
            "margin_sd": float((g2.home_final - g2.away_final).std()), "total_sd": float((g2.home_final + g2.away_final).std())}


def sim(n=20000):
    m = api.load_model()
    P = K.simulate(m, K.Start(), 123, n_total=n)
    pb = api.poss_box(P)
    tot = P.home_final + P.away_final
    return {"box_poss_per_team": float(pb.mean()), "fga": float(P.fga.sum(1).mean()), "tov": float(P.tov.sum(1).mean()), "fta": float(P.fta.sum(1).mean()), "ft_pts": float(P.ft_pts.sum(1).mean()),
            "oreb_fg_plus_ft": float(P.oreb.sum(1).mean()), "pts_total": float(tot.mean()), "p_ot": float((P.n_ot > 0).mean()), "margin_sd": float((P.home_final - P.away_final).std()), "total_sd": float(tot.std())}


if __name__ == "__main__":
    r, s = real(F.DEV_END), sim()
    print(json.dumps({"real_eval": r, "sim_neutral": s}, indent=1, default=float))
    if len(sys.argv) > 1:
        json.dump({"real_eval": r, "sim_neutral": s}, open(sys.argv[1], "w"), indent=1, default=float)
