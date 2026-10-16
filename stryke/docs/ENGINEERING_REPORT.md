# STRYKE — engineering report (2026-10-15; Phase II addendum at the end)

## Implemented

- One-command launch (`stryke/bin/stryke`), API on 127.0.0.1:3001, web on http://strike.localhost:3000 (Vite dev
  with HMR; `stryke build` produces a bundle the API serves itself).
- 30-team navigation by conference and division with official logos; team roster board with five large starter
  cards (PG/SG/SF/PF/C), bench cards in rotation order, team-tinted official headshots, PTS/MIN (or per 75 / 100
  possessions), USG%, TS%, TOV%, on-court ORtg and a shot-mix bar on every starter card; xMIN on bench cards.
- Lineup Intelligence Engine: OFFICIAL (stored games), CONFIRMED (NBA.com lineups via the local news feed,
  attributed), EXPECTED (RotoWire, attributed), PROJECTED (explicit-weight model with evidence, prior blend and
  confidence), SEASON (most starts) — never labelling a projection as confirmed; constrained slot assignment from
  NBA-listed positions, non-traditional lineups flagged.
- Reconstruction engine: events, 5v5 segments, possessions (feed possession team), shot taxonomy (6 primary zones
  + 11 display regions + feed-labelled mechanics), free-throw trips (shooting / and-one / technical / flagrant /
  clear path / one-shot), reconciliation checks against the boxscore.
- Metrics engine with the documented formulas: per-minute / per-75 / per-100 rates, USG% (event estimate) and
  possession-ending usage (attribution), AST%, TOV%, AST/TOV, FGA share, TS%, eFG%, PTS/FGA, PTS/TSA, FTr, 3PAr, 2P% /
  3P% / FT%, OREB% / DREB%, on-court ORtg / DRtg / net / pace, off-court and on/off, five-man lineup splits, usage
  with / without each teammate, zone shares and points shares (free throws as their own component), per-zone
  observed vs empirical-Bayes adjusted FG% with 90% credible intervals and data weight, consistency (SD, MAD, CV,
  P10/P90, SE, rolling 3/5/10, threshold rates), game log with possession / shot / event drill-down, two-player
  comparison.
- Player view: Overview, Shot Profile (interactive hot-zone court with COLD / NEUTRAL / HOT / LETHAL / insufficient,
  seven display modes, shot overlay with per-shot inspection, zone detail with volume / accuracy / scoring /
  conditional usage / consistency, context filters: period, score, clock, home/away, mechanics, distance, teammates
  on/off), Usage & Creation (two usage estimates, conditional usage model scenarios, with/without teammates),
  Lineups & Matchups, Consistency & Trends, Game Log.
- Conditional models (section 19): usage conditional logit, shot-selection multinomial with shrinkage, make-probability
  surface + player offsets + context; hot-zone rating from adjusted PPA vs league with posterior sd; chronological
  holdout calibration with baselines; simulation feature service with batch endpoint; versioned JSON artifacts.
- Pregame mode (both teams, `as_of = tip`), live mode (scoreboard, on-court fives, current-game USG% / TS% / PTS/MIN /
  zones / fouls, current stint, event timeline, SSE with staleness display), Games slate with live scores.
- Settings (season / competition with calendar default, preferred team, normalization, live interval, tooltips),
  data-source probes, store coverage and sync with progress, model fitting with calibration table; searchable
  Statistical Methodology page (68 entries) linked from every abbreviation tooltip.

## Data sources and endpoints actually used

- `https://nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com/NBA/liveData/{scoreboard,boxscore,playbyplay}/…` and
  `staticData/scheduleLeagueV2.json`. These are the origin files behind cdn.nba.com liveData.
- `https://cdn.nba.com/headshots/nba/latest/1040x760/{personId}.png`, `https://cdn.nba.com/logos/nba/{teamId}/global/L/logo.svg`.
- `~/MomentoArchive/news/data/latest.json` (research/nba_news) for reported lineups / availability.
- **stats.nba.com is unreachable from this machine** (hangs to timeout with the nba.com headers), so none of the
  `nba_api` stats endpoints named in the brief are used. The products they would have provided are reconstructed:
  GameRotation → stints from substitutions (minutes match the box to 0.01–0.04 min); BoxScoreAdvancedV3 /
  LeagueDash* → counts summed from the play-by-play; ShotChartDetail → the feed's own shot coordinates and labels;
  CommonTeamRoster → boxscore rosters. The Settings page reports this status live; nothing is substituted with
  fictional data.

## Coverage and validation

| season / competition | games | notes |
|---|---|---|
| 2024-25 regular | 1,230 | prior season |
| 2025-26 preseason / regular / playoffs | 43 / 1,229 / 80 | full |
| 2026-27 preseason | 54 | through 2026-10-15, auto-stored when games go final |

