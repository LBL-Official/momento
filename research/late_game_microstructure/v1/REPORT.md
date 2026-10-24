# Late-game NBA order-book microstructure on Kalshi — v1

Research only. Submits nothing. No live rule, bot, collector or host was changed. `LIVE EXECUTION = FALSE`.
Data: the 2026-27 regular season as captured by the archive host's WebSocket collector, 2026-10-20 → 2026-10-24.
Written 2026-10-24. Code, configs and machine-readable results: this folder (see `README.md`).

## Answer

**Kalshi's NBA winner books do not reprice instantly, and the first part of a move does predict more of it.**
In the 23 development games, a rise of 3¢ or more within one second was followed by a further rise in the mid:

* about +0.8¢ over 5 s in Q1–Q3;
* +2.2¢ in the last 5 minutes;
* +4.4¢ in the last 60 s.

Matched quiet moments in the same game and regime show about 0. The continuation also replicated on the five locked
out-of-sample games: +0.74¢ in Q1–Q3 and +0.97¢ in the last 5 minutes, with CIs above zero.

**It is not free EV, and on this data it is not positive EV.**

* **The cost hurdle.** A taker round trip costs about the 1¢ spread plus two Kalshi fees: ≈3.5¢ at 50¢, ≈1.3¢ at
  90¢. The continuation is smaller than that almost everywhere.
* **Every shock family loses taker-to-taker** in development: −1.5 to −3.8¢ per contract.
* **Your specific hypothesis did not hold.** That hypothesis is: an underdog below 50¢ spikes up in the final
  seconds of a close game, and the spike keeps going. It failed in both samples:
  * As pre-registered (P1): −1.9¢ in development (34 trades) and −1.6¢ out of sample (11).
  * In cents (≥3¢ in 1 s): −3.6¢ in development and −3.3¢ out of sample.
  * In development, late underdog spikes partly reverse.
* **The one positive development pocket failed out of sample.** The pocket was the favorite (≥50¢) extending
  in the last 60 s: +2.3¢ on 13 trades in 7 games. Out of sample it made −2.4¢ on 11 trades in 2 games.

**The sample cannot support confirmatory claims.** All 28 regular-season games have exact full-depth books.
However, only 8 of 23 development games and 3 of 5 out-of-sample games had a contested book in their last two
minutes. Detecting a 1¢ edge would take about 680 games; a 2¢ edge about 170.

**Nothing here is a strategy to trade.** The predictability findings are real and replicate. The trading findings
are preliminary and negative.

---

## 1. Data coverage audit

### What exists

| Layer | Content | Verified |
|---|---|---|
| Raw tape `tape/kalshi/` (archive host → S3 every 15 min) | Verbatim Kalshi WebSocket frames (`orderbook_snapshot`, `orderbook_delta`, `trade`, `ticker`, lifecycle) plus control and quality records. Every NBA market of every game (≈4,700 markets). | 621 segments, 28.1 GB, 650.5 M records, 2026-10-20 06:01Z → 2026-10-24 05:15Z |
| Book | Full aggregated depth per price level, both sides, both winner markets. Integer prices ($0.0001) and quantities. | 28.87 M deltas applied, 138 snapshots, 1.477 M public trades on the 56 winner markets |
| Timestamps | Host receive time (chrony / Amazon Time Sync, µs RMS) and the exchange `ts_ms` on every delta and trade | Exchange → host lag: p50 11.3–13.7 ms, p99 15.6–21.4 ms per game |
| Sequence integrity | Per-channel `seq`, checked on the full stream (not only the kept markets) | **0 gaps / duplicates / reorders** on the order-book and trade channels; 0 record-index holes; 0 dropped frames |
| Reconnects | Collector start 2026-10-20 06:03Z; one reconnect 2026-10-22 08:05Z | Both outside game windows; books re-snapshotted within ~1 s |
| Snapshot mismatches | 56, all when the exchange cleared a settled market's book 31–248 s after the final buzzer | None inside a game |
| Game feed `tape/nba/` | League play-by-play and box score polled by the host, on the same clock | Labels from `timeActual` (ex post) |
| REST samples `tape/rest/` | Periodic REST book samples | Not used (the WebSocket book is exact) |
| Normalized Parquet `normalized/` | Host normalizer output | **Stalled ~2.6 days behind** (stops 2026-10-21 14:02Z), so this study replayed the raw tape itself |

