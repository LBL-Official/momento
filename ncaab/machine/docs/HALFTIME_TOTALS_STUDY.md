# Halftime totals study (SM V1 spec §5), 2026-12-03

Research only; 2026-27 data only; submits nothing. Code `backend/tools/v1/halftime_build.py` + `halftime_study.py`; data/results `~/MomentoArchive/ncaab/machine/v1/halftime/` (copy: `HALFTIME_TOTALS_STUDY_results.json`).

## Design
- **Data**: STRYKE-NCAAB plays (db copy of 2026-12-01), regulation halves only (period 1 and 2), team-half counts rebuilt with `possessions.parse_game` (team-half points sum to ESPN team points in 95.7% of team-games; the rest are OT games). 1,196 games with both halves and a pregame forecast.
- **Pregame expectation (PIT)**: release `ncaab-machine-mcs1/1.0.0` coefficients fitted on games dated *before* each game: expected possessions and the six rates (turnover, FT-trip, 2pt make, 3pt make, offensive rebound, FT%, 3PA share), combined analytically into expected points per possession. Half-specific level offsets (1H vs 2H) and a points-per-possession intercept are **DEV-only** constants; M1's known level bias (totals ~4.6 low) is absorbed there, so residuals are relative to the pregame forecast, not to truth.
- **Split**: DEV = 2026-11-08..11-17 (519 games; Nov 1-7 are model burn-in with too little training data), TEST = 11-18..11-30 (677). Thresholds and offsets from DEV only, applied unchanged to TEST. Game-level (cluster) bootstrap, B=1000, 95% intervals. Persistence is estimated separately on DEV and TEST and pooled; no TEST tuning, but the TEST month also overlaps the earlier study's sample.
- **Residuals** are per team and half: actual minus expected, kept continuous. **Slow-half** = 1H possession residual (both teams) in the bottom DEV tercile (<= -2.68 possessions); **cold-half** = 1H points-per-possession residual in the bottom DEV tercile (<= -0.058). Categories slow+cold / slow only / cold only / neither (mixed cases kept).
- **Roster state** is only a proxy: starters with >= 2 / >= 3 first-half fouls and team fouls. There is no college pre-game availability data (see `ncaab/injuries/README.md`: ~4% of rotation absences are ever listed).

## 1. Where a low-scoring first half comes from
Shortfall vs the pregame expectation, both teams, points; model-based Shapley split (8 factors), low = bottom DEV tercile of the 1H points residual (<= -5.1 points):

| component | DEV low 1H (n=173) | TEST low 1H (n=210) |
|---|---|---|
| total shortfall | -12.2 [-13.0, -11.4] | -11.6 [-12.2, -10.9] |
| fewer possessions | -2.7 [-3.6, -1.8] (22%) | -3.1 [-3.8, -2.4] (27%) |
| shot conversion (2pt + 3pt makes) | -7.0 [-7.9, -6.1] (57%) | -6.1 [-6.9, -5.2] (52%) |
| turnovers | -1.3 [-2.0, -0.7] (11%) | -0.9 [-1.5, -0.4] (8%) |
| FT trips drawn | -0.1 [-0.4, +0.1] | -0.4 [-0.6, -0.2] (4%) |
| FT % | -0.2 [-0.5, +0.2] | -0.3 [-0.6, 0.0] (3%) |
| shot mix (3PA share) | +0.1 [-0.1, +0.2] | +0.2 [+0.0, +0.3] |
| offensive rebounds | -0.2 [-0.8, +0.4] | -0.3 [-0.8, +0.1] |
| unmodelled (and-ones, model gap) | -0.8 | -0.6 |

About half the shortfall is missed shots, a quarter fewer possessions, a tenth turnovers; free throws and shot mix are minor. This is a **selection** statement (the lowest-scoring halves are mostly the unluckiest shooting halves), not a persistence statement; see §2. The "all first halves" rows in the JSON show the decomposition is centred (residual ~0 with a constant -0.6 unmodelled term).

## 2. What persists into the second half (team level, own 1H residual -> own 2H residual, pooled, adjusted for opponent's 1H residual, pregame total, 1H margin and |margin|, home/neutral, starters in foul trouble, team fouls)
| component | persistence pooled (95%) | DEV | TEST | unadjusted |
|---|---|---|---|---|
| shot mix (3PA share) | 0.38 [0.34, 0.42] | 0.42 | 0.36 | 0.39 |
| possession duration (s/possession) | 0.48 [0.43, 0.52] | 0.51 | 0.45 | 0.53 |
| possessions | 0.17 [0.12, 0.22] | 0.24 | 0.11 | 0.37 |
| foul drawing (FTA/possession) | 0.15 [0.10, 0.20] | 0.21 | 0.10 | 0.16 |
| offensive rebound rate | 0.14 [0.10, 0.18] | 0.12 | 0.15 | 0.14 |
| turnover rate | 0.13 [0.09, 0.17] | 0.15 | 0.12 | 0.10 |
| FT trip rate | 0.12 [0.07, 0.17] | 0.17 | 0.07 | 0.13 |
| shooting (eFG%) | 0.08 [0.03, 0.12] | 0.11 | 0.04 | 0.07 |
| FT % | 0.02 [-0.01, 0.05] | 0.05 | 0.00 | 0.03 |
| points per possession (total efficiency) | 0.03 [-0.03, 0.08] | 0.06 | -0.01 | 0.04 |
| points | 0.04 [-0.02, 0.10] | 0.06 | 0.00 | 0.10 |