Store: 1.5M events, 469k shots, 531k possessions, 83k lineup segments; full reconstruction of 2,635 games takes
≈62 s (≈42 games/s); DuckDB file ≈390 MB.

Reconciliation across all games: player minutes vs boxscore max 0.04 min except 4 games flagged by the feed
itself (shown per game); player points and FGA vs boxscore: 0 differences; team points pbp vs box: 1 preseason
game differs (flagged); shots == FGA and shot points == FG points in every game; 4 games with a non-5v5 segment
(feed gaps, flagged); 15 inferred period-opening fills in 2,635 games. Feed possessions vs
FGA + 0.44 FTA − OREB + TOV agree within ≈2 possessions per team-game.

Lineup projection back-test (2025-26 regular season, `as_of = tip`, inactive list known, 200 team-games per
window): starters matched 90.8% / 86.7% / 87.0%, all five 58.5% / 50.5% / 49.5% (Nov–Dec / Jan–Feb / Mar–Apr).
Confidence output is calibrated against these numbers and reported on the board.

Conditional models, chronological holdout (train ≤ 2026-03-09, score 2026-03-10 onward; 47,508 shots / 52,634
possessions), log loss lower is better:

| model | full | player-only | league / uniform |
|---|---|---|---|
| make probability (Brier 0.2244) | 0.6382 | 0.6384 | 0.6402 |
| zone selection (6 classes) | 1.467 | 1.469 | 1.587 |
| usage (which of the five ends it) | 1.571 | 1.575 | 1.609 |

Reliability of the make model is tight across bins (e.g. predicted 0.36 → observed 0.36 on 21k shots; 0.86 →
0.87). Honest reading: player identity carries most of the signal; lineup / game-state context adds a small but
consistent improvement on the full season and nothing measurable on a 54-game preseason (reported as such).

Tests: 31 backend tests (formulas, shrinkage, fixture cases, real-game reconciliation, idempotent upsert, season
switch changes every query, pregame cutoff, on-court usage denominator, official bench order, registry ↔ code,
API smoke incl. "no models fitted → 404 not fabrication", model mechanics on synthetic data) — all passing.

## Performance (MacBook Air M4)

Board 0.05–0.13 s, player overview 0.03 s, shot profile 0.04 s, lineups/on-off 0.02–0.05 s, consistency 0.05 s,
full re-reconstruction 62 s, model fit 24 s for a full season (1.4 s preseason). Images cached on first use and
pre-warmed for players seen in the last 45 days. Cached statistics browse offline; source probes show what is
unreachable.

## Remaining limitations

- Public play-by-play has no shot clock, defender distance, contestedness or matchup assignments; STRYKE marks
  these unavailable rather than inferring them.
- stats.nba.com products (tracking, matchups, official rotations) are not reachable here.
- The conditional models use two defensive-lineup indices (rim / three suppression) rather than defender identities;
  exact 5v5 lineup interactions are learned only through teammate-usage features.
- Confirmed / expected lineups depend on the local news feed being up (it was during this build); otherwise the
  board falls back to PROJECTED and says so.
- Headshots are official head-and-shoulder PNGs, not full-body cutouts (no permissible source offers those).
- Screenshots in `docs/screenshots/` were captured from the in-app browser at 1440×900 (scaled).

## Commands

```bash
stryke/bin/stryke          # start + open
stryke/bin/stryke stop
stryke/bin/stryke test
stryke/bin/stryke sync
```


---

# Phase II addendum — quantitative intelligence engine (2026-10-15/16)

## A. Audit
`docs/STATISTICAL_AUDIT.md`: every statistic classified (observed / reconstructed / descriptive / fitted / unsupported), two
real defects found and fixed — training-time leakage of defensive indices into the make model, and a position-blind
starter selection that put a centre in the PG slot — plus labelling fixes (FTA under "FGA", action vs possession).

## B. Historical reconstruction
No new reconstruction was needed: 2024-25 (1,230), 2025-26 (1,352) and 2026-27 preseason (54) games were already in the
store with verified minutes / points / FGA reconciliation. Phase II adds the per-possession terminal-outcome value
(`made_value_by_possession`) and the first-miss zone used by the continuation model. Every fitted bundle records its
lineage: store engine version, game count and date range, prior bundle and its fit time, training cutoff.

