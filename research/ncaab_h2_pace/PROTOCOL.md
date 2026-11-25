# NCAAB second-half scoring acceleration vs live totals — frozen protocol v1

Status: FROZEN when `config_frozen.json` and this file are hashed into `FREEZE.sha256` (before any outcome
in the panel is read). Anything decided after that is labelled EXPLORATORY.

Research only. Reads our archive (S3 normalized tables + raw tape + catalog) and the account's own fills for the
motivating trade (GET only). Places no orders; touches no bot, collector or host.

## 0. Question

When a live full-game total requires materially faster scoring than observed so far, does the market under-price
the under in identifiable states, after normal second-half uplift, regression, late fouling and overtime?
Benchmark hypothesis H775 (fixed, not tuned): second-half regulation points = first-half points + 7.75.

## 1. Data (ours only)

| What | Source |
|---|---|
| Quotes (best yes bid/ask, last, volume, OI) every ticker-channel update | `normalized/ticker_updates` (archive host replay of the raw tape), extracted by `extract.py` |
| Public prints | `normalized/trades` |
| Game state, plays, receipt time | `normalized/espn_plays` (`first_seen_ns` = our receipt, `wallclock_ns` = ESPN event time), `normalized/game_state` |
| Strikes, results, ESPN id link | `catalog/markets/<date>.json` |
| Motivating trade | account fills + order record (GET), raw tape `tape/kalshi` + ESPN summary |

Not used: the Kalshi public API for any panel/test data.

## 2. Population and exclusions

* NCAA men's D-I games with a `KXNCAAMBTOTAL` ladder in the catalog, schedule dates 2026-11-02 … 2026-11-23,
  ESPN id linked, ESPN plays present in our feed, contract settled.
* Excluded entirely (hypothesis-generating): App State vs Yale 2026-11-24, and every game on 2026-11-24
  (motivating slate; Ole Miss–BYU was traded on the same idea the same afternoon; slate not yet normalized).
* Coverage reported, not dropped silently: missing ESPN plays, missing clock state, missing/stale quote.
* Strata reported separately: D-I vs D-I, neutral site, conference game; pregame-total tercile.

## 3. Split (chronological, by schedule date)

* DEV: 2026-11-02 … 2026-11-17 (the block other NCAAB studies already exposed for winner prices; no totals
  study has used it). All model fitting, bins, the scoring curve, feature choices.
* EVAL (sealed): 2026-11-18 … 2026-11-23, the repo-wide unexposed 2026-27 NCAAB block. Read once, after
  freeze, for the primary tests and the headline tables. A new idea formed after reading EVAL needs the
  prospective block (2026-11-25 onward) as its holdout.
* Scoring-only history (DEV for scoring, never for market tests): ESPN play-by-play for 2024-25 (816 games,
  `Backtesting Suite/Data/NCAAB/`) and 2025-26 (849 games, `ROLLER/data/ncaab/2025_2026/canonical/pbp/`),
  P5 games only (selection stated in every table that uses them).

## 4. Clock, decision time, quotes

* Decision state = our ESPN **scoreboard** receipt (`game_state`, source `espn_scoreboard`, polled ~15 s,
  median receipt 25 s after the event): score, period, clock. `t_dec` = its `first_seen_ns`.
* Play-derived features (possessions, fouls, 3PA, FTA) use only `espn_plays` rows with `first_seen_ns ≤ t_dec`
  (summary polled ~60 s, median receipt 59 s after the event), ordered by ESPN `sequence`; they may lag the
  scoreboard score, and the lag in plays is recorded per row. ESPN event time (`wallclock_ns`) is used only for
  retrospective labels and audits. Revisions: a play's latest version at `t_dec` is used; later edits are not.
* Regulation minutes remaining `m` = (2 − period) × 20 + clock (period ≤ 2); OT states are excluded from panels.
* Quote at `t_dec`: the latest `ticker_updates` row of the strike with `wall_ns ≤ t_dec`, age ≤ 60 s, both sides
  present, spread ≤ 10¢. Mid = (bid + ask)/2. Market P(under) = 1 − mid.
* Taker execution price = ask of the NO side (= 1 − yes_bid) at the first quote with `wall_ns ≥ t_dec + 2 s`
  (latency) and age ≤ 60 s. Maker benchmark price = NO bid (= 1 − yes_ask) at `t_dec`, labelled
  PRICE_BENCHMARK (fill not established).

## 5. Panels

