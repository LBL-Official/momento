# NCAAB roster / minutes layer (SM V1 spec §3 C), 2026-12-03

Code `ncaab/machine/roster/` (`history.py` PIT features, `model.py` models + allocation simulator, `provider.py` registry-facing provider, `experiment.py`
starter-history experiment), tests `backend/tests/test_roster.py` (6 pass), evidence `~/MomentoArchive/ncaab/machine/v1/roster/` (`experiment_2026-27.json`,
`experiment_2025-26.json` DEV replication, `exp_*_preds_*.parquet` = every saved per-player prediction, `coverage_*.json`, `identification_coverage.json`,
`snapshots/<date>.jsonl` = provider snapshots). Research only; nothing deployed, nothing committed (ncaab/ is untracked). NCAAB data only; no NBA-fit parameter.

## What was built
* **PIT features** per (team game, pool player): season-to-date minutes per team game, L5, previous-game minutes, missed streak, start history, shrunk fouls/40
  (prior 60 min at 3.6 PF/40), shrunk points per minute (prior 100 min at 0.35), prior-season role (minutes per game, team, start rate; last season's box rows of the same
  ESPN athlete, any team), class year/experience and roster membership (2026-27 roster snapshot). Cutoff = start of the game's ET date (games dated strictly before it).
  Weight of the current season `f = n/(n+4)` (n = team games played; K=4 fixed, not tuned).
* **Models**: P(plays) = L2 logistic; E[minutes | plays] = ridge on the same design (+ `f` interactions). Both refit walk-forward on rows dated before the block.
* **Complete minutes allocation** (`model.simulate_team`): per path draw who plays (Bernoulli p), raw weights `mu * lognormal(sigma)`, allocate to **200 + 25 n_OT** team minutes
  with a per-player cap of 40 + 5 n_OT (water-filling), n_OT drawn from the PIT rate of games with 3 / 4+ periods. Every path sums exactly (test + `sum_err_max = 0`
  in all 1,271 x 4 evaluations). `OTHER` is a pseudo-player holding the PIT-expected minutes of box-score players in neither the roster snapshot nor the team's history
  (estimated on team games that look like the eligible ones: n_tg >= 3, pool >= 5; mean 0.16 min/game vs 0.17 actual in the eval window).
* **Provider** (`RosterMinutesProvider`): `min_share_distribution(team_id, date_et, game_id, method, n_sims)` returns per player `p_play`, expected minutes, q10/q50/q90 minutes,
  expected share and its q10/q90, P(>=4 PF), role (returner / transfer_in / freshman / no_prior_record), plus team block (bench depth = effective number of players
  `1/sum(share^2)`, top-5 and bench 6-10 share, expected minutes missing, foul-trouble exposure, P(OT), sum check) and `inputs` (cutoff, latest box date used, roster
  snapshot fetched_at, training rows, sigma, listing overrides, starter source). `team_features(team_id, date_et)` returns flat floats for a feature registry.
  `save_snapshot` appends to `roster/snapshots/<date>.jsonl` (append-only). Default method `prior_five` (see result: indistinguishable from `team_only`; the choice is cosmetic).
  `use_listing=True` + `tip_ns` overrides `p_play` from `ncaab.injuries.hook` where a listing exists before tip (4.4% of rotation absences; default off).