## C–D. Statistical foundations and conditional models
| model | structure | out-of-sample (2025-26 regular, holdout from 2026-03-10: 47,508 shots / 52,634 possessions) |
|---|---|---|
| make probability | league surface (hinge bases on distance / angle, zone, mechanics) + EB player offsets (prior from 2024-25 at validated strength 1.0) + 27 context slopes (defensive PREVENT/LOWER by zone, team defence, teammate composition, usage intensity, fatigue, state) | log loss full **0.6381** · player-only 0.6383 · league 0.6402; Brier 0.2243; reliability within 1 pt per bin |
| shot selection | Dirichlet-shrunk player zone shares (+ prior counts ×0.5) + 16 context slopes | **1.4585** · player-only 1.465 · league 1.587 |
| usage (who ends the possession) | conditional logit, 19 features incl. role interactions, intercept sd from the Hessian | **1.5713** · player-only 1.5755 · uniform 1.609; unseen fives 1.5746 vs 1.5800 |
| possession outcome | multinomial over FGA / FT trip / turnover, offence composition + defensive personnel + state | **0.7473** · league 0.7523; turnover Brier 0.1188 vs 0.1191 |
| OREB continuation | logistic on offence OREB composition, defensive DREB, miss zone | **0.5971** · league 0.6051 |
| 80% predictive interval (makes per player-game) | Beta-Binomial with epistemic sd | coverage 0.88 (conservative) |

2024-25 regular season (no prior available): make 0.6402 / 0.6409 / 0.6425; zone 1.4603 / 1.4659 / 1.5853;
usage 1.5723 / 1.5756 / 1.6094 (unseen fives 1.5741 vs 1.5785); possession 0.7238 / 0.7279; OREB 0.5935 / 0.5999.

2026-27 preseason (54 games, prior = 2025-26 regular): the prior helps the make model (0.6254 at strength 0.5 vs
0.6257 without, league 0.6258), the previous-season zone counts *hurt* (strength 0 chosen), and the context slopes of
the usage model do not beat the player-only model (1.604 vs 1.598) — so the bundle **serves player-only usage and
league-rate possession outcomes** for the preseason. This is reported in Settings → Conditional models as the serve level.

Leakage finding (important): with defensive indices computed in-sample, the richer make model scored *worse* than the
player-only model (0.6398 vs 0.6383). Switching training features to expanding-window indices (each game sees only
earlier games, as at prediction time) reversed the sign on both seasons. Honest features, not more features, were the fix.

## E. Dependency modelling
`POST /api/dependency/scenario`: for a player, an offensive five, a defensive five and a state, returns P(use), outcome
probabilities, zone shares, xFG% per zone, xPPA, team xPPP, OREB continuation — each with a 90% epistemic interval
from 200 parameter draws — and the deltas for teammate / defender swaps and state changes, next to the observed
support (possessions with that offence / defence / exact matchup). `GET /api/dependency/correlations` gives
within-player game-level correlations with Fisher-z shrinkage (e.g. usage × TS% ≈ +0.05, usage × TOV% ≈ +0.03,
usage × FGA/min ≈ +0.85). `GET /api/dependency/distance_curve` exposes the fitted surface.

## F. Frontend integration (visual system unchanged)
Three new player tabs — **Efficiency** (observed vs expected FG% / TS% / points per FGA, decomposition bars, by-zone
expected value, variance vs binomial noise), **Possessions** (observed structure on / off court with splits, the model's
expectation for his most common five), **Dependency** (pick five offensive and five defensive players and a state, run
scenarios) — and the zone-detail panel now shows matchup-adjusted xFG% ± sd, underlying ability FG%, surface FG%,
difficulty, context vs ability effect, effective sample, predictive 80% interval and historical Q1/Q3 as three separate
quantities. Settings shows every bundle's calibration table, serve levels and pregame tests.

## G. Machine interface
`GET /api/machine/v1/schema`, `POST /api/machine/v1/infer` (schema `stryke.machine.v1`, up to 1,000 states per call,
LRU cache keyed by lineups + bucketed state). Returns coherent distributions with epistemic sds, model version, training
cutoff and lineage. STRYKE runs no simulation.

## H. Validation
Pregame acceptance test (`models/validation.py`, persisted under `~/MomentoArchive/stryke/state/validation/`): bundle
fitted through 2026-03-09, 40 games 2026-03-10 → 03-20, lineups = projected starters as of tip + inactive list.
First run (closed-form xPPP): zone log loss 6,640 vs 7,191 league, FG log loss 2,949 vs 3,108 league, usage 1.5755 vs
1.5759 baseline, interval coverage 0.87 — but team xPPP was biased low (1.06 vs 1.16 observed, RMSE 0.145 vs 0.116 for
the league mean). Cause: the composition valued a free-throw trip at 1.17 points when trips average 1.86 and ignored
and-ones. xPPP is now Σ P(terminal outcome) × empirical E[points | outcome]; see the final run below.

Final run (same window, empirical points per terminal outcome, serve levels applied):

| quantity | model | baseline |
|---|---|---|
| team PPP, RMSE over 80 team-games | 0.1175 | 0.1165 (league mean) |
| team PPP, correlation with observed | 0.35 | — |
| mean xPPP vs observed | 1.113 vs 1.159 | — |
| usage log loss over 1,030 possessions with the projected five on court | 1.5755 | 1.5759 (baseline shares) |
| zone log loss, summed over projected starters' attempts | 6,640 | 7,191 (league) |
| FG log loss, summed over projected starters' attempts | 2,948 | 3,108 (league) |
| 80% predictive interval coverage (336 player-games with ≥ 6 attempts) | 0.87 | nominal 0.80 |

