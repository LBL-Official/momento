"""momento-gap shared library: paths, point-in-time priors and the MACHINE halftime adapter, for NCAAB and NBA.

Research only. Submits nothing. The kernel is the MACHINE-NCAAB v0 scaffold (`ncaab/machine/backend/ncaab_machine`); it takes every game mechanic
from a rules interface, so the NBA run uses a provisional NBA ConfigRules (4 x 12 min, 24 s clock, penalty from the 5th team foul per quarter).

DATA LAYERS (hard constraint, see README + AGENTS.md "Kalshi data permissions"):
  PUBLIC  fields come only from ESPN / NBA box + play-by-play, the rules and MACHINE (no market input anywhere).
  PRIVATE fields (ladder, implied totals, market gap, NO prices, spreads, fills, tickers) are market-derived.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
NB = REPO / "research/ncaab_1h_pace_gap_notebook"
ARCHIVE = Path.home() / "MomentoArchive/gap"          # runs + private packs live OUTSIDE the repo
sys.path[:0] = [str(REPO), str(REPO / "ncaab/machine/backend")]

LEAGUES = {
    "ncaab": dict(label="NCAA men's basketball", half_min=20, total_min=40, start_period=2, marks=[15, 10, 5, 2], pmf_lo=20, pmf_hi=200, big_gap=0.5,
                  rules_text=dict(name="ncaab/rules 2026-27 (canonical)", reset="reset to 0 / 0 (two halves)", bonus="1-and-1 at 7, double bonus at 10 (per half)",
                                  note="The 1H foul count does not carry into the 2H bonus; it enters through the free-throw trip rate."),
                  machine="MACHINE-NCAAB v0 (ncaab/machine kernel, canonical ncaab/rules adapter)", market="KXNCAAMBTOTAL"),
    "nba": dict(label="NBA", half_min=24, total_min=48, start_period=3, marks=[18, 12, 6, 2], pmf_lo=40, pmf_hi=260, big_gap=0.10,
                rules_text=dict(name="NBA rules, provisional config (team level)", reset="reset to 0 / 0 (new quarter)", bonus="penalty (2 FT) from the 5th team foul in a quarter",
                                note="NBA team fouls reset every quarter, so 1H fouls do not carry into the 3rd quarter; they enter through the free-throw trip rate. The last-two-minutes penalty rule and overtime foul carry are NOT modelled."),
                machine="MACHINE kernel v0 (the MACHINE-NCAAB scaffold run with NBA rules; not the STRYKE-driven NBA MACHINE)", market="KXNBATOTAL"),
}
PROV_LEAGUE = {
    "ncaab": {"p2": 0.50, "p3": 0.345, "ftp": 0.71, "q3": 0.40, "tov": 0.16, "por": 0.28, "and1": 0.045, "p3shot": 0.03, "pcf": 0.10, "poss": 68.0, "ft_share": 0.11},
    "nba": {"p2": 0.56, "p3": 0.365, "ftp": 0.78, "q3": 0.42, "tov": 0.14, "por": 0.27, "and1": 0.045, "p3shot": 0.03, "pcf": 0.10, "poss": 97.0, "ft_share": 0.10},
}
# ESPN / box-score derived (no market input). `margin` = home - away at the half.
PUBLIC_GAME_COLS = ["espn_id", "date", "split", "H1", "margin", "poss", "fga", "fta", "ftm", "tpa", "tpm", "foul_h", "foul_a", "ppa", "xpa", "luck_pts", "final_total", "ot"]
MARKET_COLS = ["event", "src", "I", "I0", "pre_total", "exp_H1", "surprise", "spread_med", "n_strikes", "usual_rate", "vol_med", "mkt_sd", "gap", "implied_rate", "rem_implied", "miss", "under_I", "band"]
MIN_PRIOR_GAMES = 30


def load_games(league: str = "ncaab") -> pd.DataFrame:
    if league == "ncaab":
        return pd.read_parquet(NB / "data/games_1h.parquet").sort_values(["date", "espn_id"]).reset_index(drop=True)
    D = pd.read_parquet(ARCHIVE / "nba_states.parquet").rename(columns={"id": "espn_id"})
    D["split"] = np.where(D.season == "2025-26", "DEV", "EVAL")
    D = D.sort_values(["date", "espn_id"]).reset_index(drop=True)
    D["margin"] = D.margin.astype(float)
    D["att"] = D.fga + 0.44 * D.fta
    D["ppa"] = D.H1 / D.att
    D["foul_h"] = D.foul_h.astype(float); D["foul_a"] = D.foul_a.astype(float)
    xpa, luck = [], []
    for r in D.itertuples():                     # xPA from league 2P/3P/FT rates of STRICTLY EARLIER dates (point in time)
        pr = league_prior(D, r.date, "nba", _quick=True)
        fga2 = r.fga - r.tpa
        x = (fga2 * pr["p2"] * 2 + r.tpa * pr["p3"] * 3 + r.fta * pr["ftp"]) / r.att
        xpa.append(x); luck.append((r.ppa - x) * r.att)
    D["xpa"], D["luck_pts"] = xpa, luck
    return D


def seed_of(key: str) -> int:
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "little") % (2**63)


def _shrunk(x, n, prior, K):
    """Shrink an observed rate x over n attempts toward `prior` with K pseudo-attempts (K=inf -> prior)."""
    if not np.isfinite(K):
        return float(prior)
    return float((x * n + prior * K) / (n + K)) if (n + K) > 0 else float(prior)


_PRI = {}


def league_prior(G: pd.DataFrame, date: str, league: str = "ncaab", _quick: bool = False) -> dict:
    """League priors from games dated STRICTLY before `date` (point in time); fewer than MIN_PRIOR_GAMES -> PROVISIONAL placeholders, flagged."""
    P = G[(G.date < date) & G.poss.notna() & (G.fga > 0)]
    base = PROV_LEAGUE[league]
    if len(P) < MIN_PRIOR_GAMES:
        return {**base, "source": "PROVISIONAL", "n_prior": int(len(P))}
    fga2 = P.fga - P.tpa
    m2 = (P.H1 - 3 * P.tpm - P.ftm) / 2
    out = {"p2": float(m2.sum() / fga2.sum()), "p3": float(P.tpm.sum() / P.tpa.sum()), "ftp": float(P.ftm.sum() / P.fta.sum()), "q3": float(P.tpa.sum() / P.fga.sum()),
           "tov": base["tov"], "por": base["por"], "and1": base["and1"], "p3shot": base["p3shot"], "pcf": base["pcf"], "poss": float(P.poss.mean()),
           "ft_share": float((0.44 * P.fta / P.poss).mean()), "source": "prior-date games (box score)", "n_prior": int(len(P))}
    if "tov" in P.columns and P.tov.notna().all() and "oreb" in P.columns:       # NBA: turnovers and offensive rebounds are observed
        made = m2 + P.tpm
        out["tov"] = float((P.tov / P.poss).mean()); out["por"] = float((P.oreb / (P.fga - made).clip(lower=1)).mean())
    return out


def game_inputs(r, prior: dict, K_shoot: float, K_mix: float = 100.0) -> dict:
    """Team-agnostic (both offences identical) halftime parameters from the OBSERVED first half, shrunk toward the prior."""
    fga2 = r.fga - r.tpa
    m2 = (r.H1 - 3 * r.tpm - r.ftm) / 2
    p2 = _shrunk(m2 / fga2, fga2, prior["p2"], K_shoot)
    p3 = _shrunk(r.tpm / r.tpa, r.tpa, prior["p3"], K_shoot)
    ftp = _shrunk(r.ftm / max(r.fta, 1), r.fta, prior["ftp"], K_shoot)
    q3 = _shrunk(r.tpa / r.fga, r.fga, prior["q3"], K_mix)
    ft_share = _shrunk(0.44 * r.fta / r.poss, r.poss, prior.get("ft_share", 0.11), K_mix)
    tov, por = prior["tov"], prior["por"]
    if hasattr(r, "tov") and pd.notna(getattr(r, "tov", np.nan)):
        tov = _shrunk(r.tov / r.poss, r.poss, prior["tov"], K_mix)
        miss = max(r.fga - m2 - r.tpm, 1.0)
        por = _shrunk(r.oreb / miss, miss, prior["por"], K_mix)
    return {"p2": p2, "p3": p3, "ftp": ftp, "q3": q3, "ft_share": ft_share, "tov": tov, "por": por, "and1": prior["and1"], "p3shot": prior["p3shot"], "pcf": prior["pcf"]}


def pace_target(r, prior: dict, w: float, ratio: float) -> float:
    """Expected 2H possessions (both teams) = ratio * (w * observed 1H possessions + (1 - w) * prior-date league 1H possessions)."""
    return float(ratio * (w * r.poss + (1 - w) * prior["poss"]))


# --------------------------------------------------------------------------------------------- MACHINE adapter
_M = {}


def nba_rules():
    from ncaab_machine.rules import ConfigRules
    return ConfigRules(league="nba", season="2026-27", rules_version="nba-provisional/2026-27", n_regulation_periods=4, regulation_period_s=720.0, ot_period_s=300.0,
                       shot_clock_s=24.0, shot_clock_oreb_reset_s=14.0, bonus_one_and_one_from=999, bonus_two_from=5, one_and_one_exists=False,
                       fouls_reset_each_regulation_period=True, fouls_carry_into_ot=False, ot_opens_with="jump", regulation_periods_open_with="arrow", foul_out=6,
                       sources=("NBA official rules: 12 min quarters, 24 s shot clock, team penalty from the 5th team foul in a quarter, 6 personal fouls (PROVISIONAL config, not a canonical rules engine)",))


def machine(league: str = "ncaab"):
    if not _M:
        from ncaab_machine import model as MD, engine as EN, summary as SM, pace as PC
        from ncaab_machine.rules import active_rules
        _M.update(MD=MD, EN=EN, SM=SM, PC=PC, rules={"ncaab": active_rules("2026-27"), "nba": nba_rules()})
    return {**_M, "rules": _M["rules"][league]}


def table_from(inp: dict, max_poss_s: float):
    MD = machine()["MD"]
    t = np.array([[max(1 - inp["ft_share"] - inp["tov"], 0.05), inp["ft_share"], inp["tov"]]])
    side = MD.TeamSideParams(t=t, q3=np.array([inp["q3"]]), pm=np.array([[inp["p2"], inp["p3"]]]), por=inp["por"], ftp=inp["ftp"],
                             and1=inp["and1"], p_three_shot=inp["p3shot"], p_common_foul=inp["pcf"])
    return MD.ParamTable([side, side], MD.PROVISIONAL_LEAGUE["duration_q"], max_poss_s,
                         {"source": "halftime-state params: observed 1H box shrunk toward prior-date league; foul and clock shapes PROVISIONAL", "status": "PROVISIONAL"})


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


def start_state(r, league: str):
    """Halftime StartState from the observed score (NCAAB: period 2; NBA: period 3). Team fouls reset to 0 by the rules at the half."""
    EN = machine()["EN"]
    H1 = int(round(r.H1))
    if league == "nba":
        h, a = int(r.h1_home), int(r.h1_away)
        ps = {"home": [int(r.q1h), int(r.q2h)], "away": [int(r.q1a), int(r.q2a)]}
        return EN.StartState(period=3, clock=720.0, home_score=h, away_score=a, team_fouls={"home": 0, "away": 0}, period_scores=ps), (h, a)
    mg = int(round(r.margin)) if pd.notna(r.margin) else 0
    if (H1 + mg) % 2:
        mg += 1 if mg < H1 else -1
    h, a = (H1 + mg) // 2, (H1 - mg) // 2
    return EN.StartState(period=2, clock=1200.0, home_score=h, away_score=a, team_fouls={"home": 0, "away": 0}, period_scores={"home": [h], "away": [a]}), (h, a)


def run_halftime(r, prior, cfg: dict, n_sims: int, gid=None, league: str = "ncaab"):
    """MACHINE kernel from the archived halftime state of one game."""
    M = machine(league)
    EN, rules = M["EN"], M["rules"]
    gid = gid or r.espn_id
    inp = game_inputs(r, prior, cfg["K"])
    tab = table_from(inp, rules.max_possession_s())
    start, (h, a) = start_state(r, league)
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