**Replay check.** The study's replay (`lgm/book.py`, filtered to the winner markets) was compared with the archive's
canonical replay on two live hours, 2026-10-20 20Z and 2026-10-21 03Z. They agree on **485,543 / 485,543**
top-of-book rows (price and size, both sides).

**Eligible games: 28 of 28 regular-season games** (`artifacts/coverage_audit.csv`). Each has two winner books that are
one exact generation from the 4th quarter to the final buzzer. Every game ended in regulation.

### Limitations

* **No individual orders, no queue position, no hidden size.** Kalshi publishes aggregated levels.
  * Fills against resting liquidity are inferred from prints.
  * Any maker fill is an estimate, labelled as one.
* **The game-state feed is slow and gappy.**
  * The host polls league play-by-play every ~1 s nominally, but every game has 4th-quarter poll gaps over 5 s
    (up to 526 s).
  * First-seen lag of a made basket is a 9–60 s median per game.
  * So game state (clock, score, possession) is labelled ex post from the league's `timeActual` stamps, which are
    accurate to about 1–2 s and are sometimes re-stamped.
  * A live version would need a real-time clock source (e.g. Kalshi `live_data` or a licensed feed). With the
    archive's own first-seen clock, the late-game regimes are misdated by tens of seconds.
* **Late games are rarely contested.** The book is two-sided and contested (mid 5–95¢) during only:

  | Segment | Share of time |
  |---|---|
  | Q1–Q3 | ≈93% |
  | Q4 >5 min left | 63% |
  | Q4 2–5 min left | 50% |
  | Last 30 s | 13% |

  `fig8_late_game_book_state.png`.
* **Granularity is enough for sub-second work.** Books update every few ms. The study uses a 100 ms as-of grid
  for signals and exact as-of book lookups for every execution price.
* **Scope.** No preseason, no prior season, no synthetic books (per brief). Spread and total ladders of the same
  games are on the tape (≈7× the winner-market volume) but were not used.

### The locked split

The rule was written before any price, return or trade outcome was examined: `config/split_rule_v1.md`, plus two
amendments made on data structure only (A1, A2). The split file `config/split_v1.json` (sha256 `9a2f91cf…`) was
locked 2026-10-24 05:26Z.

* **OOS:** the five latest-tipping eligible games — MEM@GSW, POR@SAC, LAC@LAL, HOU@SAS, DET@MIA.
* **Excluded from OOS:** NOP@UTA (2026-10-24 01:30Z). Your request arrived minutes after its 120-119 finish and
  cites watching Jazz games, so it plausibly generated the hypothesis. It stays in development flagged
  `hypothesis_source` and is reported with and without.
* **Development:** the other 23 games.
* Development scripts cannot load OOS games (`lgm.data._check`). OOS ran once, after
  `config/frozen_specs_v1.json` (sha256 `ee139686…`, 05:43:48Z).

**Disclosure.** Final scores of all 28 games were visible in the coverage audit before the split was locked. No price
path or trading outcome of an OOS game was seen before freezing.

---

## 2. Microstructure findings (development games unless marked)

Prices are the **composite** book of the team's win exposure. That exposure can be bought as its own YES or as the
opponent's NO, so the best ask is the cheaper of the two routes and the best bid the better exit. The two books
are not linked by the exchange. Cents equal probability points.

### 2.1 Repricing is fast, but not instant (Hypothesis E) — `fig1_repricing_profile.png`

Share of the [−10 s, +30 s] mid move completed, aligned on the league's logged time of a made field goal
(`artifacts/repricing_profile.csv`):