## Coverage of the inputs (2026-27 through 2026-11-30; `coverage_all_games_2026-27.json`, `identification_coverage.json`)
| input | coverage |
|---|---|
| team games in store | 3,290; 3,016 have any pool player, 274 (8.3%) none (first games of non-D-I teams: no roster, no history) |
| **verified pre-tip projected five** | **0 games.** The store's starter flags come from the finished box score with no receipt time (the live poller does not yet record the first summary that carries starters, LIVE_POLLER_SPEC). No team announcement / lineup source exists (ESPN injuries empty, Covers/RotoWire list injuries only). |
| previous-game five available | 2,648 (80.5% of all team games; 99.7-100% in the eval window, the gap is each team's first game and non-D-I teams) |
| team-only (pool >= 5) | 3,016 (91.7%) |
| same eligible games (n_tg >= 3, previous five, pool >= 5) | 1,856 (56.4% of all); window 11-18..11-30: 1,271 of 1,368 (92.9%) |
| roster snapshot | 361 teams / 5,510 players (fetched 2026-11-04; 264 of 625 teams in the box scores are non-D-I and have none). Class: Sr 1,607, Fr 1,388, Jr 1,266, So 1,240, NA 9 |
| returning minutes | 1,844 roster players have a 2025-26 record with the same team; players with a 2025-26 record logged 70.4% of 2026-27 minutes |
| incoming transfers + former role | 1,733 identified from a 2025-26 record at another team (prior minutes/game, start rate, points/min). ESPN's `transfer` flag marks 2,162; 95 flagged have no record in our store (former role unknown); 0 identified-by-record are unflagged |
| freshmen | 1,257 Freshman-class players with no prior record (role = class average; no recruiting rank / HS data); 676 non-freshmen with no record (JUCO / non-D-I / foreign: role unknown) |
| departures | identifiable only via the roster snapshot (last-season minutes not on the roster); in 2025-26 and 2024-25 runs there is no roster table, so `ret_minutes_share` is NaN there |
| coaching changes | **unavailable**: no machine-readable source in the store (`teams` has no coach field). Feature emitted as NaN, never imputed |
| availability | participation-based p_play only; listing hook covers ~4% of absences (see `ncaab/injuries/README.md`) |

Caveat: the roster snapshot was fetched 2026-11-04, i.e. after the first three days of games; mid-season arrivals are not on it (they enter the pool on first appearance
via the history set) and players who left remain on it (p_play falls with the missed streak).

## Starter-history experiment (2026-27, walk-forward, PIT)
Methods share one minutes model and differ only in the starter information; same team games for all. (a) verified pre-tip five: **no source, 0 games, not scored**.
(b) `prior_five`; (b+) `start_history` (previous five + start rate; NBA "FULL" analogue); (c) `team_only`; (o) `oracle_realised_five` = realised starters, an OUTCOME LABEL used
only as a ceiling and never exposed by the provider. Refit every 3 days on rows dated before the block. The interval scale (sigma multiplier) was chosen on a DEV window
(2026-11-11..17, nominal 80% coverage) and frozen for the test window **2026-11-18..30**: 1,271 team games (about 640 games), 4 methods, 150 paths each.
Rotation set = players with team-only expected minutes >= 5 (method-neutral). Paired differences vs `team_only` with game-level bootstrap 95% intervals.

| method | MAE min (rotation) | RMSE | CRPS | 80% coverage (nominal 0.80) | width | top-5 hit on actual starters |
|---|---|---|---|---|---|---|
| team_only (c) | 6.018 | 7.757 | 4.312 | 0.793 | 17.57 | 0.817 |
| prior_five (b) | 6.007 | 7.749 | 4.309 | 0.791 | 17.51 | 0.846 |
| start_history (b+) | 6.007 | 7.747 | 4.305 | 0.791 | 17.47 | 0.844 |
| oracle realised five (ceiling, label) | 5.784 | 7.320 | 4.117 | 0.782 | 16.88 | 0.965 |

Paired MAE differences vs team_only: prior_five -0.004 [-0.017, +0.008]; start_history -0.004 [-0.017, +0.009]; oracle -0.205 [-0.269, -0.143]. CRPS: +0.003 [-0.007, +0.012], -0.001 [-0.011, +0.008], -0.181 [-0.225, -0.139].
**Result: the previous game's five adds nothing measurable over team-only minutes history (the minutes history already carries it), exactly the NBA finding (ADDENDUM_175 FULL/PAYLOAD/NOHIST).** Knowing the *actual* five would be worth 0.2 minutes of MAE and 0.18 CRPS, so a verified pre-tip source is the only starter input with value, and none exists yet; the `starter_source` field in every output says so.
Other minutes numbers: MAE over all pool players 4.76; out-of-pool minutes MAE 0.36 min per team game; unexplained minutes share in eligible games 0.1%.

### Downstream team-score distributions (M1 machinery)
Baseline = M1's saved per-game team means (`eval/eval_games_scored.parquet`, 2026-11-18..30; M1's total is ~2.5 points per team low, so the fair baseline is M1 + the
train-mean bias). Roster term = (roster-implied scoring index `sum m_i * ppm_i` per 200 minutes from the simulated minutes) minus the team's typical-roster index, one coefficient fitted
on M1 games before 11-25 (733 team games), scored on 11-25..30 (530 team games); the minutes-uncertainty (path variance of the index) is added to the score sd.
| | CRPS | MAE | corr(delta, residual) |
|---|---|---|---|
| M1 as saved | 6.393 | 9.054 | |
| M1 + bias correction (fair baseline) | 6.291 | 8.935 | |
| + roster term, team_only | 6.296 (+0.008 [-0.017, +0.032]) | 8.942 | 0.000 |
| + roster term, prior_five | 6.297 (+0.009 [-0.015, +0.033]) | 8.943 | 0.006 |
| + roster term, start_history | 6.296 (+0.008 [-0.017, +0.031]) | 8.941 | 0.001 |
| + roster term, oracle five (ceiling) | 6.295 (+0.005 [-0.012, +0.022]) | 8.941 | 0.006 |
The raw "improvement" over M1 as saved (-0.10 CRPS) is entirely the bias correction. **The roster/minutes information carries no detectable team-score signal in 2026-27 so far**, with any starter method or the oracle; the coefficient on the index is negative (wrong sign), so it must not be wired into a release. This agrees with `availability/STATUS.md`: even oracle availability gave nothing at team level. Limits: one month, 530 test team games, one crude scoring index (points per minute, no usage/efficiency split or defender interaction), M1 itself team-level.