Game level, total points: a 1H points residual carries 0.22 [0.16, 0.28] into the 2H residual (DEV 0.28, TEST 0.16). Decomposed, 1H possession residual carries **0.44 [0.33, 0.55] points per possession** and 1H efficiency residual only 0.15 [0.09, 0.21] per point. So slowness (and possession duration, shot mix and, weakly, foul drawing and turnovers) persists; shooting luck mostly does not. The TEST persistence of possessions and foul drawing is about half the DEV value; treat DEV-vs-TEST differences within a single month as noise, not drift.

Slow/cold categories (2H points residual vs expectation, mean [95%]):
| category | DEV n | DEV | TEST n | TEST |
|---|---|---|---|---|
| slow + cold | 43 | -5.5 [-9.0, -2.0] | 68 | -1.8 [-4.8, +1.6] |
| slow only | 130 | -2.1 [-3.8, -0.5] | 185 | -1.7 [-3.3, -0.1] |
| cold only | 130 | -0.4 [-2.2, +1.3] | 143 | -1.5 [-3.4, +0.2] |
| neither | 216 | +2.0 [+0.3, +3.6] | 281 | +1.0 [-0.4, +2.4] |
Cold-only halves recover in efficiency (2H points-per-possession residual ~0), slow halves stay slow (2H possession residual -3.0 DEV / -1.4 TEST, intervals exclude 0). The 1H shortfall of -15..-17 in slow+cold halves is followed by -2..-5 in the 2H (about 10-30% persists, wide intervals).

## 3. Second-half uplift: is it free throws? (replication)
2H minus 1H total points per game, regulation:
| | n | uplift | of which FT points | FT share of uplift | possessions diff |
|---|---|---|---|---|---|
| DEV | 519 | +7.05 [+5.99, +8.24] | +5.66 [+4.97, +6.33] | 0.80 [0.68, 0.96] | +0.70 |
| TEST | 677 | +6.36 [+5.32, +7.45] | +6.57 [+5.94, +7.19] | 1.03 [0.88, 1.20] | +1.04 |
| all | 1,196 | +6.66 [+5.87, +7.50] | +6.18 [+5.76, +6.65] | **0.93 [0.83, 1.04]** | +0.89 [+0.52, +1.29] |
Field-goal points change +0.5 [-0.3, +1.2]; extra possessions add about +1.0 point, so efficiency per possession (almost all FTs) is ~+5.7. **The earlier finding replicates** (earlier: +7.8 uplift, +7.5 FT, pace flat). Caveats: the samples overlap (not independent confirmation), and "FT share" only says FT points rose, not why (fouls accumulate, bonus). The new pace estimate is small but non-zero (+0.9 possessions), unlike "flat".

## 4. Fixture (descriptive only): 31-29 at the half, over 144.5
First half 60 points; over needs 85 more = 4.25 combined points per remaining regulation minute vs 3.00 in the first half = **+41.7%** (verified in the JSON). The ratio is a feature, not the probability. From the DEV-fit conditional model (2H points = 16.5 + 0.79 x expected 2H + 0.26 x (1H - expected 1H), residual sd 11.0 points, n=519): with 66/70/72/75 expected 2H points and a 60-point first half, P(2H >= 85) in regulation is about **4% / 7-9% / 9-11% / 12-16%** (empirical-residual and normal agree within ~1 point; table in the JSON). TEST calibration of the normal conditional is close (predicted vs observed P(2H >= mu): 0.50 vs 0.47; mu-5: 0.68 vs 0.64; slightly over-confident on the high side). Overtime is excluded here and must be added from the same simulated paths under the contract's definition; not part of this study.

## Priors handed to the live session
`priors_for_live` in the results JSON (pooled adjusted persistence, plus DEV and TEST), and the table in §2. Use: 2H residual of a component = persistence x (1H residual vs M1 pregame expectation, per team), with 1H/2H half offsets from DEV (`design.half_offsets_dev_only`). Largest, most reliable carry-overs: possession duration ~0.48, shot mix ~0.38, then possessions/foul drawing/rebounds/turnovers ~0.12-0.17; shooting ~0.08; FT% and total efficiency ~0.

## Limits
One month, mostly non-conference; DEV only 519 games (Nov 1-7 burn-in). The M1 expectation is the locked 1.0.0 release (biased 4.6 points low on totals; offsets absorb the level, not game-specific bias). Possession duration is on the game clock between terminal events, so it carries stoppage definitions. Shapley shares use a simplified possession model (and-ones/other terms in "unmodelled"). Roster state is foul trouble only. Not covered: the first second-half media-timeout state forecast and the execution evaluation (separate steps in spec §5). No edge or trade claim.
