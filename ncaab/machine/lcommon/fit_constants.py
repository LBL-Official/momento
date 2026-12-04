"""Fit the league constants the live methods share from 2026-27 DEV games only (date_et <= DEV_LAST = 2026-11-17, the split the V1 model
work fixed before any evaluation result existed). The EVAL block (>= 2026-11-18) is never read here.

  ppp_mean, ppp_var      points per possession (PBP possession log, DEV games) and its per-possession variance
  sec_per_poss           regulation seconds per team possession (= 2400 / team possessions per regulation game)
  pace_per_40            team possessions per 40 minutes (box-based `poss` of the V1 prep table)
  tau_eff                sd of a team-game's efficiency deviation from the team's own PIT mean, net of possession sampling noise
  tau_pace               same for possession count (relative)
  mix                    share of points from two / three / free throws
  poss_check             PBP possession log vs the box `poss` of the prep table (mean ratio) -- a measurement, not a tuned value
    python -m lcommon.fit_constants [--db PATH] [--prep PATH] [--out PATH]
"""
from __future__ import annotations
import argparse, hashlib, json, pathlib, sys
import numpy as np

DEV_LAST = "2026-11-17"
ROOT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1"
OUT = pathlib.Path(__file__).with_name("constants_dev.json")


def fit(db: pathlib.Path, prep: pathlib.Path, mem="1GB") -> dict:
    import duckdb, pandas as pd
    from .events import Builder
    t = pd.read_parquet(prep / "team_game.parquet")
    t["date"] = t["date"].astype(str).str[:10]
    t = t[(t.date <= DEV_LAST) & (t.poss >= 45)]
    g = pd.read_parquet(prep / "games.parquet")
    g["date"] = g["date"].astype(str).str[:10]
    g = g[(g.date <= DEV_LAST) & g.game_id.isin(t.game_id)]
    pace40 = float(t.poss.sum() / len(t) * 2400.0 / (40 * 60) * 1.0)     # periods: regulation-equivalent below
    reg_poss = (t.poss * 2.0 / t.periods.clip(lower=2)).mean()            # a crude OT scale (periods = 2 + n_ot halves-equivalent)
    ppp_g = t.pts / t.poss
    # PIT team mean ppp deviation
    t = t.sort_values(["team", "date"])
    dev, dev_n, rel_poss = [], [], []
    for _, d in t.groupby("team"):
        pts, pos = d.pts.to_numpy(float), d.poss.to_numpy(float)
        for i in range(4, len(d)):
            m = pts[:i].sum() / pos[:i].sum()
            dev.append(pts[i] / pos[i] - m)
            dev_n.append(pos[i])
            rel_poss.append(pos[i] / pos[:i].mean() - 1.0)
    dev, dev_n = np.array(dev), np.array(dev_n)
    con = duckdb.connect(str(db), read_only=True)
    con.execute(f"PRAGMA memory_limit='{mem}'")
    ids = g.game_id.astype(str).tolist()
    pts_poss, ratios, mix, seqs, durs = [], [], np.zeros(3), [], []
    box = dict(zip(zip(t.game_id.astype(str), t.team.astype(str)), t.poss))
    for k in range(0, len(ids), 100):
        chunk = ids[k:k + 100]
        pl = con.execute("SELECT game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, "
                         "away_score, home_score, wallclock_ns FROM plays WHERE game_id IN (SELECT UNNEST(?::VARCHAR[])) ORDER BY game_id, seq", [chunk]).fetchdf()
        for gid, d in pl.groupby("game_id"):
            row = g[g.game_id.astype(str) == gid].iloc[0]
            b = Builder(gid, row.home, row.away)
            got = []
            b.on_close = lambda i, p, per, c, got=got: got.append((i, p, per, c))
            for e in d.to_dict("records"):
                b.feed(e)
                if e["scoring"] and e["team_id"] is not None:
                    if e["type_text"] == "MadeFreeThrow":
                        mix[2] += e["score_value"] or 0
                    elif (e["score_value"] or 0) == 3:
                        mix[1] += 3
                    else:
                        mix[0] += e["score_value"] or 0
            reg = [p for (i, p, per, c_) in got if per <= 2]
            if len(reg) >= 90:
                seqs.append([(i, p) for (i, p, per, c_) in got if per <= 2])
                for a_, b_ in zip(got, got[1:]):
                    if a_[2] == b_[2] <= 2 and 0.0 < a_[3] - b_[3] < 80.0:
                        durs.append(a_[3] - b_[3])
                pts_poss.extend(reg)
                bh = box.get((gid, str(row.home))); ba = box.get((gid, str(row.away)))
                if bh and ba and int(row.periods) == 2:
                    ratios.append(len(reg) / (bh + ba))
    pp = np.array(pts_poss, float)
    pts_dist = [float((pp == j).mean()) for j in range(4)] + [float((pp >= 4).mean())]
    dd = np.array(durs)
    ppp_mean, ppp_var = float(pp.mean()), float(pp.var())
    tau_eff2 = max(float(dev.var()) - ppp_var / float(dev_n.mean()) * 1.0, 1e-5)
    out = {"pts_dist": pts_dist, "dur_mean_s": float(dd.mean()), "dur_k": float(dd.mean() ** 2 / dd.var()), "schema": "ncaab-live-constants/1", "season": "2026-27", "fit_games_through": DEV_LAST, "n_games": int(len(g)), "n_possessions_pbp": int(len(pp)),
           "ppp_mean": ppp_mean, "ppp_var": ppp_var, "pace_per_40": float(t.poss.mean()), "reg_poss_per_team": float(reg_poss),
           "sec_per_poss": float(2400.0 / t.poss.mean()), "tau_eff": float(np.sqrt(tau_eff2) / ppp_mean), "tau_pace": float(np.std(rel_poss)),
           "mix": (mix / mix.sum()).tolist(), "mix_order": ["two", "three", "ft"],
           "poss_check": {"n_games": len(ratios), "mean_ratio_pbp_over_box": float(np.mean(ratios)), "sd": float(np.std(ratios))},
           "notes": "tau_eff = sd of (game ppp - team PIT mean ppp) net of possession noise, relative to ppp_mean; it includes the team-strength "
                    "uncertainty of a naive prior, so it overstates an M's residual: a PROVISIONAL upper bound; sd is reported alongside."}
    mg = (g.home_score - g.away_score).to_numpy(float)
    out["league_total_mean"], out["league_total_sd"] = float((g.home_score + g.away_score).mean()), float((g.home_score + g.away_score).std())
    out["league_margin_sd"], out["league_home_win"] = float(mg.std()), float((mg > 0).mean())
    out["tau_eff_raw_sd_ppp"] = float(dev.std())
    out["q_drift"], out["q_grid"] = fit_drift(seqs, ppp_mean, ppp_var, out["tau_eff"])
    return out


