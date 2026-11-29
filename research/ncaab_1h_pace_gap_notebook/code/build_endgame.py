"""Play-by-play state as of each late-game mark (receipt time: plays count only if first_seen_ns <= the mark's scoreboard receipt; no look-ahead).
READ-ONLY on ~/MomentoArchive/ncaab/h2pace. Output data/endgame_feats.parquet: one row per game x mark (10/5/3 min left)."""
import glob, sys
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq
ARCH = Path.home() / "MomentoArchive/ncaab/h2pace"; NB = Path(__file__).resolve().parents[1]

def classify(pl):
    t = pl["text"].fillna("").str.lower(); ty = pl["type_text"].fillna("").str.lower(); ft = t.str.contains("free throw"); sh = pl["shooting_play"].fillna(False); sc = pl["scoring_play"].fillna(False)
    return pl.assign(is_ft=ft, ftm=ft & sc, is_fga=sh & ~ft, is_3pa=sh & ~ft & t.str.contains("three point"), is_3pm=sh & ~ft & t.str.contains("three point") & sc,
                     is_oreb=ty.str.contains("offensive rebound"), is_to=ty.str.contains("turnover") & ~ty.str.contains("no turnover"), is_foul=ty.str.contains("foul") & ~ty.str.contains("turnover"))
def home_team_id(pl):
    s = pl[pl["scoring_play"].fillna(False) & pl["team_id"].notna()].sort_values(["period", "clock_ms", "sequence"], ascending=[True, False, True]); votes = {}; ph = pa = 0
    for _, r in s.iterrows():
        dh, da = (r.score_home or 0) - ph, (r.score_away or 0) - pa; ph, pa = r.score_home or ph, r.score_away or pa
        if dh > 0 and da == 0: votes[r.team_id] = votes.get(r.team_id, 0) + 1
        elif da > 0 and dh == 0: votes[r.team_id] = votes.get(r.team_id, 0) - 1
    return max(votes, key=votes.get) if votes else None
def side_feats(q, per):
    fga, oreb, to, fta = q.is_fga.sum(), q.is_oreb.sum(), q.is_to.sum(), q.is_ft.sum(); q2 = q[q.period == 2]; q1 = q[q.period == 1]
    return dict(fga=fga, tpa=q.is_3pa.sum(), tpm=q.is_3pm.sum(), fta=fta, ftm=q.ftm.sum(), oreb=oreb, to=to, poss=fga - oreb + to + 0.44 * fta,
                poss2=q2.is_fga.sum() - q2.is_oreb.sum() + q2.is_to.sum() + 0.44 * q2.is_ft.sum(), poss1=q1.is_fga.sum() - q1.is_oreb.sum() + q1.is_to.sum() + 0.44 * q1.is_ft.sum(),
                fouls2=int(q2.is_foul.sum()), fouls1=int(q1.is_foul.sum()), fta2=int(q2.is_ft.sum()), ftm2=int(q2.ftm.sum()), tpa2=int(q2.is_3pa.sum()), tpm2=int(q2.is_3pm.sum()))

def run(d, late):
    L = late[late.date == d].drop_duplicates(["espn_id", "mark"])[["espn_id", "mark", "t0", "S0", "left"]]; ids = set(L.espn_id.astype(str)); nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); parts = []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(ARCH / f"norm/espn_plays/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["espn_game_id", "play_id", "sequence", "first_seen_ns", "period", "clock_ms", "type_text", "text", "score_home", "score_away", "scoring_play", "team_id", "shooting_play"]).to_pandas()
            t = t[t.espn_game_id.isin(ids)]
            if len(t): parts.append(t)
    pl = pd.concat(parts, ignore_index=True).sort_values(["espn_game_id", "play_id", "first_seen_ns"]); pl = pl.groupby(["espn_game_id", "play_id"], as_index=False).first()      # first received version of each play
    pl = classify(pl); out = []
    for gid, p in pl.groupby("espn_game_id"):
        home = home_team_id(p)
        for r in L[L.espn_id == gid].itertuples():
            q = p[p.first_seen_ns <= r.t0 * 1e9]
            if home is None or not len(q): continue
            h = side_feats(q[q.team_id == home], 2); a = side_feats(q[(q.team_id != home) & q.team_id.notna()], 2)
            tot = (q.score_home.fillna(0) + q.score_away.fillna(0)); j = tot.idxmax()
            out.append(dict(espn_id=gid, date=d, mark=r.mark, t0=r.t0, plays_n=len(q), hs=float(q.at[j, 'score_home']), as_=float(q.at[j, 'score_away']), **{f"h_{k}": v for k, v in h.items()}, **{f"a_{k}": v for k, v in a.items()}))
    return pd.DataFrame(out)
if __name__ == "__main__":
    late = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(str(NB / "data/late_entries/*.parquet")))]); res = []
    for d in sorted(late.date.unique()):
        x = run(d, late); res.append(x); print(d, len(x), flush=True)
    pd.concat(res, ignore_index=True).to_parquet(NB / "data/endgame_feats.parquet")