* PRIMARY: one snapshot per game, the first state with period = 2 and clock ≤ 16:00, accepted only if that clock
  is ≥ 15:00 (tolerance 60 s of game clock). Strike: the full-game strike with a valid quote whose mid is
  closest to 0.50; tie → lower strike.
* SECONDARY clocks (same rule, clock ≤ X within 60 s): halftime (first state period 2 clock 20:00 before the
  first 2H play, i.e. end of 1H receipt), 12:00, 8:00, 4:00; plus every official TV timeout in the 2H.
* FULL LADDER: at the primary clock, every strike with a valid quote and 0.05 ≤ mid ≤ 0.95.
* Inference keeps all rows of one game together (game-clustered bootstrap, 2 000 resamples).

## 6. Labels (per row)

```
H = floor(K) + 1 − S                # points still needed for the over
r_required = H / m
r_observed = S / (40 − m)
raw_gap = r_required − r_observed
raw_accel = r_required / r_observed − 1
```

Plus: regulation points remaining, OT (0/1), OT points, final total, contract result from the catalog
(the rules count all points including overtime), under = result `no`.

## 7. Scoring forecasts (fit on DEV only)

* A Straight line: remaining = m × r_observed.
* B Pregame prior: remaining = pregame total × w(m), w = DEV share of regulation points scored after the clock
  (empirical scoring curve), + E[OT points] from DEV.
* C H775: second-half regulation = F + 7.75, allocated uniformly over the 2H; remaining at clock m (m ≤ 20) =
  (F + 7.75) × m / 20 − 0 (2H points already scored are not re-added; forecast covers only the remaining
  interval). Variant C' replaces 7.75 by the DEV-estimated uplift; C'' allocates with the DEV 2H clock curve.
* D Possession model: per team, remaining possessions = m × pace_hat, pace_hat = shrinkage blend of observed
  possessions per minute (2H-to-date and game-to-date) and the pregame-implied pace; points per possession
  likewise blended between observed and pregame-implied efficiency; shrinkage weights fit on DEV.
  Late-game fouling and OT handled empirically: residual distribution of remaining points conditional on
  (|margin| bin, m bin) learned on DEV, plus DEV P(OT | |margin|, m) × E[OT points].
  Pregame-implied pace/efficiency: from the pregame total and spread (Kalshi ladder mid 15 min before tip) if
  team-level priors are not available in our stores.
* Possessions from plays: FGA − OREB + TO + 0.44 × FTA (team-attributed); fouls by team per half from foul
  plays; bonus 7th team foul (1-and-1), double bonus 10th (NCAA men's rules, fouls reset at the half).
* Outputs: `expected_reg_points`, `adjusted_gap = H − expected_reg_points − E[OT]`, `sd_remaining` (DEV
  residual SD by m bin), `z = adjusted_gap / sd`, `p_under` from the DEV empirical residual distribution.

## 8. Primary tests (EVAL, PRIMARY panel, one row per game)

* P1 (scoring): out-of-sample MAE / RMSE of remaining points for A, B, C, C', D; paired game-level bootstrap
  difference D − C.
* P2 (market increment): logistic regression `under ~ logit(market_p_under) + z` fit on DEV, scored on EVAL;
  report coefficient on z, EVAL log loss and Brier vs market-only (raw mid) and calibrated market-only
  (DEV Platt). Pass = EVAL log loss improvement with game-bootstrap 95% CI excluding 0.
* P3 (economic): rule U1 = buy the under at the primary strike when `z ≥ 1.0` (adjusted gap at least one
  forecast SD above zero) AND raw_accel ≥ 0.30. Hold to settlement. Report net ¢/contract after the actual fee
  formula (taker 0.07·P·(1−P), maker 0.0175·P·(1−P), per contract, rounded up to the cent per order), taker
  executable and maker PRICE_BENCHMARK separately, per contract and per game, with game bootstrap CI, and the
  share of bootstrap draws ≥ +1.25¢ net.
* Feature families (§4 of the brief) are tested on DEV with nested chronological folds and reported on EVAL as
  secondary; every pocket found on DEV is EXPLORATORY with its multiple-testing count stated.

## 9. Price path (secondary)

Targets +3¢, +5¢ on the NO price (exit at the executable NO bid, full size), horizons 4 and 8 game minutes,
loss barrier −10¢; first-passage probability, time to hit, loss on misses, fees both sides. Kept apart from
settlement EV.