| Regime | n | 30 s move | at 0 s | +1 s | +2 s | +3 s | +5 s |
|---|---|---|---|---|---|---|---|
| Q1–Q3 | 1,315 | 2.7¢ | 31% | 51% | 69% | 79% | 86% |
| Q4, >5 min left | 178 | 4.7¢ | 50% | 68% | 88% | 95% | 96% |
| Q4, 1–5 min left | 67 | 6.4¢ | 70% | 94% | **116%** | 116% | 115% |

* **Speed.** The market absorbs a basket over roughly 1–5 s, and faster late in games.
* **Overshoot.** With 1–5 minutes left it overshoots by ~16% at +2 s and gives most of it back within 20 s.
* **Last 60 s.** Only 4 field goals and 8 free throws in development, too few to profile.

### 2.2 Shock continuation (Hypothesis A) — `fig2`, `fig9`, `fig6`

Continuation is measured as the mean 5 s change in the rising team's mid after the first observable phase of a move.
Trigger: the first 100 ms grid time the condition holds after 10 s without it.

| Shock ≥ 3¢ within 1 s | n (games) | 5 s mid continuation | Excess vs matched no-shock controls | 5 s taker round trip after fees |
|---|---|---|---|---|
| Q1–Q3 | 368 (21) | +0.77¢ | **+0.81¢ [0.61, 1.00]** | −3.39¢ [−3.6, −3.2] |
| Q4 >5 min | 215 | +1.22¢ | — | −2.63¢ |
| last 5 min | 177 (11) | +2.22¢ | **+2.42¢ [1.71, 3.38]** | −1.87¢ [−2.5, −0.8] |
| last 2 min | 69 (8) | +2.61¢ | **+2.90¢ [1.40, 5.53]** | −1.05¢ |
| last 60 s | 24 (8) | +4.37¢ | **+4.45¢ [2.05, 7.25]** | +1.69¢ [−0.7, 4.8] |
| **OOS Q1–Q3** | 110 (5) | +0.70¢ | **+0.74¢ [0.69, 0.84]** | −3.6¢ |
| **OOS last 5 min** | 48 (3) | +0.85¢ | **+0.97¢ [0.24, 1.32]** | −3.3¢ |

Brackets are 95% game-clustered bootstrap CIs.

* **Breadth.** Across 81 shock definitions (absolute cents, relative %, log-odds, volatility-normalized,
  time-left-normalized, acceleration) × 56 regime cells, **9,899 of 15,745 predictability cells are positive at FDR
  q < 0.10, and none is significantly negative** (`artifacts/fam_a_grid.csv`).
* **The cents–percentage-point–relative distinction matters.** On a $1 binary, cents equal percentage points. The
  relative definition ("8% of the current price") is dominated by one-tick moves at 1–5¢ (1.5→2¢ is +33%). Those
  moves carry no continuation, which is why the literal P1 shows 0.0¢.
* **Unconditional momentum** (`artifacts/momentum_slopes.csv`). The slope of the next 5 s mid change on the last
  1 s change is 0.24 in Q1–Q3 and **0.56 [0.21, 0.80] in the last 60 s**. With 2–5 minutes left, 5→10 s turns
  mildly mean-reverting (−0.10).

### 2.3 Order-book pressure (Hypothesis B) — `fig5_touch_imbalance.png`

OLS of the forward mid change on standardized book features, with past price changes controlled and game-clustered
errors (`artifacts/fam_b_regressions.csv`). Q1–Q3, 2 s horizon, ¢ per standard deviation:

| Feature | Coefficient | t |
|---|---|---|
| Touch-queue imbalance | +0.073 | 10.3 |
| Bid build-up | +0.051 | 14.2 |
| Ask-depth depletion | −0.046 | −10.2 |
| Signed taker flow | +0.012 | 5.8 |
| OFI | +0.015 | 6.0 |
| Past 1 s change | +0.033 | 12.0 |

* **Book features beat price momentum.** They lift R² from 1.6% (past changes only) to 7.4%. The book carries more
  short-horizon information than the price path, independently of it.