Honest reading: zone selection and shot-making are predicted clearly better than the league rates from pre-tip
information; usage is a tie with the baseline shares when lineups must be projected; and team points per possession
from the two projected starting fives does **not** beat the league mean (RMSE 0.1175 vs 0.1165, still ≈0.05 PPP low),
because a game's possessions are not played by the starting fives alone and the composition carries no bench or
minutes model. That gap is the next modelling target; STRYKE reports it rather than hiding it.

## Still unsupported (never fabricated)
Defender assignments and matchup durations, shot clock at release, defender distance / contestedness, catch-and-shoot
labels. Defensive effects are personnel (lineup) effects with uncertainty, never assignments; nothing is causal.

---

# Phase II.b addendum — verification audit and autonomous learning engine (2026-10-16)

## Verification audit (docs/ACCEPTANCE_REPORT.md)
Produced by `models/audit.py` + `learning/report.py` from persisted audit files (`~/MomentoArchive/stryke/state/audit/`).
Highlights (chronological holdouts, 95% game-clustered bootstrap intervals):

| model | 2024-25 | 2025-26 | classification |
|---|---|---|---|
| shot make, context over player ability | −0.00062 [−0.00095, −0.00029], ECE 0.011 | −0.00019 [−0.00061, +0.00018], ECE 0.010 | VALIDATED / EXPERIMENTAL |
| shot make, player ability over league | −0.00166 | −0.00196 | VALIDATED |
| shot selection, context over player shares | −0.00557 [−0.00682, −0.00436] | −0.00655 [−0.00754, −0.00548] | VALIDATED |
| usage, context over player shares | −0.00334 [−0.00434, −0.00246]; unseen fives −0.00437 | −0.00416 [−0.00501, −0.00324]; unseen fives −0.00537 | VALIDATED |
| possession outcome vs league rates | −0.00394 [−0.00505, −0.00287] | −0.00456 [−0.00551, −0.00348] | VALIDATED |
| OREB continuation vs league | −0.0064 | −0.0080 | EXPERIMENTAL (not bootstrapped) |
| xPPP vs league mean (lineup groups) | RMSE 0.306 vs 0.311, unbiased | 0.295 vs 0.293, +0.011 bias | EXPERIMENTAL |

Two correctness defects were found and fixed by the audit: and-one possessions were labelled `ft_trip` instead of
made-FG (store engine recon-1.0.2, all 2,637 games re-reconstructed), and the xPPP composition ignored that a
rebounded miss is retried (terminal-attempt renewal). Before the fixes xPPP was 0.98 vs 1.13 observed; after, 1.133 vs
1.132. The possession identity `points = field-goal points + offence free throws` holds in 100% of possessions
(defensive technical free throws are kept apart in `pts_tech_def`).

Ablations show where information lives: shot location (+0.007), teammate composition for selection (+0.003 / +0.005)
and usage (+0.0013 / +0.0005), defensive personnel for selection (+0.0008 / +0.0009), possession outcomes
(+0.0012 / +0.0009) and, on 2024-25, shot making (+0.0002); game state for possession outcomes (+0.002). Fatigue and
teammate features add nothing measurable to shot making; the usage model's defensive and game-state columns are
alternative-invariant in a conditional logit and contribute exactly zero (documented, to be removed).

Uncertainty: 90% make predictive intervals cover 0.895 / 0.877; the per-player usage 95% interval under-covers
(0.79 / 0.78) and is flagged EXPERIMENTAL. Machine v1 checks on 18 real lineup states: all pass (ids, no overlap,
normalization, ranges, provenance, determinism). Frontend values matched backend inference exactly.

## Autonomous learning engine (`stryke/learning/`)
Immutable bundles + champion registry with atomic publish, 12-step lifecycle supervisor with daily window and
persisted state, forward (never-trained-on) champion-vs-challenger test with a game-clustered bootstrap and explicit
promotion / rollback rules, online feature layer after each verified game, hyperparameter random search with
chronological validation, drift detection (player usage z, zone Jensen–Shannon, team structure, rolling predictive
degradation), unsupervised archetypes (PCA + k-means), rotation learning (joint P(starting five), minutes reconciled
to 240, substitution statistics, postgame evaluation), Machine bundle pinning (`/api/machine/v1/bundles`, `bundle_id`
in `infer`), the **Learning** page and 12 methodology entries. Six lifecycle integration tests run the whole loop on a
temp store built from real games (first champion, pinning + determinism, challenger with forward test, inferior
challenger rejected, rollback + restart persistence, rotation constraints): all pass (10 min).

