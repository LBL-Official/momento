"""Training provenance and the register of borrowed (non-NCAAB-fit) parameters for M5-M8. A test (tests/test_mm_models.py) fails if code or artifacts
reference NBA packages / data paths, or if a parameter named here disappears from the code without the register being updated."""
from __future__ import annotations

LEAGUE = "NCAAB"
SOURCE = ("STRYKE-NCAAB store (ESPN men's college basketball): final scores + team/player box scores of completed 2026-27 games, ET-date point in time. "
          "M5-M8 are result / box-score level models: they do NOT read play-by-play; NCAAB play-by-play feeds M1 and the live methods (ticket TK-PBP-FEATURES).")


def training_block(train_through: str | None, n: int | None = None, extra: dict | None = None) -> dict:
    return {"league": LEAGUE, "season": "2026-27", "source": SOURCE, "train_through": train_through, "n_train": n, "nba_data_used": False, **(extra or {})}


# status: FITTED (2026-27 NCAAB, chronological, PIT) | BORROWED (value or form from NBA work / literature, not fit on NCAAB) | STRUCTURAL (NCAAB rule or definition)
PARAMS = {
    "M5.team/conference ridge lambdas, home term, level window, sigma_a/k, sigma_t": {"status": "FITTED", "how": "DEV rolling origin 2026-27"},
    "M5.gamma (availability shift)": {"status": "FITTED", "how": "DEV shrunk OLS; ~0 +- 0.49", "prior_sd": "0.5 (chosen, not NBA)"},
    "avail.GAME_SCORE weights (Hollinger)": {"status": "BORROWED", "origin": "NBA box-score formula", "effect": "availability layer only; recency/flat vs none on EVAL -0.0005 log loss [-0.0022, +0.0009], DEV gamma ~0: effect indistinguishable from zero"},
    "avail.K_MIN=100, MIN_CANDIDATE_MINUTES=3": {"status": "BORROWED", "origin": "chosen constants, not tuned", "effect": "not measured; same bound as game-score effect"},
    "avail.p_plays (availability/pplays.py)": {"status": "FITTED", "how": "2026-27 participation rows before the date"},
    "derive.0.475*FTA possession constant": {"status": "BORROWED", "origin": "standard basketball estimate", "effect": "0.44 vs 0.475 moves pace by ~1%; pace enters only the live contract"},
    "derive.K_PACE=5, LEAGUE_FALLBACK=68.0": {"status": "BORROWED", "origin": "chosen shrinkage; fallback only with no 2026-27 game at all (flagged PACE_LEAGUE_FALLBACK)"},
    "M6.hyper-parameters (XGB 200/3/0.05, ADA 100, LR C=1, MLP 50x50 a=1e-2, KNN 25, DT 5/15, OOF 120/80)": {"status": "BORROWED", "origin": "NBA M6 provisional point, scaled down for data size; never searched",
                                                                                                        "effect": "unknown; no search run; EVAL slope 0.69 suggests over-confidence"},
    "M6/M7.20 paper predictors, window 10, min 3 games, rest cap 7 d": {"status": "BORROWED", "origin": "paper feature list / NBA provisional window", "effect": "min games 3 (NBA 5) was set for college schedules; not tuned"},
    "M6/M7/M8 model coefficients, trees, calibrators": {"status": "FITTED", "how": "refit every ET date on 2026-27 rows before it"},
    "M7.RF grid (depth, leaf), variant": {"status": "FITTED", "how": "DEV rolling origin, 110 rows (optimistic)"},
    "M7.N_TREES=300": {"status": "BORROWED", "origin": "NBA M7", "effect": "not measured"},
    "M8.published Jones & Magel NBA coefficients": {"status": "BORROWED", "origin": "NBA fit; stored only as extras.published_nba_as_is, never headline",
                                                    "effect": "as-is on EVAL log loss 2.275 vs refit 0.633 (585 games); 16% of probabilities saturated"},
    "M8.equation form + policies (three_game_*, season_to_date)": {"status": "BORROWED", "origin": "paper / NBA M8 design", "effect": "form only; coefficients refit"},
    "M8.P_FLOOR=0.005, Platt, OOF 120/80": {"status": "BORROWED", "origin": "chosen before EVAL", "effect": "headline 0.633 vs raw logit 0.617 on EVAL (floor+Platt cost 0.016)"},
    "baselines.Elo k/hfa": {"status": "FITTED", "how": "DEV grid, 2026-27"},
    "time constants: 40-minute regulation, halves": {"status": "STRUCTURAL", "origin": "NCAAB rules; M5-M8 contain no 48-minute, quarter or NBA league-mean literal"},
}