* **Late game.** The touch-imbalance coefficient grows to +0.19¢/sd in the last 2 minutes (t = 4.6).
* **Out of sample** the touch-imbalance effect replicated: +0.081¢/sd, t = 9.1.
* **Too small to trade.** Decile to decile the effect spans about ±0.3¢, against a 1¢ spread plus fees.

### 2.4 Joint conditions (Hypothesis C) — `artifacts/fam_ce_splits.csv`

Within last-5-minute shocks (≥3¢ / 1 s):

| Condition | 5 s mid continuation | 5 s taker P&L |
|---|---|---|
| Thin ask (3¢ depth below median) | +3.0¢ | −2.1¢ |
| Thick ask | +1.5¢ | −1.6¢ |
| Taker flow positive | +2.5¢ | — |
| Taker flow ≤ 0 | +1.1¢ | — |
| All three: flow > 0, touch imbalance > 0, thin ask | +3.3¢ | **−2.0¢** |

Q1–Q3 shows the same ordering: +1.35¢ for the joint condition versus +0.33¢ for a thick ask. Joint confirmation
doubles the continuation and still does not pay.

### 2.5 Regimes (Hypothesis D)

* **Clock.** Continuation grows monotonically toward the end of the game (table 2.2).
* **The decisive split is who is rising.** Last 60 s, shocks ≥ 2¢ / 1 s:

  | Rising team | n (games) | 5 s mid continuation | 5 s taker P&L |
  |---|---|---|---|
  | Favorite (≥50¢) | 19 (8) | +4.2¢ | +2.4¢ |
  | Underdog (<50¢) | 15 (6) | −0.1¢ | −3.0¢ |

  Without NOP@UTA, the underdog's 5 s mid change is −1.5¢, a partial reversal.
* **Closeness.** A margin ≤ 6 filter changes almost nothing, because contested late books are close games by
  construction.
* **Possession, timeouts and free throws.** They could not be studied with power, because only a few dozen
  late-game shocks exist.

### 2.6 Delayed discovery versus new events (Hypothesis E)

Each shock was tagged with league events (`artifacts/fam_ce_splits.csv`):

| Last-5-minute shocks | 5 s mid continuation | 95% CI |
|---|---|---|
| A new basket in the forward window | +3.6¢ | — |
| **No new basket in the forward window** | **+2.0¢** | [1.3, 2.8] |
| Already explained by a logged basket, steal, turnover or rebound | +3.1¢ | — |
| No logged cause | +1.6¢ | — |

The continuation is not only new information arriving. Part of it is predictable from what the price already showed.

**Artefact checks:**

* **Cross-book lead-lag.** The two winner books' mids are synchronized within one 100 ms step. The
  cross-correlation peaks at lag 0 (0.39) and is symmetric at ±1 step (0.08 / 0.10), so one stale book does not
  create apparent momentum (`artifacts/cross_book_leadlag.csv`).
* **Receive lag.** Exchange-to-host lag is ~13 ms. Clock skew cannot produce multi-second effects.

### 2.7 Exhaustion and reversal (Hypothesis F)

| Shock size | 1–2 s continuation | 30 s continuation |
|---|---|---|
| 2–5¢ | about +1¢ | holds |
| ≥ 8¢ | +1.6 to +1.8¢ | +0.1 to +0.3¢ |
| ≥ 12¢ (n = 11) | +0.5 to +1.0¢ | +0.5¢ |

* **The biggest jumps exhaust.** In the last minute, underdog spikes are the ones that fade.
* **The classifier found nothing.** A leave-one-game-out follow / fade / ignore model on 1,729 shocks
  (`artifacts/fam5_classifier_logo.csv`) does not rank P&L: every predicted-probability quintile averages about −3¢,
  and no threshold gives a positive subset.

### 2.8 Liquidity around shocks — `fig10_event_aligned_depth_flow.png`

* **Depth.** Over the 5 s before a late-game shock, depth within 3¢ falls about 70–80% on both sides. Market makers
  pull quotes, so this is not ask depletion alone. Depth refills over the next 10–30 s.