Not done / honest limits: the usage model still carries its alternative-invariant columns (zero effect) until the
next bundle version; no neural embeddings (not justified by the data size); substitution *transition probabilities*
are observed statistics, not yet a fitted transition model; the preseason bundle serves player-level models because
no context validates on 54 games; xPPP ties the league mean at the lineup level.

# Phase II.c addendum — 2015–present historical intelligence, point-in-time reconstruction, zero-leakage replay (2026-10-16)

## Source audit (what exists, what does not)

| Era | Play-by-play | Coordinates | Lineups / subs | Wallclocks | Possession field | Source |
|---|---|---|---|---|---|---|
| 2019-20 → 2026-27 | NBA liveData (S3 origin mirror) | tenths of a foot, NBA area labels | starters + substitution actions | `timeActual` per event | yes | `sources/livedata.py` |
| 2015-16 → 2018-19 | ESPN site API summary plays | feet (converted), no area labels | starters + substitution plays | `wallclock` per play | no (inferred from the acting team) | `sources/espn.py` |

Not available anywhere for the historical range and therefore never fabricated: order-book style tracking, defender
locations, shot-clock readings, historical injury reports, lineup announcements with timestamps, feed publication logs.
stats.nba.com (nba_api) hangs from this machine and was not used.

## Defects found and fixed during the historical verification (in order found)

