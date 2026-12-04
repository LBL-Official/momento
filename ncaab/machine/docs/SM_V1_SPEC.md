# Stryke Machine V1 for NCAA Division I men's basketball: owner specification (2026-12-03)

Verbatim brief from the owner. Sessions work against this file; sections are assigned in `SM_V1_ASSIGNMENTS.md`.

Build Stryke Machine V1 for NCAA Division I men's basketball. Use the existing NBA Stryke Machine as the architectural reference and the existing NCAAB research as your starting evidence. Own the implementation, run it on real games, and verify the results through the normal application entry points.

The first milestone is one historical game that I can replay at three moments: pregame, halftime, and the first actual second-half media timeout. At each moment I want to see what SM knew, how many possessions it expected, how efficiently each team was expected to score, the joint distribution of remaining points, and the fair probability of every listed totals strike. Then run that exact implementation over a chronological holdout. Design the system so the same code can score a live game.

## 1. Start by inspecting what already exists

Read the repository instructions and trace one NBA game from ingestion through STRYKE features, MACHINE forecasts, simulation, calibration, market comparison, Full Game, and Results. Find the actual code paths, schemas, jobs, tests, and application routes. Identify which parts are genuinely league-independent and where NBA assumptions enter.

Locate and inspect the existing NCAAB assets, including any team tempo/efficiency priors, ESPN play-by-play and box scores, historical halftime studies, market quote recorder, totals-ladder dashboard, and game/team/market mappings. Prior work reported broad team coverage. Verify the distinct D-I teams, non-D-I opponents, seasons, and usable games yourself. Check whether any historical ratings were computed using the full season before using them in training.

Write a concise migration map with actual paths and four columns: NBA capability, existing NCAAB asset, required change, and verification. Then proceed with implementation in the same session. Preserve working NBA entry points and keep league-specific rules explicit. Do not mechanically port every NBA model, feature, or calibrator.

## 2. Build the point-in-time college game state first

Create a canonical representation for season, team, player, game, venue, roster membership, event, and market identifiers. Handle team aliases, transfers, neutral sites, conference changes, and non-D-I opponents. Declare how games against non-D-I teams enter ratings and report their coverage separately.

Implement a season-versioned men's college rules adapter against the applicable official NCAA rules. Cover two 20-minute halves, five-minute overtimes, period boundaries, shot-clock resets, team fouls and bonus, personal fouls and disqualification, free-throw sequences, offensive rebounds, held balls and possession arrow, and media timeouts. Preserve an unknown state when the feed cannot establish a field. In particular, distinguish an observed media timeout from an inferred stoppage near a scheduled media mark.

Define three reproducible decision snapshots:

- Pregame: use a configured cutoff before tip. Record the cutoff and the latest available timestamp of every input.
- Halftime: use the first reliable halftime state available to the application. Exclude all second-half information.
- First second-half media timeout: use the first qualifying observed media-timeout state, with a documented convention for which same-clock events are included. Exclude events received after the decision cutoff. If the timeout cannot be identified, report that game as unavailable for this checkpoint.

Distinguish game clock, provider event time, first receipt time, and correction time wherever available. Deduplicate events and preserve ordering through same-clock fouls, free throws, rebounds, substitutions, and corrections. Label historical event-time replay separately from receipt-time replay. A corrected archive cannot establish what the live application knew at the time.

Produce a coverage table by season and checkpoint. Reconcile replayed halftime and final scores with box scores. Where the inputs allow it, also reconcile possessions, fouls, and player minutes. Explain discrepancies and report exclusions with denominators.

## 3. Train a college-specific STRYKE feature layer

Implement the following feature families in priority order. For each, document its source, timestamp, unit, fallback, coverage, and the basketball quantity it is intended to predict.

A. Opponent-adjusted team strength and tempo
Estimate offensive efficiency, defensive efficiency, and possessions or possession duration using only prior games. Account for opponent strength, venue, and schedule connectivity. Use partial pooling for sparse samples. Learn how much previous-season information to carry forward, particularly early in the season. Save the rating snapshot used for each prediction.

