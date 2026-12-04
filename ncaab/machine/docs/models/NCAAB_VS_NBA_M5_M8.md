## M5-M8 (models session, 2026-12-03): NBA literals, borrowed parameters, training provenance

**Training data (all four):** STRYKE-NCAAB store (ESPN men's college basketball), season 2026-27 only, completed games before the forecast's ET date (PIT), refit every ET date;
`train_through` and `n_train` are in every Forecast under `provenance.training` (`league: NCAAB`, `nba_data_used: false`). **Honest scope:** M5-M8 are result / box-score level
models. They do **not** read play-by-play or game-path data; NCAAB play-by-play feeds M1 and the live methods. The owner directive "trained on NCAAB play-by-play" is therefore
met for M1/L, **not** for M5-M8 (ticket TK-PBP-FEATURES: possession-timing / foul-state features from NCAAB plays for M5-M8; not started).

**Audit result:** no NBA import, NBA data path, NBA parameter file, 48-minute, quarter or NBA league-mean literal in `m5..m8` or `ncaab_machine/mm` (test `test_no_nba_imports_paths_or_param_files`;
`test_artifacts_name_only_ncaab_inputs`). Regulation is 40 minutes (halves) in the pace derivation; OT games are normalised to 40. The home term, conference structure, league level
and variance law are fitted on NCAAB (conference effects halved DEV margin MSE: mismatches / non-D1 opponents are an NCAAB feature the NBA code has no analogue for).

| item | status | NBA-vs-NCAAB note / effect |
|---|---|---|
| M5 team + conference ridge, home term, scoring level window, sigma(margin), gamma | FITTED on 2026-27 DEV | sigma grows with margin (12 -> 17.6) because of mismatches; NBA used one constant |
| M6/M7/M8 coefficients, trees, stack, calibrators | FITTED, refit daily | |
| M7 grid/variant | FITTED on 110 DEV rows | optimistic |
| **M8 published Jones & Magel coefficients** | **BORROWED (NBA)**, reference only (`extras.published_nba_as_is`) | as-is log loss 2.275 vs refit 0.633; 16% saturated |
| M8 equation form, policies | BORROWED form | coefficients refit |
| M6 hyper-parameters (XGB/ADA/LR/MLP/KNN/DT, OOF sizes) | **BORROWED** NBA provisional point, scaled down | never searched; EVAL slope 0.69; effect unknown |
| M7 N_TREES 300, M6/M7 20 predictors, window 10, rest cap 7 d | **BORROWED** | min games set to 3 (NBA 5) for college schedules, untuned |
| Game Score weights (availability value) | **BORROWED** NBA formula | availability effect ~0 (EVAL recency/flat vs none -0.0005 [-0.0022, +0.0009]) |
| avail K_MIN 100, min candidate minutes 3 | chosen constants | not measured |
| possession constant 0.475*FTA, pace shrink K=5, league pace fallback 68.0 | borrowed / chosen | 0.44 vs 0.475 changes league pace 71.0 -> 70.3 (-1.0%); pace only feeds the live contract |
| M8 P_FLOOR 0.005, Platt on OOF 120/80 | chosen before EVAL | floor+Platt cost 0.016 log loss vs raw logit on EVAL |
| NCAAB rule specifics (shot clock, bonus, DQ, media timeouts, OT length) | NOT USED by M5-M8 | they live in the M1 kernel and L methods; M5-M8 see only final scores and box scores |

Register in code: `ncaab_machine/mm/provenance.py` (`PARAMS`). **Still borrowed:** M8 published coefficients (reference only), M6 hyper-parameters, M7 tree count, the 20-predictor / window / rest-cap
feature definitions, the Game Score weights, and the small chosen constants above. Nothing NBA-fit is in a headline probability except through those hyper-parameter and feature choices.