def fit_drift(seqs, ppp0, var, tau, grid=(0.0, 1e-5, 3e-5, 1e-4, 3e-4, 1e-3)):
    """Random-walk variance per possession (relative efficiency units) of the L3/L7 latent: maximise the one-step predictive log-likelihood
    of the next possession's points over DEV games with a scalar Kalman filter per team (prior N(0, tau^2), obs var = ppp_var/ppp0^2)."""
    r = var / ppp0 ** 2
    res = {}
    for q in grid:
        ll = 0.0
        for seq in seqs:
            m, P = [0.0, 0.0], [tau ** 2, tau ** 2]
            for i, p in seq:
                S = P[i] + r
                y = p / ppp0 - 1.0
                ll += -0.5 * (np.log(2 * np.pi * S) + (y - m[i]) ** 2 / S)
                K = P[i] / S
                m[i] += K * (y - m[i])
                P[i] = (1 - K) * P[i] + q
                P[1 - i] += q
        res[str(q)] = ll
    best = max(grid, key=lambda q: res[str(q)])
    return best, res


def load(path: pathlib.Path = OUT) -> dict:
    j = json.loads(pathlib.Path(path).read_text())
    side = pathlib.Path(str(path) + ".sha256")
    if side.exists() and side.read_text().split()[0] != hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest():
        raise RuntimeError("constants sha256 mismatch")
    if j["fit_games_through"] > DEV_LAST:
        raise RuntimeError("constants fit on EVAL data")
    j["constants_id"] = hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()[:16]
    return j


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "db/ncaab_stryke.duckdb"))
    ap.add_argument("--prep", default=str(ROOT / "prep"))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    o = fit(pathlib.Path(a.db), pathlib.Path(a.prep))
    p = pathlib.Path(a.out)
    p.write_text(json.dumps(o, indent=1, sort_keys=True))
    pathlib.Path(str(p) + ".sha256").write_text(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n")
    print(json.dumps({k: v for k, v in o.items() if k != "notes"}, indent=1))
