"""Measured MC convergence: the reported binomial SE matches the empirical seed-to-seed spread of p_home."""
from __future__ import annotations

import numpy as np

from ncaab_machine.engine import StartState, simulate
from ncaab_machine.model import provisional_table
from ncaab_machine.rules import provisional_2026_27

RULES = provisional_2026_27()


def _p_home(seed: int, n: int) -> float:
    t = provisional_table(RULES.max_possession_s(), jitter={"p_make2": 0.015, "p_make3": 0.010})
    blocks = list(range((n + 249) // 250))
    r = simulate(t, RULES, StartState(), seed=seed, blocks=blocks, n_total=n, block_size=250)
    return float((r.home_final > r.away_final).mean())


def test_mc_convergence_matches_binomial():
    n = 2000
    ps = np.array([_p_home(s, n) for s in range(10)])
    p = ps.mean()
    expected_se = np.sqrt(p * (1 - p) / n)
    empirical_se = ps.std(ddof=1)
    # the empirical spread across independent seeds matches the binomial SE within sampling noise of 10 replicates
    assert 0.5 * expected_se < empirical_se < 2.0 * expected_se, (empirical_se, expected_se)


def test_se_shrinks_with_n():
    ps_small = np.array([_p_home(100 + s, 500) for s in range(8)])
    ps_large = np.array([_p_home(200 + s, 4000) for s in range(8)])
    assert ps_large.std(ddof=1) < ps_small.std(ddof=1)
