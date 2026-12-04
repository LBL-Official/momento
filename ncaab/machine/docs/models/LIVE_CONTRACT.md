# What M5-M8 expose to the live adapters (L1-L8)

Every `Forecast` from M5-M8 now carries: `p_home`; `margin` {mean, sd, q05..q95}; `total` {mean, sd, q..}; `document.provenance.pace_estimate.target_team_possessions_per_regulation`
(the field `lcommon/adapter.contract_from_forecast` reads) and `extras.pace`, `extras.pace_info`, `extras.derived_fields`, `extras.history_tier`. Deterministic (seeded), PIT (games dated before the ET date).

| model | p_home | margin | total | pace |
|---|---|---|---|---|
| M5 | own | own (mean, sd, quantiles) | own (ridge) | derived team-level (below) |
| M6, M7 | own | DERIVED `probit_of_p_home` (mu = s * Phi^-1(p), s from the M5 DEV variance law); carries nothing beyond p_home | DERIVED: M5 ridge total component | derived |
| M8 | own (logit) | own OLS branch (sd = refit residual sd; not forced to agree with p) | DERIVED: M5 ridge total component | derived |

Pace derivation (`mm/derive.py`): poss = FGA - OREB + TOV + 0.475 FTA, regulation-normalised, per-team rate shrunk to the league mean (5 pseudo-games), log-additive; flags
`PACE_PARTIAL_HISTORY_<side>_n<k>` / `PACE_LEAGUE_FALLBACK`. Slate 2026-12-01: 62.6-76.2 possessions, no missing field on any of the 66 games for M5 or for M6-M8 where they forecast.

Cold start: >= 3 prior 2026-27 games per team = `history_tier: full`. 1-2 games = labelled `PARTIAL_HISTORY` (features from the games that exist; models were trained on >= 3). A team with 0 games = `Unavailable`
(66-game slate: 56 full, 4 partial, 6 unavailable per model). Fallback quality (29 EVAL games, `evidence/fallback_eval.json`): clearly worse than M5 (M6 +0.17, M7 +0.29, M8 +0.19 log loss vs M5),
about at the flat/Elo level; treat as low-confidence. M5 needs no fallback.

Pairings: models declare nothing; a pairing exists when the live adapter lists the model in `pairs_with` and `registry.allow_pairing` accepts it (supervisor side). Nothing was changed there.