* **Flow.** Signed taker buying is concentrated in the shock itself. It is followed by net selling, the
  continuation buyers meeting refilled offers.

---

## 3. Algorithm comparison (taker entry 250 ms after the signal, size 1, Kalshi fees)

| Family | Rule | Dev signals (games) | Dev net ¢/contract [95% CI] | OOS signals (games) | OOS net ¢ [95% CI] | Execution feasibility |
|---|---|---|---|---|---|---|
| P1 owner literal (pre-registered) | rel ≥ 8% in ≤ 2 s; dog < 50¢; ≤ 60 s left; margin ≤ 6; exit 5 s | 34 (9) | −1.91 [−2.74, −1.19] | 11 (4) | −1.56 [−2.20, −0.61] | fills fine; no edge |
| 1 Momentum breakout | ≥ 3¢ / 1 s, whole game, exit 5 s | 760 (21) | −2.87 [−3.11, −2.64] | 210 (5) | −3.33 [−3.47, −2.58] | cost > continuation |
| 2 Order-flow confirmation | + taker flow > 0, last 5 min | 148 (11) | −1.68 | — | — | cost > continuation |
| 3 Liquidity vacuum | + thin ask, last 5 min | 88 (9) | −2.12 | — | — | cost > continuation |
| 2+3 joint (frozen S4) | flow > 0 & imbalance > 0 & ask depth (3¢) < 3,192, last 5 min | 54 (9) | −2.16 [−3.14, −1.26] | 20 (3) | −2.95 [−3.34, −1.70] | cost > continuation |
| 4 State: owner idea in cents (S1) | ≥ 3¢ / 1 s; dog < 50¢; ≤ 60 s left | 10 (4) | −3.62 [−6.34, −1.33] | 8 (2) | −3.31 [−3.48, −3.04] | spikes fade |
| 4 State: late favorite extension (S2) | ≥ 3¢ / 0.5 s; fav ≥ 50¢; ≤ 60 s left; exit 10 s | 13 (7) | **+2.34 [0.36, 3.67]** | 11 (2) | **−2.44 [−3.86, −1.26]** | **failed OOS** |
| 5 Adaptive follow/fade/ignore | LOGO logistic on 18 features | 44 at τ = 0.2 | −3.52 [−4.16, −3.14] | not frozen | — | no ranking power |
| 6 Twin-book arbitrage (new) | Composite crossed: buy both legs | 2,593 crossed episodes | $113 at 0 ms; **$7.70 at 50 ms; $0.74 at 100 ms; ~$0 at 250 ms** (23 games, ≤ 100 contracts) | — | — | needs < 50 ms and two simultaneous fills |
| 7 Maker entry (new) | P1 / S2 entering as a bid at the touch, queue-back fill model | P1: 21 of 34 fill, −1.46; S2: 7–8 of 13 fill, +3.1 | — | not frozen | — | fill estimate only |
| Hold to settlement | Buy after the shock and hold | — | no excess over matched controls in any regime | — | — | outcome noise |

The "Dev net" column for family 6 is net dollars across the 23 dev games (at most 100 contracts per episode), not
cents per contract.

* **Over-search.** Only 30 of 22,254 taker round-trip cells were positive at FDR q < 0.10, all of them favorites in
  the last 1–2 minutes. That is the region S2 came from, and it failed OOS.
* **Hold-to-settlement winners are game outcomes.** Those cells (+15¢ for late favorites) are equally positive at
  matched quiet times. They say these favorites won, not that shocks were mispriced.

---

## 4. Visualizations (`artifacts/figures/`)