### DEV replication on 2025-26 (labelled DEV; same code, own chronology, prior = 2024-25 box rows; no roster table so no departure/freshman features)
Eval 2025-11-24..12-31 (dev window 11-17..23 chose the interval scale 0.65 for 80%), 2,889 team games, same eligibility rule (the JSON's coverage block counts the whole season; scored games end 12-31).
| method | MAE (rotation) | RMSE | CRPS | 80% coverage | width | top-5 hit | paired MAE vs team_only | paired CRPS vs team_only |
|---|---|---|---|---|---|---|---|---|
| team_only | 5.829 | 7.503 | 4.176 | 0.822 | 18.37 | 0.813 | | |
| prior_five | 5.819 | 7.489 | 4.170 | 0.820 | 18.30 | 0.847 | -0.005 [-0.015, +0.003] | -0.003 [-0.008, +0.003] |
| start_history | 5.822 | 7.492 | 4.173 | 0.818 | 18.28 | 0.846 | -0.003 [-0.012, +0.006] | -0.001 [-0.006, +0.005] |
| oracle (label ceiling) | 5.585 | 7.029 | 3.969 | 0.827 | 18.07 | 0.949 | -0.226 [-0.258, -0.194] | -0.202 [-0.223, -0.180] |
Same conclusion in a larger independent season: starter history from the box score does not beat team-only minutes history; only the realised five helps. Out-of-pool minutes MAE is 1.7 here (no roster snapshot, so new players are unexplained until they appear). Downstream team-score test not run for 2025-26 (no saved M1 per-game means).


## Carry-over input for team strength (`provider.returning_minutes`)
`returning_minutes(pg, ro, season)` -> per roster team `ret_same_team` (last-season minutes/game of players back with the same team / 200; mean 0.265 over the 361 roster teams),
`ret_incl_transfers` (adds incoming transfers at former-team minutes/game; mean 0.635), transfer/freshman counts. Cached `returning_minutes_2026-27.json`. strength_eval's 0.13 is the same
quantity averaged over ALL teams with 2025-26 minutes (teams without a roster get 0); the definitions agree, the populations differ. Consumed by `strength.fit_ratings(ret=...)`.

## Failure modes / limits (read before using)
1. No verified pre-tip five anywhere; "prior five" is the previous game's box starters (known at the cutoff, but a coach change, injury or senior night breaks it: top-5-hit 0.85).
2. Interval scale: the raw sigma (fitted on log minutes given the realised played set, then combined with Bernoulli play draws) over-covers (93% at multiplier 1.0 on the dev window). The multiplier 0.5 was chosen on 2026-11-11..17 to hit 80% and gave 79.3% on the test window; it was the LOWEST value in the 2026-27 dev grid (0.5-1.0), so a lower value might fit as well. Intervals are right on average, not calibrated per player type.
3. Roster snapshot is a single early-November fetch (see caveat); departures need it, so DEV seasons have no departure/freshman features.
4. First-game-of-season and non-D-I teams without a pool: 274 team games (8.3%) produce nothing but the `OTHER` bucket; not graded.
5. Foul trouble is a Poisson exposure from shrunk PF/40 and projected minutes; it is not fed back into the simulated minutes (no in-game foul-driven substitution) - that belongs to the live/possession models.
6. Usage: scoring rate only (points per minute); no usage-rate model yet. Returning usage share is not computed.
7. PIT is date-level: same-day earlier games are excluded (conservative); the box-score receipt time of an earlier game is the ESPN fetch in the store, not a measured live receipt.

## How to run
```
cd ncaab/machine
uv run --python 3.12 --with numpy --with pandas --with pyarrow --with scikit-learn --with duckdb --with scipy python -m roster.experiment --season 2026-27 --dev-start 2026-11-11 --eval-start 2026-11-18
uv run --python 3.12 --with numpy --with pandas --with pyarrow --with scikit-learn --with duckdb --with scipy python -m roster.experiment --season 2025-26 --dev-start 2025-11-17 --eval-start 2025-11-24 --eval-end 2025-12-31 --label DEV_REPLICATION --n-sims 100
cd backend && uv run --python 3.12 --with pytest --with numpy --with pandas --with pyarrow --with duckdb --with scipy --with scikit-learn python -m pytest tests/test_roster.py -q
```
```python
from roster.provider import RosterMinutesProvider
out = RosterMinutesProvider().min_share_distribution("<espn team id>", "2026-12-04", game_id="<id>")
```
