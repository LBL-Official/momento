"""Checkpoint dataset: one row per (game, checkpoint) from the ESPN PBP prefix state (receipt-time PIT) with the live features, a point-in-time TEAM-FORM prior
(opponent-adjusted baseline: shrunk prior game totals and point differentials of both teams; no market, no model) and the regulation / overtime targets.

Checkpoints = every decision trigger after the tip: official TV timeouts and halftime. Targets (after the snapshot): home_rem, away_rem = points in regulation;
ot_home, ot_away = points in overtime (0 when the game did not go to OT); reg_tied = tied after regulation.
"""
from __future__ import annotations
import pathlib
import numpy as np
import pandas as pd
from lcommon.events import triggers
from lcommon.fit_constants import ROOT

COLS = "game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, away_score, home_score, wallclock_ns"
K = 8.0


def form_table(prep=ROOT / "prep"):
    """Per (team, date): prior games n, mean total, mean point differential, mean possessions -- from games strictly before the date."""
    t = pd.read_parquet(prep / "team_game.parquet")
    g = pd.read_parquet(prep / "games.parquet")[["game_id", "home_score", "away_score"]]
    t = t.merge(g, on="game_id")
    t["date"] = t["date"].astype(str).str[:10]
    t["tot"] = t.home_score + t.away_score
    t["diff"] = t.pts - (t.tot - t.pts)
    t = t.sort_values(["team", "date"])
    out = {}
    for team, d in t.groupby("team"):
        d = d.reset_index(drop=True)
        cs = d[["tot", "diff", "poss"]].cumsum()
        for i, dt in enumerate(d.date):
            if i == 0 or (i < len(d) and d.date.iloc[i - 1] == dt):
                pass
        dates = d.date.tolist()
        out[str(team)] = (dates, np.arange(len(d)), cs.to_numpy())
    return out


def prior_at(form, team, date, L_tot, L_poss):
    dates, _, cs = form.get(str(team), ([], None, None))
    if not dates:
        return 0, 0.0, 0.0, L_poss
    n = int(np.searchsorted(np.array(dates), date, side="left"))      # games strictly before the date
    if n == 0:
        return 0, 0.0, 0.0, L_poss
    tot, diff, poss = cs[n - 1] / n
    w = n / (n + K)
    return n, (tot - L_tot) * w, diff * w, (poss - L_poss) * w + L_poss


def build(db, games: list[dict], form, consts) -> pd.DataFrame:
    import duckdb
    con = duckdb.connect(str(db), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    L_tot, L_poss = consts["league_total_mean"], consts["pace_per_40"]
    rows = []
    for g in games:
        gid, home, away, date = str(g["game_id"]), str(g["home"]), str(g["away"]), str(g["date"])[:10]
        pl = con.execute(f"SELECT {COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        reg_end = [e for e in pl if e["period"] == 2]
        if not reg_end:
            continue
        rh, ra = int(reg_end[-1]["home_score"]), int(reg_end[-1]["away_score"])
        fh, fa = int(pl[-1]["home_score"]), int(pl[-1]["away_score"])
        n_h, dev_h, d_h, p_h = prior_at(form, home, date, L_tot, L_poss)
        n_a, dev_a, d_a, p_a = prior_at(form, away, date, L_tot, L_poss)
        prior_total, prior_margin, prior_pace = L_tot + dev_h + dev_a, d_h - d_a, p_h + p_a - L_poss
        for t in triggers(pl, gid, home, away):
            if t["kind"] == "TIP":
                continue
            st = t["state"]
            if st.period > 2 or st.rem_reg_s <= 0:
                continue
            tf = st.team_fouls
            rows.append({"game_id": gid, "date": date, "kind": t["kind"], "seq": t["seq"], "receipt_ns": t["receipt_ns"], "elapsed_s": st.elapsed_s, "rem_s": st.rem_reg_s,
                         "home": st.home, "away": st.away, "margin": st.margin, "total": st.home + st.away, "poss_h": st.poss_n[0], "poss_a": st.poss_n[1],
                         "pts_h_poss": st.poss_pts[0], "pts_a_poss": st.poss_pts[1], "tf_h": tf[0], "tf_a": tf[1], "media_timeouts": st.media_timeouts,
                         "prior_total": prior_total, "prior_margin": prior_margin, "prior_pace": prior_pace, "n_prior_h": n_h, "n_prior_a": n_a,
                         "home_rem": rh - st.home, "away_rem": ra - st.away, "ot_home": fh - rh, "ot_away": fa - ra, "reg_tied": rh == ra,
                         "home_id": home, "away_id": away, "final_margin": fh - fa})
    return pd.DataFrame(rows)