| File | Shows |
|---|---|
| `fig1_repricing_profile.png` | Share of the price move completed around made baskets, by regime |
| `fig2_shock_continuation.png` | Mean forward mid change after ≥ 3¢ / 1 s shocks vs horizon, development and OOS, with no-shock controls |
| `fig3_mid_vs_executable.png` | Mid continuation vs taker round trip after fees, by regime, development CIs and OOS means |
| `fig4_latency_sensitivity.png` | Net P&L vs latency for S2 and the breakout benchmark, development and OOS |
| `fig5_touch_imbalance.png` | Forward 2 s mid change by touch-queue imbalance decile |
| `fig6_forward_distributions.png` | Distribution of 5 s mid changes and 5 s taker P&L after shocks |
| `fig7_examples.png` | One development winner and one OOS loser of S2: bid/ask path, entry and exit, depth |
| `fig8_late_game_book_state.png` | How often the book is still contested, and touch depth, by game-clock segment |
| `fig9_continuation_probability.png` | Probability the mid is higher / lower after a shock, by horizon and regime |
| `fig10_event_aligned_depth_flow.png` | Bid/ask depth and signed taker flow around late-game shocks |

---

## 5. Five-game OOS report

* **Frozen.** `config/frozen_specs_v1.json`, sha256 `ee139686ee2123679e086590a8b29bccfcdea0d139a01348a5fcadd4bbae2317`,
  2026-10-24 05:43:48Z.
* **Run once:** `python -m lgm.oos`.
* **Pre-check.** The identical pipeline run on development first reproduced every development number
  (`artifacts/devcheck_*`).
* **Ledger.** Every OOS trade, losses and failures included, is in `artifacts/oos_trades.csv` (271 rows: all
  frozen strategies, S2 at both sizes).

| Strategy | Trades | Games | Net ¢/contract [95% CI] | Win rate | Gross | Fees | Total ¢ | Max drawdown | Latency 0 / 100 / 500 / 1000 ms |
|---|---|---|---|---|---|---|---|---|---|
| S0 P1 owner literal | 11 | 4 | −1.56 [−2.20, −0.61] | 18% | +0.27 | 1.83 | −17.1 | 17.7 | −1.36 / −1.70 / −1.58 / −1.85 |
| S1 owner in cents | 8 | 2 | −3.31 [−3.48, −3.04] | 25% | −0.62 | 2.69 | −26.5 | 26.7 | −3.03 / −3.33 / −3.59 / −3.98 |
| S2 late favorite extension | 11 | 2 | −2.44 [−3.86, −1.26] | 27% | +0.04 | 2.49 | −26.9 | 26.8 | −2.08 / −3.35 / −2.96 / −4.46 |
| S2 at 25 contracts | 11 | 2 | −2.84 [−3.95, −1.92] | 27% | −0.36 | 2.48 | −31.2/contract | — | — |
| S3 breakout, whole game | 210 | 5 | −3.33 [−3.47, −2.58] | 7% | −0.38 | 2.95 | −698.2 | 697.7 | −2.89 / −3.14 / −3.48 / −3.62 |
| S4 flow-confirmed, last 5 min | 20 | 3 | −2.95 [−3.34, −1.70] | 20% | −0.19 | 2.75 | −58.9 | 56.6 | −2.37 / −3.02 / −2.96 / −3.35 |

No entries were missed. Two S0 / S1 exits found no bid and were held to settlement, as the frozen rules require.

**Predicted vs realized:**

| Measure | Dev (predicted) | OOS (realized) |
|---|---|---|
| S2 5 s mid continuation | +5.65¢ | +0.60¢ |
| S2 win rate | 85% | 27% |
| P1 5 s mid continuation | +0.05¢ | +1.77¢ (11 trades) |
| P1 net | −1.9¢ | −1.6¢ |
| Underdog late spikes (T3) | −0.07¢ | +1.5¢ [0.0, 2.4] (n = 10, 3 games) |

* **S2.** The development estimate was mostly selection noise.
* **P1.** Its mid moved slightly up out of sample but still lost after costs.
* **T3.** The OOS sign is opposite to development: the late underdog effect is not stable either way.

**Statistical claims:**

| Claim | Dev | OOS | Status |
|---|---|---|---|
| T1 shock continuation vs controls | Q1–Q3 +0.81¢; last 5 min +2.42¢ | +0.74¢ [0.69, 0.84]; +0.97¢ [0.24, 1.32] | **replicated** |
| T2 touch-imbalance coefficient (Q1–Q3, 2 s) | +0.073 (t = 10.3) | +0.081 (t = 9.1) | **replicated** |

