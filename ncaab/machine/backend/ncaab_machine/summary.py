"""League-tagged results contract for MACHINE-NCAAB: ncaab-machine-results/0.1.

Adapted from machine/backend/machine/summary.py @ 5d8f2586 (claude/stoic-chaplygin-203b16), transfer-matrix rows 2,
26, 27, 28 (docs/research_lab/MACHINE_TRANSFER_MATRIX.md):
  - every output is league-tagged ("ncaab") and carries the rules version it was simulated under;
  - uncertainty is reported in separated sources: (a) predictive spread = empirical quantiles, (b) MC sampling error =
    binomial SE (plus a block-clustered SE when epistemic block draws are on), (c) coefficient/epistemic uncertainty =
    sampled per block when enabled, otherwise declared `not_sampled` — never folded in silently;
  - cover probabilities against ARBITRARY spreads come from the margin distribution (half-point lines exact; integer
    lines report push probability separately);
  - player-level stats are NOT modelled by the team-level v0 engine and are therefore ABSENT, declared in
    `not_modelled` — never zero-filled tables (NBA rule, matrix row 28).
"""
from __future__ import annotations

import numpy as np

from .engine import GRID_STEP, SimResult
from .rules import RulesEngine

CONTRACT = "ncaab-machine-results/0.1"
QS = (0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95)
QN = ("q05", "q10", "q25", "q50", "q75", "q90", "q95")


def _q(x: np.ndarray) -> dict:
    if x.size == 0:
        return {n: None for n in QN} | {"mean": None, "sd": None}
    v = np.quantile(x, QS)
    return {"mean": float(x.mean()), "sd": float(x.std()), **{n: float(a) for n, a in zip(QN, v)}}


def _se(p: float, n: int) -> float:
    return float(np.sqrt(max(p * (1 - p), 0.0) / max(n, 1)))


def _cluster_se(y: np.ndarray, cl: np.ndarray) -> float:
    """Cluster-robust SE of a mean (clusters = RNG blocks; with epistemic block draws this includes coefficient
    uncertainty, since each block holds one coefficient draw)."""
    n = y.size
    ybar = y.mean()
    cl = cl - cl.min()
    s = np.bincount(cl, weights=y - ybar)
    M = int((np.bincount(cl) > 0).sum())
    if M < 2:
        return float("nan")
    return float(np.sqrt((s ** 2).sum() * M / (M - 1)) / n)


def cover_probs(margin: np.ndarray, lines: list[float]) -> list[dict]:
    """P(home covers) vs arbitrary home spread lines (line = home -3.5 means home must win by 4+)."""
    out = []
    for line in lines:
        need = -float(line)                                 # home margin needed strictly to cover a home line of `line`
        cover = float((margin > need).mean())
        push = float((margin == need).mean()) if float(need).is_integer() else 0.0
        out.append({"home_line": float(line), "p_home_cover": cover, "p_push": push,
                    "p_away_cover": max(0.0, 1.0 - cover - push)})
    return out


def total_probs(total: np.ndarray, lines: list[float]) -> list[dict]:
    out = []
    for line in lines:
        over = float((total > line).mean())
        push = float((total == line).mean()) if float(line).is_integer() else 0.0
        out.append({"total_line": float(line), "p_over": over, "p_push": push, "p_under": max(0.0, 1.0 - over - push)})
    return out