B. Scoring and defensive matchup
Model offensive turnovers against turnovers forced, offensive rebounding against defensive rebounding, 2P/3P attempt mix and conversion, foul drawing against foul propensity, FT trips, and FT conversion. Preserve denominators. Distinguish a team generating valuable attempts from a team converting unusually well on a small sample. Add shot-location, transition, scheme, and defender features only when college feed coverage and labels support them.

C. Roster, coach, availability, and minutes
Model returning minutes and usage, departures, incoming transfers and their former roles, freshmen, coaching changes, bench depth, foul trouble, and uncertainty about availability. Enforce 200 player-minutes per regulation team-game plus 25 per overtime in a complete simulated game. Propagate uncertainty about which players receive minutes and usage.

Repeat the NBA starter-history experiment on college data. Compare a verified pre-tip projected five, a prior-game-five proxy, and a team-only fallback on the same eligible games. Also report each method's coverage across all games. Grade minutes error, empirical interval coverage, and downstream team-score distributions. Realized starters and final box-score minutes are outcome labels. Never silently backfill a pregame input with either.

D. Context and endgame
Include home/away/neutral venue, rest, tournament or consecutive-day setting where known, margin, time remaining, possession, team bonus, foul trouble, and available timeouts where reliable. Estimate how clock consumption, intentional fouling, substitutions, and FT scoring vary by time and margin. Measure whether these features improve the upper tail in close games and the lower or upper tails in blowouts.

## 4. Implement three forecast layers with explicit targets

1. Pregame team baseline. Train one row per game to predict the joint distribution of both teams' scores from team strength, pace, roster, and venue. Preserve the dependence induced by shared pace. This is the baseline that more complicated models must beat.

2. Direct live remaining-score model. At each eligible checkpoint, the target is each team's points scored AFTER that snapshot. Use the pregame forecast and only the live observations available by the cutoff. Define regulation and overtime targets explicitly. Train and evaluate a fallback that works when detailed possession or lineup inputs are missing.

3. Possession simulator. Learn elapsed game-clock time and scoring or event outcomes jointly, or condition one on the other. Simulate turnovers, attempts, rebounds, foul and FT sequences, substitutions where supported, clock consumption, and endgame decisions. Handle offensive rebounds without counting an extra change of possession. Handle dead-ball free throws without consuming live game time. Simulate overtime from tied regulation paths.

Use one joint set of paths per forecast to derive winner, margin, team totals, and full-game totals. Respect each instrument's settlement definition. Check that scores are legal, paths reproduce the observed starting state, spreads and totals reconcile to the two team scores, and under probabilities are monotone across increasing strikes. Make simulation reproducible and quantify Monte Carlo uncertainty at the displayed strikes.

Preserve the individual model distributions. If you build an ensemble or calibrator, fit it only on chronologically eligible predictions and compare it with the strongest individual model. Keep raw and calibrated scores visible. Choose the simpler model when the complex one fails to improve the relevant held-out forecast.

## 5. Make halftime totals the first substantive research test

Answer this question: when a first half is low scoring, how much of the shortfall came from fewer possessions, weaker shot conversion, turnovers, fewer free throws, or a different shot mix? Which components persist into the second half after conditioning on pregame expectations, opponent, margin, and roster state?

Implement a slow-half versus cold-half analysis. Define these categories from pace and efficiency residuals relative to the pregame forecast. Set thresholds using development data, allow mixed cases, and retain continuous residuals. Estimate persistence for possession duration, turnovers, offensive rebounds, shooting, and foul drawing. Replicate the earlier finding that free throws explained much of the second-half uplift. Report the new estimate and uncertainty, whether or not it agrees with the old study.

For every totals strike, show the minimum additional points needed for the over, required combined points per remaining regulation minute, change from the observed scoring rate when defined, SM under/over probability, and overtime contribution. Show remaining possessions, each team's points per possession, FT points, and remaining-score intervals. Check that OT attribution uses the same simulated paths and the applicable contract definition.

