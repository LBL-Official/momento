"""momento-gap shared library: paths, point-in-time priors and the MACHINE-NCAAB halftime adapter.

Research only. Submits nothing. Reads the pace-gap notebook's frozen parquet files (read-only) and runs the
MACHINE-NCAAB v0 kernel (`ncaab/machine/backend/ncaab_machine`) from each archived halftime state.

DATA LAYERS (hard constraint, see README + AGENTS.md "Kalshi data permissions"):
  PUBLIC  fields come only from ESPN box scores, the NCAA rules engine and MACHINE-NCAAB (no market input anywhere).
  PRIVATE fields (ladder, market-implied total I, market gap, NO prices, spreads, fills, tickers) are market-derived.
`PUBLIC_GAME_COLS` is the single allow-list the public pack is built from; tests enforce it.
"""
from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
NB = REPO / "research/ncaab_1h_pace_gap_notebook"
ARCHIVE = Path.home() / "MomentoArchive/gap"          # runs + private pack live OUTSIDE the repo
sys.path[:0] = [str(REPO), str(REPO / "ncaab/machine/backend")]

# ESPN / box-score derived (no market input). `margin` = home - away at the half (ESPN), foul_* = team fouls committed.
PUBLIC_GAME_COLS = ["espn_id", "date", "split", "H1", "margin", "poss", "fga", "fta", "ftm", "tpa", "tpm", "foul_h", "foul_a",
                    "ppa", "xpa", "luck_pts", "final_total", "ot"]
# market-derived columns of games_1h.parquet / entries: NEVER in the public pack
MARKET_COLS = ["event", "src", "I", "I0", "pre_total", "exp_H1", "surprise", "spread_med", "n_strikes", "usual_rate", "vol_med",
               "mkt_sd", "gap", "implied_rate", "rem_implied", "miss", "under_I", "band"]

PROV = {"p2": 0.50, "p3": 0.345, "ftp": 0.71, "q3": 0.40, "tov": 0.16, "por": 0.28, "and1": 0.045, "p3shot": 0.03, "pcf": 0.10,
        "poss": 68.0}
MIN_PRIOR_GAMES = 30


def load_games() -> pd.DataFrame:
    G = pd.read_parquet(NB / "data/games_1h.parquet").sort_values(["date", "espn_id"]).reset_index(drop=True)
    return G


def seed_of(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "little") % (2**63)


def _shrunk(x, n, prior, K):
    """Empirical-Bayes style shrink of an observed rate x over n attempts toward `prior` with K pseudo-attempts (K=inf -> prior)."""
    if not np.isfinite(K):
        return float(prior)
    return float((x * n + prior * K) / (n + K)) if (n + K) > 0 else float(prior)


def league_prior(G: pd.DataFrame, date: str) -> dict:
    """League priors from games with ET date STRICTLY before `date` (point-in-time). Fewer than MIN_PRIOR_GAMES games ->
    the PROVISIONAL placeholders, flagged."""
    P = G[(G.date < date) & G.poss.notna() & (G.fga > 0)]
    if len(P) < MIN_PRIOR_GAMES:
        return {**PROV, "source": "PROVISIONAL", "n_prior": int(len(P))}
    fga2 = P.fga - P.tpa
    m2 = (P.H1 - 3 * P.tpm - P.ftm) / 2
    return {"p2": float(m2.sum() / fga2.sum()), "p3": float(P.tpm.sum() / P.tpa.sum()), "ftp": float(P.ftm.sum() / P.fta.sum()),
            "q3": float(P.tpa.sum() / P.fga.sum()), "tov": PROV["tov"], "por": PROV["por"], "and1": PROV["and1"],
            "p3shot": PROV["p3shot"], "pcf": PROV["pcf"], "poss": float(P.poss.mean()), "ft_share": float((0.44 * P.fta / P.poss).mean()),
            "source": "prior-date games (ESPN box)", "n_prior": int(len(P))}


def game_inputs(r, prior: dict, K_shoot: float, K_mix: float = 100.0) -> dict:
    """Team-agnostic (combined, both offences identical) halftime parameters from the OBSERVED first half, shrunk toward the prior."""
    fga2 = r.fga - r.tpa
    m2 = (r.H1 - 3 * r.tpm - r.ftm) / 2
    p2 = _shrunk(m2 / fga2, fga2, prior["p2"], K_shoot)
    p3 = _shrunk(r.tpm / r.tpa, r.tpa, prior["p3"], K_shoot)
    ftp = _shrunk(r.ftm / max(r.fta, 1), r.fta, prior["ftp"], K_shoot)
    q3 = _shrunk(r.tpa / r.fga, r.fga, prior["q3"], K_mix)
    fts_prior = prior.get("ft_share", 0.44 * 17.0 / 68.0)
    ft_share = _shrunk(0.44 * r.fta / r.poss, r.poss, fts_prior, K_mix)
    return {"p2": p2, "p3": p3, "ftp": ftp, "q3": q3, "ft_share": ft_share, "tov": prior["tov"], "por": prior["por"],
            "and1": prior["and1"], "p3shot": prior["p3shot"], "pcf": prior["pcf"]}