1. **Replay panel never loaded a state on first open** — the state effect did not depend on the loaded timeline (`History.tsx`).
2. **Games stored before the `final_at` column existed had no finalization wallclock** (2,637 games) — `POST /api/historical/repair-final-at` backfills it from the last event wallclock; strict mode would otherwise have excluded every pre-migration season.
3. **Bundle eligibility was date-granular** — a bundle trained at 16:30 on a day could not serve 16:31 the same day although earlier games that day were legitimately eligible; `service.bundle_eligible` is now timestamp-precise (own knowledge cutoff ≤ T **and** last eligible observation < T).
4. **`completed_game` admitted games in progress at the cutoff** (rule was `tip < T`) — the 2023-11-01 demonstration bundle showed a last eligible observation (18:32) after its own cutoff (16:30). Rule is now `coalesce(final_at, tip) < T`; every cutoff bundle fit under the old rule was withdrawn (registry events) and refit.
5. **ESPN period-start markers carried a 0–0 score**, so the running-score delta went negative at each period start and the first possession of the next period absorbed all prior points (E[pts | missed] ≈ 1.0, xPPP ≈ 1.8 on ESPN-era bundles). Normalizer `espn-1.2` carries the previous period's final score; ESPN games are keyed by engine + normalizer version and were re-ingested; bundles trained on the corrupted possessions were withdrawn.
6. **ESPN "Offensive Charge" counted as a turnover next to the paired "Offensive Foul Turnover" play** (turnovers over-counted by the number of charges) — the charge is now the offensive foul (`espn-1.1`).
7. **Two 2018-19 preseason games had an empty ESPN play feed and were stored as reconstructed games with box-only rows** — the ingestion now records games with fewer than 50 plays as `pbp_unavailable` and never stores them; `POST /api/historical/repair-empty-games` removed the two.
8. **The ESPN 2015-16 feed omits some made field goals** (box FGM − play-by-play made FG ≈ 3 per game in the regular season; team scores are still exact because points come from the feed's running score). This is a source gap, reported per season (`fgm_gap_mean`) and per game (`max_pts_diff`, `team_game.box_fgm` vs `pbp_fgm`), never filled in.
9. **Some 2015-16 ESPN summaries ship a box with every stat at zero or `--` although the plays exist** (102 of 1,018 team rows at the time of the check). Normalizer `espn-1.3` marks such a box `BOX_UNAVAILABLE`: player and team box columns are null (never 0), starter flags and names are kept, team points come from the running score, and `GET /api/historical/quality?season=` lists per-team box-vs-play-by-play reconciliation (largest gaps first) so the gap is visible, not filled in.
10. **Re-ingestion after a normalizer change skipped dates already walked** (ESPN checkpoints are per date) — a season whose stored ESPN games carry an older engine + normalizer version now re-walks every date; cached raw copies rebuild without the network delay.
11. **Test suite order dependence** — the store module's 3-game assertions and the "no models fitted → 404" check failed when the whole suite shared one session store; every test module now gets its own data directory.

## Temporal metadata model

Event time (`clock`/`period`, `time_actual`), first-observed time (`fetched_at` in provenance), ingestion time
(`ingest_log.at`), finalization time (`games.final_at` = last event wallclock), bundle training cutoff
(`meta.train_through`, `lineage.cutoff`, `lineage.max_eligible_observation`), prediction time (`audit.prediction_timestamp`).
Correction time is not available (the archived feeds are single snapshots), which is documented on every answer.

## Replay integrity modes

See `docs/ARCHITECTURE.md` → knowledge modes. The UI labels each answer with the mode and the sentence
"certified zero-leakage: no" plus the reason (no publication logs).

## Point-in-time store, cutoff bundles, Machine contract

`Scope(as_of, mode)` restricts every query; bundles trained with a cutoff are immutable and registered; the Machine
rejects ineligible bundles with HTTP 409 and labels retrospective use. Same-day precision: a bundle trained at 18:00 UTC
on a given day (earlier games that day eligible) serves 18:01 but is rejected at 17:59 (`tests/test_leakage.py`).

## Verification

`tests/test_leakage.py` (temp store, 70 games): future-game mutation (flipped shot results and tripled points in a
later game change neither the pinned prediction nor a refit), future-lineup mutation, future-model rejection,
season-average contamination, strict-mode exclusion without finalization time, cross-season prior not from the
future, lineup hindsight kept as evaluation target only, same-day timestamp precision.

Results of the walk-forward, backtests, coverage and the mandatory demonstration: `docs/HISTORICAL_REPORT.md`.

# Phase II.d addendum — historical backfill completion and validation refresh (2026-10-16)

The 2026-10-16 ingestion job (2015-16 → 2023-24) died at 2019-20 and had silently under-collected every liveData
season. Finishing it surfaced six source/engine defects; all are fixed in code, checkpointed per game, and re-ingested
(`ENGINE_VERSION` recon-1.0.3, every stored season rebuilt from the cached raw files). Numbers: `docs/HISTORICAL_REPORT.md`.

## Defects found and fixed (continuing the Phase II.c list)

12. **Mirror status words.** The liveData boxscore of 0021900973 (DEN @ DAL 2020-03-11, the last game before the
    suspension) carries `gameStatus: "finalbox"` (a word, not 3); never-played ids after it carry `"pregame"`. The typed
    store raised on the INTEGER `status` column, the whole 25-game batch was lost and the job ended in `error`.
    `livedata.game_status()` maps the mirror's status words (anything else is `None`, never guessed); the batch upsert
    now falls back to per-game upserts and records the one bad game under `failed` (`HistoricalJob._flush`).
13. **Never-played ids were stored.** A `pregame` box with no play-by-play (cancelled 2019-20 games 974–1230, playoff
    games 6/7 of short series) was being reconstructed and stored as a non-final game. Such ids are now recorded under
    the checkpoint's `not_final` and never stored; the repair endpoint purges rows stored before the guard.
14. **Playoff and play-in ids are 0-based series.** `0042000101` is 2021 round 1 *series 0* game 1 and `0042000401` is
    Finals game 1; the candidate generator started every round at series 1, so series 0 of every round — including
    every Finals game — was never requested. 2020-21 → 2023-24 had stored 61–63 of 83–87 playoff games and one
    play-in game each. Fixed (`livedata_candidates`); every play-in (6/season) and playoff game is now stored.
15. **The mirror does not serve 269 regular-season 2019-20 ids** (336 schedule holes counting the 67 legacy-variant files of defect 16) (403 on box and/or play-by-play: most games between
    2020-01-23 and the suspension, 31 earlier ones, ~10 bubble/playoff games). New `espn_fill` mode: after a liveData
    season with schedule holes (`schedule_holes`), ESPN regular-season/playoff events with no stored mirror game between
    the same teams within one day are ingested with `E19…` ids, `source_box`/`source_pbp` labelled per game, coverage
    source `nba_livedata_s3+espn_fill`. ESPN lists some late West-coast games under the next UTC date with a 12:00Z
    placeholder (DET @ POR 2020-02-23 appears on 02-24), which is why the match is ±1 day: an exact-date match stored
    three games twice on the first pass (purged). Preseason is never filled.
16. **Legacy play-by-play variant.** 67 mirror files (2020-02-22 → 2020-03-11) write `shotResult` as `": Made"` /
    `": Missed"` and carry no `xLegacy`; the parser read them as all misses (team FGM 0, points off by up to 55).
    `livedata.feed_variant()` refuses the variant (`unsupported_feed` in the checkpoint, counted as a schedule hole), so
    those games come from ESPN. `POST /api/historical/repair-unsupported-feed?season=` purges games stored before the guard.
17. **One-action substitutions (reconstruction defect).** Early-2019-20 liveData files (~134 games) encode a substitution
    as one `out` action carrying `subsInPersonId`; the reconstruction only read in/out pairs, so the incoming player was
    never put on court (minutes off by up to 28, dozens of non-5v5 segments, 0021900011: max minute diff 28.4 → 0.02 after
    the fix). Fixed in `reconstruct/game.py` (first-presence pass and the event loop); the engine version bump re-reconstructed
    every season — seasons without that form reconstruct identically, verified on 0022300500 / 0022301000.

18. **NBA Cup final.** ESPN lists the in-season tournament final (2023-12-09 LAL–IND) as a regular-season game while the
    mirror serves it under its own id and competition (`0062300001`, `cup`); the first 2023-24 fill therefore stored it
    a second time as `regular`. Cup-final ids are now mirror candidates, so the fill sees the game as present; the ESPN copy
    was purged by the repair endpoint.

## Data facts recorded (not fixed)

- 2019-20 after the backfill: 1,059 regular-season games (exactly the number played: 971 before the suspension + 88
  seeding games) and 83 playoff games; 345 regular-season and 10 playoff games are ESPN-sourced and carry the ESPN
  limitations (no `possession`, no NBA area labels, ESPN wallclock only). The 2020 play-in (POR–MEM) is on neither source.
- Two mirror playoff files are incomplete and stay as reported: 0041900305 (ECF G5) is missing 13 points of play-by-play
  (box 108 / 121 vs pbp 95 / 109); 0041900111 reconstructs with a 21-minute player gap.
- 0022301104 (ATL @ DET 2024-04-03) ships a full play-by-play under a `pregame` box; it is a `not_final` hole filled from ESPN.
- ESPN dates can be the UTC date for late games (see 15); 2015-16 → 2018-19 dates were stored as walked and are not
  corrected (no reliable tip time in those summaries).
- Walk-forwards now exist for 2018-19 → 2025-26 (regular season, 30-day steps, 30-day warm-up). Only 2025-26 had a
  cross-season prior (`2024-25_regular`); every earlier season ran with prior strength 0 because no full-season bundle
  of its predecessor is registered. 2019-20 has four windows with no games (the suspension), left unscored. ESPN-era
  windows (2018-19) stay EXPERIMENTAL in the classification regardless of score. Pregame backtest windows exist per
  era (2018-19, 2019-20, 2020-21, 2022-23, 2025-26); the model beats the league constant on team PPP in four of five
  and is labelled EXPERIMENTAL at best — starters-only xPPP is not a full-game forecast.
- Quality per ESPN season (`/api/historical/quality`, team rows): 2015-16 regular 320 box-unavailable rows, FGM gap
  mean 1.34; 2016-17 326 / 0.01; 2017-18 326 / 0.02; 2018-19 0 / 0.03 (a few truncated play feeds, e.g. two PHX games
  missing 19 points). None is filled in.

# Phase III addendum — advanced statistical intelligence, feature engineering & data-mining engine (2026-10-16/17)

Full report: `docs/intelligence/17_implementation_report.md` (24-row acceptance matrix, validation numbers, limitations). Chapters: `docs/intelligence/README.md`.

## What was built
- `stryke/features/` — registry (26 definitions: the 24 mandatory features + multiscale decayed rates + change-points), point-in-time frames, estimator library, four feature families, temporal module, discovery (interaction screening with FDR + held-out gain, player and lineup archetypes with stability, sequence mining), chronological validation suite, feature store (as-of estimates, validation rows, discovered features, payload cache), orchestration service, MACHINE v2 contract.
- `api/features.py` — `/api/features/*` and `/api/machine/v2/*` (mounted by one line in `api/app.py`).
- `frontend/src/components/advanced/` — Player → Advanced Stats with nine tabs, fourteen backend-driven controls, registry-driven info icons, insufficient-data states, exports, comparison.
- `metrics/registry.py` — bridge so every feature is a methodology entry (`#/settings/methodology/<id>`).
- Docs: `docs/intelligence/` (16 chapters + implementation report; feature dictionary and registry generated from code).

## Design decisions
- Exposure is the game-clock time of the team's possessions while the player is on court; OREB continuations are never possessions; a shooting foul on an attempt is one trip.
- Shot quality (no shooter identity) is a separate logistic layer over the league surface with defence + game-state context, fitted per bundle; conversion is the full make model. Expectations only from bundles trained before the cutoff.
- Prior strengths estimated from population dispersion (gamma–Poisson) or own game-to-game dispersion (CSS κ), bounded.
- The BOCPD change signal is the posterior mass on short run lengths (P(r=0) equals the hazard by construction).
- Every feature in the payload is computed independently (`_safe`): a failure degrades to `unsupported` with the reason.

## Honest validation outcomes (2025-26 regular season, chronological 70/30 split, game-clustered bootstrap)
Validated: shot-location mix (Δ log loss −0.113), ending-class distribution (−0.0095), foul-trip propensity (−0.0068), turnover propensity (−0.0016), shot quality layer (train log loss 0.6355 vs 0.6392 bare surface). Marginal / descriptive: team×origin PPP (RMSE 1.1891 vs 1.1917), team rebound recovery (−0.0008). Not better than the baseline: recency-weighted shot share for the next 20 opportunities (decayed h=10 0.5282 vs season-to-date 0.5284), pre-period teammate-off splits vs pooled share (MAE 0.0251 vs 0.0246). Harmful as first configured: BIC change-point flags (next-5 Δ −0.0029, 46% false positives on shuffled series) → penalty raised to 2·ln N (false positives 12%, still no predictive gain: Δ −0.0036) and flags labelled hypotheses.

## Defects found and fixed during the build
Frame alias bug in the possession CTE; team rebounds stored with NULL pid (identity fix); lineup id sets replaced string parsing (and a frozenset slipped into an index lookup — fixed); P-spline knot count in the bootstrap; BOCPD reported the hazard instead of a change signal; legacy bundle without `bundle_id` crashed the payload; `pca` return arity; the decayed-rate payload was 337 KB per game before compaction (now ≈ 66 KB).

## Not done
Dedicated predictive tests for UEF / CSMR / SSS / TACR / LIE / USS / SCEV; league UEF prior wiring; full-season materialization for every season; a direct PlayByPlayV3 adapter (endpoint unreachable from this machine).

# Phase IV addendum — availability, injury, pregame lineup, predictive rotation, replay tiers & MACHINE Q2 context (2026-10-16/17)

Full report and acceptance matrix: `docs/availability/27_implementation_report.md`; chapters: `docs/availability/README.md`.

## Source audit (NBA-native only)
- Official NBA injury-report PDFs: downloadable from the league's static archive for 2019-11 → present (hourly slots through late 2025, 15-minute slots from the 2025-26 season; preseason days return 403). Parsed with the first-party stdlib extractor vendored from `research/nba_news`; 96–100% player match after diacritics handling.
- stats.nba.com (PlayByPlayV3, boxscoretraditionalv3 period filters, GameRotation, daily lineups) unreachable from this machine: not used; rotation labels come from STRYKE's reconstructed Q2 stints.
- liveData box-score availability fields (`status`, `notPlayingReason`, `starter`, `oncourt`, `played`, `minutes`): archived with receipt times during live games (Tier A); the finalized file is Tier D only.
- No paid aggregators.

## What was built
`stryke/availability/` (bitemporal store, injury-report ingestion with history rebuild and backfill job, KnowledgeSnapshot with groups A–E and tiers A/B/C/oracle, validator), `stryke/rotation/` (segregated labels, cutoff-eligible feature rows, logistic participation / opener models, ridge minutes reconciled to 60, discrete-time substitution hazards with Monte-Carlo trajectories, conditional-Bernoulli joint opening fives, Last10 and Q1-rule baselines, cutoff-eligible model registry, walk-forward backtest per tier, parity harness, Q2PredictionContext + validator), `stryke/live/archive.py` (live archive with receipt times and Q1-end freeze through the same builders), `api/rotation.py` (18+ routes), frontend `advanced/Rotation.tsx` (player Availability & Rotation tab; game Q2 readiness view with hidden actuals, parity button, MACHINE validity badge), docs `docs/availability/` (26 chapters + report), tests `tests/test_rotation_leakage.py` (A–K).

## Honest status
See the acceptance matrix in chapter 27 for implemented-and-verified vs insufficiently-validated vs blocked items, the backtest numbers per tier, and the parity evidence (code-path equivalence on recorded-equivalent streams until 2026-27 archives accumulate).

## Real-game acceptance (2025-26, Tier B, model trained through 2026-02-21)
| Game | Cutoff (Q2 12:00 = last Q1 wallclock + 45 s) | Reports before cutoff | Confirmed unavailable at cutoff | Predicted Q2-opening five (p) | Actual five (revealed after) | Parity | Context |
|---|---|---|---|---|---|---|---|
| 0022500899 DAL @ ORL, 2026-03-05 | 16:37:18 PT | 28 rows | ORL: Isaac (knee), F. Wagner (ankle); DAL: Irving (surgery), Bagley, B. Williams, Cisse (G League), +3 | ORL top five 0.277 = **actual**; DAL top 0.053, actual not in top 3 (seven unavailable, ten Q1 participants) | ORL match; DAL miss | admitted events 133 = 133, forecasts identical | valid |
| 0022500970 MIL @ ATL, 2026-03-14 | 12:38:29 PT | 12 rows | ATL: Kuminga (knee), Newell, Gilbert (G League); MIL: two two-way players | ATL actual = model's 3rd (0.084; top 0.273); MIL actual = model's 2nd (0.116; top 0.128) | within top 3 both | admitted 126 = 126, forecasts identical | valid |

Backtest (80 later games): participation Brier 0.049 vs 0.070 (Q1-rule) / 0.128 (last-10); joint opening-five log loss 4.64 vs 5.66 / 6.19; minutes MAE 1.19 vs 1.38 / 1.71; 80% coverage 0.887; top-1 opening five 0.150 vs 0.181 for the Q1-rule (the model is better calibrated but not sharper on the single most likely five). Tests: `tests/test_rotation_leakage.py` 11 passed; full suite 80 passed.