Use this arithmetic as a fixture: at 31-29 at halftime, over 144.5 requires 85 additional points. That is 4.25 combined points per remaining regulation minute versus 3.00 in the first half, a 41.7% increase. The ratio is a descriptive feature. Estimate the probability from the conditional distribution.

At halftime also forecast the distribution of clock, score, and foul state at the first second-half media timeout where the data supports this target. At the actual timeout, score that forecast and issue a fresh settlement forecast. Keep any estimate of buying at 63c and selling at 69c in a separate execution evaluation using timestamped quotes, depth, trades, and explicit fill assumptions. A price touch or favorable final score does not establish a fill.

## 6. Validate as if the system had been running live

- Use chronological train, development, and untouched test periods. Keep all snapshots, strikes, and team rows from a game together. Fit ratings, imputations, feature transforms, calibrators, and blend weights using only eligible earlier data. Record the dates and counts.
- Compare a simple opponent-adjusted baseline, independent basketball-only SM, the contemporaneous Kalshi midpoint, and a separately identified SM-market blend. Ensure the independent forecast has no market-derived inputs. Compare models on matched games, checkpoints, strikes, and timestamps. Also report independent SM on the full basketball sample.
- Report score, margin, and total MAE; total-distribution CRPS; winner and strike Brier score and log loss; and empirical interval coverage and interval width. Use game-balanced weights for ladder metrics and game-level resampling for paired uncertainty intervals.
- Report performance by checkpoint, early versus later season, roster continuity, conference and cross-conference game, D-I/non-D-I opponent, venue, mismatch size, slow/cold half, close game/blowout, bonus state, and input coverage. Show sample sizes. Report market freshness and missing quotes.
- Run ablations in an interpretable sequence: team strength and pace -> matchup features -> roster/minutes -> live pace and efficiency -> foul/FT state -> endgame behavior. Compare each addition on the same games. Publish regressions as well as improvements.
- Freeze model version, feature schema, data cutoff, checkpoint definitions, and scoring protocol before any forward evaluation. Retain original predictions so subsequent corrections cannot overwrite the record of what SM predicted.

## 7. Deliver it through Full Game and Results

Extend the existing application conventions. In Full Game, let me select an NCAAB game and move between pregame, halftime, and first second-half media. At each checkpoint display the score and as-of time, input quality, expected remaining possessions and efficiency, score distribution, ladder probabilities, and corresponding market snapshot when available. Explain the largest changes from the previous checkpoint with measured quantities. Label any attribution method and its limitations.

In Results, let me choose model, checkpoint, comparison, and the college-specific filters above. Show the eligible denominator, usable games, missingness, paired differences, and uncertainty beside the metrics. Make it possible to open an individual replay from an aggregate result.

## 8. Verify and report completion

First get one real game working from raw events through the user-facing report. Then verify edge cases including overtime, a low-scoring half, foul-heavy play, neutral site, missing lineup data, same-clock event ordering, and an unidentifiable media timeout. Use targeted fixtures where a historical game cannot establish a specific invariant. Run the chronological evaluation and check that the displayed figures match saved predictions.

Return:
1. The NBA-to-NCAAB migration map and actual paths changed.
2. Exact commands to rebuild data, train, replay one game, run the holdout, and open Full Game and Results.
3. One worked game at all three checkpoints, with the actual timestamps, forecasts, and ladder probabilities.
4. Coverage and reconciliation results, holdout comparison and ablation tables, and the largest observed failure modes.
5. A clear account of which outputs are verified on historical data, which have forward evidence, and which depend on unavailable inputs.

If a source or history is missing, implement the supported fallback, quantify the affected scope, and continue independent work. Do not invent data, claim a run that was only configured, or substitute an attractive example for the holdout. This task covers research, replay, application integration, and shadow scoring. Keep live order placement outside its scope.