def build(res: SimResult, rules: RulesEngine, game: dict, provenance: dict, spread_lines: list[float] | None = None,
          total_lines: list[float] | None = None, epistemic: dict | None = None) -> dict:
    n = int(res.sim_id.size)
    h, a = res.home_final.astype(float), res.away_final.astype(float)
    margin, total = h - a, h + a
    hw = res.home_final > res.away_final
    p_home = float(hw.mean())
    p_ot = float((res.n_ot > 0).mean())
    epi_on = bool((epistemic or {}).get("enabled"))
    win = {"p_home": p_home, "p_away": 1 - p_home, "p_ot": p_ot,
           "mc_se": {"p_home": _se(p_home, n), "p_ot": _se(p_ot, n)},
           "block_clustered_se": {"p_home": _cluster_se(hw.astype(float), res.block)}}
    nr = rules.n_regulation_periods
    labels = [f"H{i+1}" for i in range(nr)] + [f"OT{i+1}" for i in range(rules.ot_slots)]
    periods = []
    for i, lab in enumerate(labels):
        mask = np.ones(n, bool) if i < nr else (res.n_ot >= i - nr + 1)
        if not mask.any():
            continue
        ph, pa = res.periods[mask, i, 0].astype(float), res.periods[mask, i, 1].astype(float)
        periods.append({"period": lab, "n_paths": int(mask.sum()), "home": _q(ph), "away": _q(pa), "margin": _q(ph - pa), "total": _q(ph + pa)})
    st = {k: np.asarray(v) for k, v in res.acc["stats"].items()}
    teams = {}
    for s, side in enumerate(("home", "away")):
        poss = max(float(st["poss"][s]), 1.0)
        teams[side] = {"possessions_per_game": float(st["poss"][s] / n), "points_per_possession": float(st["pts"][s] / poss),
                       "fg_pct": float(st["fgm"][s] / max(st["fga"][s], 1)), "fg3_pct": float(st["fg3m"][s] / max(st["fg3a"][s], 1)),
                       "fg3a_share": float(st["fg3a"][s] / max(st["fga"][s], 1)), "ft_pct": float(st["ftm"][s] / max(st["fta"][s], 1)),
                       "turnover_rate": float(st["tov"][s] / poss), "ft_trip_rate": float(st["ft_trips"][s] / poss),
                       "oreb_continuation_rate": float(st["oreb"][s] / max(st["miss"][s], 1)),
                       "trip_kinds": {k: float(x) for k, x in zip(("shooting", "one_and_one", "two"), st["trip_kind"][s] / n)},
                       "common_fouls_per_game": float(st["common_fouls"][s] / n)}
    uncertainty = {
        "predictive_intervals": {"method": "empirical quantiles of simulated outcomes (q05-q95)"},
        "mc_sampling_error": {"method": "binomial sqrt(p(1-p)/n); block-clustered SE alongside", "values": win["mc_se"]},
        "parameter_uncertainty": (
            {"status": "sampled_per_block", "method": "one coefficient draw per RNG block from posterior sds (estimation.py); "
                                                      "the block-clustered SE therefore includes coefficient uncertainty",
             "n_blocks": int(np.unique(res.block).size)} if epi_on else
            {"status": "not_sampled", "note": "point estimates only; with early-season college data the epistemic term dominates — "
                                              "prefer epistemic=enabled runs"})}
    out = {"contract": CONTRACT, "league": rules.league, "season": rules.season,
           "rules": {"version": rules.rules_version, "status": rules.status},
           "game": game, "provenance": provenance, "n_sims": n,
           "win": win, "points": {"home": _q(h), "away": _q(a), "margin": _q(margin), "total": _q(total)},
           "p_ot": p_ot, "ot_distribution": {str(k): float((res.n_ot == k).mean()) for k in range(int(res.n_ot.max()) + 1)} if n else {},
           "periods": periods, "teams": teams,
           "cover": cover_probs(margin, spread_lines or [-9.5, -6.5, -3.5, -2.5, -1.5, 1.5, 2.5, 3.5, 6.5, 9.5]),
           "totals": total_probs(total, total_lines or [float(x) for x in np.arange(np.floor(total.mean()) - 12.5, np.floor(total.mean()) + 13.5, 5.0)]),
           "uncertainty": uncertainty,
           "not_modelled": {"players": "team-level v0: no player identities, rotations, minutes or box stats are simulated; "
                                       "player tables are absent, never zero-filled (transfer-matrix row 28)",
                            "stats": ["player minutes", "player points", "rebounds", "assists", "individual fouls"]},
           "diag": res.diag}
    return out


def trajectory(res: SimResult) -> dict:
    """30-s grid margin trajectory (matrix row 27)."""
    G = res.grid.shape[1]
    hw = res.home_final > res.away_final
    tr = {k: [] for k in ("t", "n_paths", "home_mean", "away_mean", "margin_mean", "p_home_lead", "p_home_win_given_t") + tuple(f"margin_{q}" for q in QN)}
    for g in range(G):
        have = res.grid[:, g, 0] >= 0
        if not have.any():
            continue
        gh, ga = res.grid[have, g, 0].astype(float), res.grid[have, g, 1].astype(float)
        mg = gh - ga
        tr["t"].append(g * GRID_STEP); tr["n_paths"].append(int(have.sum()))  # noqa: E702
        tr["home_mean"].append(float(gh.mean())); tr["away_mean"].append(float(ga.mean()))  # noqa: E702
        tr["margin_mean"].append(float(mg.mean())); tr["p_home_lead"].append(float((mg > 0).mean()))  # noqa: E702
        tr["p_home_win_given_t"].append(float(hw[have].mean()))
        for qn, v in zip(QN, np.quantile(mg, QS)):
            tr[f"margin_{qn}"].append(float(v))
    return tr
