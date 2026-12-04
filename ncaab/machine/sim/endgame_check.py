"""Endgame dynamics check on REAL states (no contract, league-neutral teams): from the first segment of the 2H with <= T seconds left in every EVAL
game, simulate the rest and compare the simulated frequency that the TRAILING team wins / the margin change with what happened. This is the test of
the learned clock / intentional-foul / clock-holding behaviour (they are not coded; they live in the margin x time x bonus cells)."""
from __future__ import annotations
import json, os, sys, pathlib
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sim import api, kernel as K, fit as F  # noqa: E402
D = os.path.expanduser("~/MomentoArchive/ncaab/sim/")


def states(T: int, after: str):
    seg = pd.read_parquet(D + "segments.parquet")
    gm = pd.read_parquet(D + "games.parquet")
    gm["date_et"] = gm.date_et.astype(str)
    seg = seg.merge(gm[["game_id", "home_final", "away_final", "periods"]], on="game_id")
    s = seg[(seg.period == 2) & (seg.start_clock <= T) & (seg.date_et > after)]
    s = s.groupby("game_id").head(1)
    return s


def main(T=180, after=F.DEV_END, n=3000, out=None):
    model = api.load_model()
    s = states(T, after)
    rows = []
    for r in s.itertuples():
        m = int(r.margin_off if r.off_home else -r.margin_off)             # home margin at the segment start
        h0, a0 = 60 + max(m, 0), 60 + max(-m, 0)
        st = K.Start(period=2, clock=int(r.start_clock), home=h0, away=a0, possession=0 if r.off_home else 1, arrow=None,
                     team_fouls=(int(r.off_tf), int(r.def_tf)) if r.off_home else (int(r.def_tf), int(r.off_tf)), seg_kind=1)
        P = K.simulate(model, st, int(r.game_id) % 2 ** 31, n_total=n)
        mm = P.home_final - P.away_final - m
        real_m = (r.home_final - r.away_final) - m
        rows.append({"gid": r.game_id, "m0": m, "clock": int(r.start_clock), "p_home": float((P.home_final > P.away_final).mean()), "home_won": int(r.home_final > r.away_final),
                     "dm_mean": float(mm.mean()), "dm_sd": float(mm.std()), "dm_real": float(real_m), "pit": float((mm < real_m).mean() + 0.5 * (mm == real_m).mean()),
                     "fta_rem": float(P.fta.sum(1).mean())})
    df = pd.DataFrame(rows)
    df["lead"] = df.m0.abs()
    df["trail_win_p"] = np.where(df.m0 > 0, 1 - df.p_home, np.where(df.m0 < 0, df.p_home, np.nan))
    df["trail_won"] = np.where(df.m0 > 0, 1 - df.home_won, np.where(df.m0 < 0, df.home_won, np.nan))
    df["bin"] = pd.cut(df.lead, [-1, 0, 3, 6, 10, 15, 100], labels=["tied", "1-3", "4-6", "7-10", "11-15", "16+"])
    tab = df.groupby("bin", observed=True).agg(n=("gid", "size"), sim_trail_win=("trail_win_p", "mean"), real_trail_win=("trail_won", "mean"),
                                               sim_dm_sd=("dm_sd", "mean"), real_dm_sd=("dm_real", lambda x: float(np.std(x))), pit_mean=("pit", "mean")).round(3)
    print(f"states at first 2H segment with <= {T} s left, games after {after}:", len(df))
    print(tab.to_string())
    if out:
        json.dump({"T": T, "n": int(len(df)), "table": tab.reset_index().astype({"bin": str}).to_dict("records")}, open(out, "w"), indent=1)
    return df, tab


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 180, out=sys.argv[2] if len(sys.argv) > 2 else None)