def pace_target(r, prior: dict, w: float, ratio: float) -> float:
    """Expected 2H possessions (both teams) = ratio * (w * observed 1H possessions + (1 - w) * prior-date league 1H possessions)."""
    return float(ratio * (w * r.poss + (1 - w) * prior["poss"]))


# --------------------------------------------------------------------------------------------- MACHINE adapter
_M = {}


def machine():
    """Lazy import of MACHINE-NCAAB + the canonical rules adapter. Returns a namespace dict."""
    if not _M:
        from ncaab_machine import model as MD, engine as EN, summary as SM, pace as PC
        from ncaab_machine.rules import active_rules
        _M.update(MD=MD, EN=EN, SM=SM, PC=PC, rules=active_rules("2026-27"))
    return _M


def table_from(inp: dict, max_poss_s: float):
    M = machine()
    MD = M["MD"]
    t = np.array([[max(1 - inp["ft_share"] - inp["tov"], 0.05), inp["ft_share"], inp["tov"]]])
    side = MD.TeamSideParams(t=t, q3=np.array([inp["q3"]]), pm=np.array([[inp["p2"], inp["p3"]]]), por=inp["por"], ftp=inp["ftp"],
                             and1=inp["and1"], p_three_shot=inp["p3shot"], p_common_foul=inp["pcf"])
    return MD.ParamTable([side, side], MD.PROVISIONAL_LEAGUE["duration_q"], max_poss_s,
                         {"source": "halftime-state params: observed 1H (ESPN box) shrunk toward prior-date league; turnover, oreb, and-one, "
                                    "foul and clock shapes PROVISIONAL", "status": "PROVISIONAL"})


def calibrate_half(table, rules, start, target_poss: float, gid: str, n_pilot=400, block=200, rounds=4, tol=0.35) -> float:
    """Duration scale so the simulated 2H regulation possessions (both teams) match `target_poss` (pilot seed keyed on game)."""
    M = machine()
    EN, PC = M["EN"], M["PC"]
    seed = PC.pilot_seed(gid, "halftime-pilot")
    s = 1.0
    for _ in range(rounds):
        r = EN.simulate(table, rules, start, seed, list(range(n_pilot // block)), n_pilot, block, dur_scale=s)
        reg = r.n_ot == 0
        got = float(r.n_poss[reg].mean()) if reg.any() else float(r.n_poss.mean())
        if abs(got - target_poss) <= tol:
            break
        s *= got / target_poss
    return float(s)


def run_halftime(r, prior, cfg: dict, n_sims: int, with_grid=False, gid=None):
    """MACHINE-NCAAB from the archived halftime state of one game (period 2, 20:00, observed score, team fouls reset by the rules)."""
    M = machine()
    EN, rules = M["EN"], M["rules"]
    gid = gid or r.espn_id
    inp = game_inputs(r, prior, cfg["K"])
    tab = table_from(inp, rules.max_possession_s())
    H1 = int(round(r.H1))
    mg = int(round(r.margin)) if pd.notna(r.margin) else 0
    if (H1 + mg) % 2:
        mg += 1 if mg < H1 else -1
    h, a = (H1 + mg) // 2, (H1 - mg) // 2
    start = EN.StartState(period=2, clock=1200.0, home_score=h, away_score=a, team_fouls={"home": 0, "away": 0},
                          period_scores={"home": [h], "away": [a]})
    target = pace_target(r, prior, cfg["w"], cfg["ratio"])
    dsc = calibrate_half(tab, rules, start, target, gid)
    block = 250
    nb = (n_sims + block - 1) // block
    res = EN.simulate(tab, rules, start, seed_of("run|" + gid), list(range(nb)), nb * block, block, dur_scale=dsc, pace_sigma=float(cfg.get("sigma", 0.0)))
    return res, inp, target, dsc, (h, a)


def pmf_2h(res, h, a, lo: int, hi: int):
    pts = (res.home_final + res.away_final - h - a).astype(int)
    c = np.bincount(np.clip(pts, lo, hi) - lo, minlength=hi - lo + 1).astype(float)
    return c / c.sum()
