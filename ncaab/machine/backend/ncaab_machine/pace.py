"""Clock calibration for MACHINE-NCAAB (ncaab-pace-0.0.1, PROVISIONAL constants).

Adapted from machine/backend/machine/pace.py and the runner's pilot @ 5d8f2586 (claude/stoic-chaplygin-203b16),
transfer-matrix rows 9, 10, 22 (docs/research_lab/MACHINE_TRANSFER_MATRIX.md).

What transferred:
  - class 2 mechanism (row 9): expected team possessions for the matchup via empirical-Bayes shrinkage of each team's
    relative pace toward a prior, and of the league level toward its prior; a PILOT simulation then finds one duration
    scale `dur_scale` (pinned in the run, so paths regenerate exactly) such that the simulated regulation possession
    rate equals the target. This is the NBA line's single most valuable *validated* optimization (pre-registered
    confirmation: total CRPS -0.94 [-1.37, -0.53] on 200 fresh games) and it corrects a data pathology college feeds
    share (clock-inconsistent fitted possession durations).
  - class 1 mechanism (row 10): game-level pace shock sigma^2 = residual_sd^2 - kernel_log_sd^2, applied per path as
    psi = exp(sigma z + sigma^2/2) with E[1/psi] = 1.
  - row 22 (kernel 0.4.0 MCS-010), adopted from day one: the pilot seed is keyed on (game, cutoff), never on the run
    seed — a run-seeded pilot made the NBA mean total vary 0.38 seed-to-seed vs 0.20 from the paths alone.

What did NOT transfer (class 4 until measured on college data):
  - every NBA constant: K_TEAM=5, K_LEAGUE=60, F_MOD=0.985, F_48=1.0055, SD_LOG_RESIDUAL=0.0466, the pace-0.2.0
    opening profile. The placeholders below are PROVISIONAL, tagged on every output, and must be re-estimated on
    2026-27 college data (the estimation recipe is in each constant's comment). SIGMA defaults to 0.0: until a college
    residual is measured we report that game-level pace uncertainty is NOT yet widened, rather than widening it by an
    NBA number.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np

from .engine import StartState, simulate
from .model import ParamTable
from .rules import RulesEngine

PACE_VERSION = "ncaab-pace-1.0.0"
STATUS = "FITTED_2026_27_DEV"

# V1 constants (ncaab-machine-mcs1/1.0.0), measured on the 2026-27 DEV block (games <= 2026-11-17; tools/v1/tune_dev.py).
# K_TEAM / K_LEAGUE belong to the closed-form `expected_possessions` below (legacy v0 path, unused by V1): the V1 pace is the
# hierarchical log-pace model in estimation.fit (prior sd `tau_pace`, level drift `tau_drift.pace`).
K_TEAM = 5.0
K_LEAGUE = 60.0
F_MOD = 1.0                  # parsed possessions are the kernel's terminal events by construction (possessions.py): no unmodelled share
F_REG = 1.0                  # the V1 pace level is already REGULATION-EQUIVALENT (OT possessions scaled out by 40/(40+5*nOT))
SD_LOG_RESIDUAL = 0.0724     # rolling-origin held-out sd of log(actual / expected) game possessions on DEV (n=556 games; tuned jointly with tau_pace and tau_drift.pace)


def expected_possessions(team_rel: dict, league_pace: float, n_games: dict, league_prior: float | None = None,
                         league_games: int = 0) -> dict:
    """Expected per-team possessions per regulation for the matchup, every component recorded for provenance.
    `team_rel`: {'home': rel_pace, 'away': rel_pace} relative to league (1.0 = league); `n_games` per team."""
    L = league_prior if league_prior is not None else league_pace
    if league_pace and league_games:
        L = (league_games * league_pace + K_LEAGUE * (league_prior or league_pace)) / (league_games + K_LEAGUE)
    rho = {}
    for side in ("home", "away"):
        n = int(n_games.get(side, 0))
        rho[side] = (n * float(team_rel.get(side, 1.0)) + K_TEAM * 1.0) / (n + K_TEAM)
    pace = L * rho["home"] * rho["away"]
    return {"version": PACE_VERSION, "status": STATUS, "expected_team_possessions": pace,
            "target_team_possessions_per_regulation": pace * F_MOD / F_REG,
            "constants": {"K_TEAM": K_TEAM, "K_LEAGUE": K_LEAGUE, "F_MOD": F_MOD, "F_REG": F_REG, "SD_LOG_RESIDUAL": SD_LOG_RESIDUAL},
            "components": {"league_level": L, "rho": rho, "n_games": dict(n_games)}}


def pilot_seed(gid: str, cutoff: str) -> int:
    """Game-and-cutoff-keyed pilot seed (kernel 0.4.0 MCS-010, matrix row 22): never the run seed."""
    return int.from_bytes(hashlib.sha256(f"pace-pilot|{gid}|{cutoff}".encode()).digest()[:8], "little") % (2**63)


def shock_sigma(kernel_log_sd: float, sd_log_residual: float = SD_LOG_RESIDUAL) -> float:
    """Game-level pace shock so total predictive log-sd of game possessions equals the historical residual (row 10)."""
    return math.sqrt(max(0.0, sd_log_residual ** 2 - kernel_log_sd ** 2))


def calibrate(table: ParamTable, rules: RulesEngine, target_per_reg: float, pseed: int, block_size: int = 250,
              n_pilot: int = 1000, max_rounds: int = 4, tol: float = 0.25) -> dict:
    """Find the duration scale s so the pilot's simulated regulation possessions per team match `target_per_reg`.
    The scale is pinned in the run record; regeneration applies the stored scale, never a re-run of the pilot."""
    blocks = list(range((n_pilot + block_size - 1) // block_size))
    start0 = StartState()
    steps = []
    s = 1.0
    per_team = log_sd = None
    for _ in range(max_rounds):
        r = simulate(table, rules, start0, pseed, blocks, n_pilot, block_size, dur_scale=s)
        reg = r.n_ot == 0
        game_poss = r.n_poss[reg] if reg.any() else r.n_poss
        per_team = float(game_poss.mean()) / 2.0
        log_sd = float(np.std(np.log(np.maximum(game_poss, 1))))
        steps.append({"dur_scale": s, "team_possessions_per_regulation": per_team, "log_sd_game_possessions": log_sd})
        if abs(per_team - target_per_reg) <= tol:
            break
        s *= per_team / max(target_per_reg, 1e-9)
    sigma = shock_sigma(log_sd or 0.0)
    return {"model": PACE_VERSION, "status": STATUS, "target_team_possessions_per_regulation": target_per_reg,
            "dur_scale": s, "pace_sigma": sigma, "kernel_log_sd_game_possessions": log_sd,
            "pilot": {"paths": n_pilot, "seed": pseed, "steps": steps},
            "note": "pace_sigma is 0 until a college SD_LOG_RESIDUAL is measured; the pilot seed is game-keyed (MCS-010)"}