**Independent opportunities.** All OOS late-game signals came from two games, HOU@SAS (110-114) and MEM@GSW (95-89).
DET@MIA and LAC@LAL had no contested last two minutes, and POR@SAC had 38 s.

**Verdict.** The holdout is too small to confirm anything positive. It is enough to reject the one candidate that
looked positive.

---

## 6. Candidate specifications

No algorithm shows credible positive expected value. S2 is recorded as a **failed** specification, so a
prospective test can reuse it exactly rather than re-tune it:

```
S2_late_fav_extension (FAILED OOS; not for live use)
  universe : KXNBAGAME pair, composite book (team YES  or  opponent NO), game clock from a real-time source
  each 100 ms, for each team X:
    p0  = composite mid of X 2 s ago
    d   = composite mid of X now - 0.5 s ago
    if period >= 4 and seconds_left_in_period <= 60 and p0 >= 50 and spread(X) <= 5c and d >= 3c
       and no trigger for X in the previous 10 s:
         at t + 250 ms buy 1 contract of X at the composite ask (taker)
         at entry + 10 s sell at the composite bid (taker); if the game has ended, hold to settlement
  dev: +2.34c (13 trades, 7 games); OOS: -2.44c (11 trades, 2 games)
```

---

## 7. Reproducible artifacts

* **Code.** `lgm/`:
  * tape scan and filter: `tapefast`, `extract`
  * replay: `book`
  * feeds: `feeds_extract`
  * split and guards: `split`, `data`
  * grid and panel: `grid`, `panel`
  * event study: `events`, `study`
  * hypothesis families: `fam_a`, `fam_b`, `fam_e`, `fam_f`, `extras`
  * execution: `strategies`
  * selection and OOS: `select`, `oos`
  * output: `figures`, `manifest`
  * full rerun: `run_all`
* **Configs.** `config/split_rule_v1.md`, `split_v1.json`, `primary_hypothesis_v1.json`, `frozen_specs_v1.json`,
  each with a `.sha256`.
* **Data manifest.** `artifacts/dataset_manifest.json`: every tape segment used, with bytes, record range and wall
  range, plus the SHA-256 of each derived table.
* **Results.** Every CSV in `artifacts/` is listed in `README.md`.

## 8. Next research priorities

1. **Sample size.** About 170 games are needed to see a 2¢ edge and about 680 for 1¢ (80% power, game-clustered,
   0.57 late-favorite signals per game). The archive keeps capturing every game, so re-run nightly. Treat S2, P1
   and T3 as pre-registered prospective tests on games after 2026-10-24, with no re-tuning.
2. **A real-time game clock.**
   * Every late-game regime here is labelled ex post. The archive's poller sees baskets 9–60 s late, which is
     useless at a 60 s horizon.
   * Next step: measure Kalshi `live_data` (or a licensed feed) latency against the book on the same host clock.
   * Prior Momento work found the book half-repriced 4 s after `timeActual`. A sub-2 s feed is the only route
     shown to beat it (`research/swisstony_forensics/reports/kalshi_score_reaction_book_test.md`).
3. **Maker execution.** It is the only way to avoid the taker hurdle.
   * Queue position and fill probability cannot be inferred from aggregated depth.
   * Any real validation needs owner-approved tiny live orders, out of scope here.
   * Meanwhile, bracket fills from prints (conservative / central / optimistic).
4. **Order round-trip latency** from us-east-1 to the Kalshi matching engine. The edge decays between 100 and
   500 ms, so the true number decides whether any late signal is reachable.
5. **Cross-market lead-lag** (new family G). Spread and total ladders of the same game are already on the tape.
   Test whether near-the-money spread markets reprice before the winner market.
6. **Infrastructure for the INGESTION owner.**
   * The host normalizer is ~2.6 days behind at ~930 rec/s against a live slate of ~10k frames/s.
   * The archive disk has 15.5 GB free of 53.6 GB.
