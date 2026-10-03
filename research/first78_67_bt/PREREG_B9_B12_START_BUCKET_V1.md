# PREREG: FIRST78_67 start-price filter B9–B12 (v1)

Frozen: 2026-10-02, before any prospective game. Status: `PRE-REGISTERED`. Live execution: **false**. This spec evaluates a candle-path hypothesis in shadow. It authorizes no orders and moves no funds. Nothing below may be changed after the first prospective game; a change is a new spec (v2) and resets the evidence.

## 1. Hypothesis

H1 (primary): FIRST78_67 entries whose contract started the game priced 40–60% (buckets B9–B12) have positive gross EV per contract.

H2 (secondary, descriptive): those entries earn more gross EV per contract than FIRST78_67 entries from all other start buckets.

Nothing else is tested. Lead size, volatility, and other start-price ranges are not hypotheses of this spec (see section 8).

## 2. Why this hypothesis (research evidence, 2025-26 tape)

Source: `research/first78_67_bt/report_ev_features_labeled.md`, `ev_features_trades.csv`. Gross EV: 78¢ entry, 67¢ stop, no fees, no slippage (win +22¢, stop −11¢, breakeven win rate 33.3%). Leads below 3 points excluded (14 trades). RESEARCH is game dates through 2026-01-31; OOS is 2026-02-01 onward.

| Set | Sample | n | Win % | EV ¢ | SD ¢ | SE ¢ |
|---|---|---|---|---|---|---|
| B9–B12 | Research | 164 | 51.2 | +5.90 | 16.55 | 1.29 |
| B9–B12 | OOS | 155 | 49.0 | +5.18 | 16.55 | 1.33 |
| B9–B12 | All | 319 | 50.2 | +5.55 | 16.53 | 0.93 |
| Other buckets | Research | 214 | 43.5 | +3.34 | 16.40 | 1.12 |
| Other buckets | OOS | 162 | 45.7 | +4.07 | 16.49 | 1.30 |
| Other buckets | All | 376 | 44.4 | +3.66 | 16.42 | 0.85 |
| All trades | All | 695 | 47.1 | +4.53 | 16.48 | 0.63 |

By window, B9–B12 EV (all sample): NBA Q2 +4.28¢ (n=108), NBA Q3 +5.50¢ (n=106), NCAAB 1H last 10 min +4.63¢ (n=57), NCAAB 2H first 10 min +9.62¢ (n=48).

Honest status of this evidence:
- The range was chosen after looking at the grid. It was not the research-only winner (research ranked B10, B7, B12, B6 first).
- A permutation test of the full filter search found research-optimal gains of this size in 30–55% of shuffled datasets. The best OOS filter family (start 45–60%, lead ≥ 9) had p = 0.16 across 577 filters.
- The difference between B9–B12 and the rest is +1.9¢ over all trades, which is not significant. The only claim this spec makes is that the range is worth confirming on fresh games.
- Observed-fill EV (entry at signal bid close, stop at the stop bar's close) for the whole unfiltered set (709 trades before the lead guard) was +0.9¢ per contract (t≈1.3). The 78/67 fixed-fill EV above is an upper-bound convention and is not a fill claim. Candle path is not a fill.

## 3. Strategy definition (frozen; identical to `nba-001-v1` shadow rules)

Universe, per game, per contract (YES market of each team, series `KXNBAGAME` and the NCAA men's basketball game series `KXNCAAMBGAME`):

- **Bar quality:** 1-minute candle with bid and ask closes present, bid ≤ ask, spread ≤ 10¢, and volume > 0 or an earlier quality bar of that contract. Source: `strategies/nba/src/bars.rs::is_quality`, ported in `backtest.py::quality`.
- **Entry signal:** contract-wise first quality bid close at or above 78¢ after an earlier quality close below 78¢. If the first quality close is already at or above 78¢, the contract is skipped (`UNPROVEN_FIRST`). The contract's first cross is terminal even if it falls outside the window.
- **Windows:** NBA period 2 or 3 (clock above 00:00); NCAAB first half with 10:00 or less remaining; NCAAB second half with 10:00 or more remaining (`H2_1`, remaining between 10:00 and 20:00).
- **Game state at signal:** the last play-by-play action with wall-clock at or before the signal candle's close. Games with no matched wall-clock play-by-play are excluded and counted. Actions stale by more than 600 seconds exclude the signal.
- **Top-out:** skip if the signal bid close or ask close is at or above 85¢.
- **One entry per game:** earliest eligible contract; ties broken by ticker. No re-entry.
- **Stop:** first later quality bid close at or below 67¢ (strictly after the entry minute).
- **Preseason games are excluded.**
- **Lead guard:** entry team's score lead at signal must be at least 3 points (research definition; excludes about 2% of entries).
- **Start price:** mid, (bid close + ask close) / 2 in cents, of the last quality 1-minute candle of the bought contract with end time at or before tip-off (tip-off = timestamp of the first play-by-play action). Bucket = ceil(start / 5), so B9–B12 means start in (40, 60]. A start of exactly 40 is B8; exactly 60 is B12. A trade with no pre-tip quality candle is excluded and counted.

## 4. The filter under test

Trade only entries whose start price is in B9–B12. Everything else in section 3 is unchanged. The unfiltered strategy (all start buckets) is tracked in parallel as the comparison for H2.

## 5. Evaluation convention

- **Primary EV (gross, fixed-fill):** STOP trade = −11.0¢ (−1R). Held to settlement = settlement value − 78¢ (+22.0¢ for a normal win). No fees, no slippage.
- **Secondary (observed-candle):** entry at signal bid close, stop at the stop bar's bid close, Kalshi quadratic fee 0.0175·p·(1−p) per matched contract with no settlement fee, no hedge. Reported for transparency; no pass/fail threshold.
- **Prospective period:** every game with scheduled start at or after 2026-10-03T00:00Z and through 2027-04-15, regular season and playoffs, after the filters above. Preseason excluded.
- **Data:** Kalshi 1-minute candlesticks and settlement; NBA live play-by-play (`timeActual`) and ESPN men's college basketball play-by-play (`wallclock`) from the same warehouse paths as the research.

## 6. Decision rules

Power facts (SD ≈ 16.5¢ per trade): about 62 B9–B12 trades give 80% power to detect a true +5.2¢ EV against zero (one-sided 5%). The research rate was about 320 B9–B12 trades per season. H2 needs about 930 trades per arm for 80% power at a +1.9¢ difference. One season has only about 320 and 380, so H2 has roughly 45% power and will often be inconclusive. That is accepted.

- **H1 (primary), analysed once, at end of period:** pass if the gross EV of B9–B12 trades is greater than 0 with one-sided t ≥ 1.645 and at least 150 B9–B12 trades. If fewer than 150 trades exist by 2027-04-15, the result is reported as `INSUFFICIENT_DATA`, not as pass or fail.
- **Futility look (the only interim look):** when the 150th B9–B12 trade has resolved, if gross EV is ≤ 0¢ the hypothesis is rejected early and shadow tracking of this filter stops. No early success is declared at any interim.
- **H2 (secondary, descriptive):** report B9–B12 minus other-bucket EV with a 90% confidence interval, and the same split by window. Success only if the 90% lower bound exceeds 0. Otherwise the filter is **unproven**, and any capital decision keeps the unfiltered strategy.
- **Fail-safe:** if the unfiltered strategy's gross EV is ≤ 0¢ at 300 trades, both hypotheses are void regardless of bucket results.
- **Window consistency is reported, not tested:** the four windows' B9–B12 EVs are listed with n. A window with n < 30 is labelled `UNDERPOWERED`.

## 7. What is frozen

| Item | Value |
|---|---|
| Entry / stop / top-out | 78¢ cross / 67¢ close / 85¢ ceiling |
| Windows | NBA Q2, Q3; NCAAB 1H last 10 min; NCAAB 2H first 10 min |
| Start-price bucket width | 5%, B9–B12 = start in (40, 60] |
| Lead guard | ≥ 3 points |
| Primary EV convention | +22¢ / −11¢, gross |
| Prospective start | games from 2026-10-03T00:00Z |
| Analysis end | 2027-04-15 |
| Test | H1 one-sided t ≥ 1.645, n ≥ 150; one futility look at n = 150 |

Code and data snapshot (sha256), all under `research/first78_67_bt/`:

| File | sha256 |
|---|---|
| `backtest.py` | `c0785ff7c3107a5816f885694138c025eb2e1578be87ed72b5092ab0b8458f1c` |
| `backtest_ncaab.py` | `1dcffe19b122eb27a000b76df60e437add0db0d7bbbbaa4935f5b6dec453069c` |
| `startbucket_combined.py` | `65024e1c13e2fb2664f96184c51ff639d0027052f0b70d0d6ca437115f1b5f20` |
| `ev_features.py` | `3faefa8a240ec623a58357dde5f5e3f2354927bc4366dc04520dc4271258dc6d` |
| `trades.csv` | `ffe2f58218445aa01ed1a6cb694bc276e68f8cacf01106bd1ac5d28a8381d456` |
| `trades_ncaab_all.csv` | `844ecb647e05c26b466f364da18643997cebb1b10003de2fd8109639df7db9aa` |
| `ev_features_trades.csv` | `c4975006857d01468331e460fecb434f86e3b35d8feafac3d436516df2f6f29e` |
| `report_ev_features_labeled.md` | `7ae0fd5decfe0ec22bec9ff4e4d99af7eb19631d0db6889dd8efaa38340b993d` |

## 8. Explicitly out of scope (not tested, not tuned)

- Lead-size filters and cutoffs. Research lead effects flipped sign between research and OOS.
- Volatility regimes and any price-volatility measure. Game-to-date price volatility had no signal after selection adjustment.
- The lead-change count (`G1`, `G2`). It was the only measure with a consistent direction (pooled rank correlation −0.094, permutation p = 0.011), but with 13 measures examined it is not significant. It is recorded as a candidate for a future spec, not part of this one.
- The hedge variant (opponent YES), which was economically equal to the stop.
- Position sizing, batching, funds routing, and live order submission.
- Any retuning of 78, 67, 85, window edges, bucket edges, or the lead guard.

## 9. Reporting template (filled at the end)

1. Counts: games seen, games with clock, contracts crossing, trades by window, exclusions by reason (no clock, no pre-tip candle, preseason, lead < 3, top-out).
2. B9–B12: n, win %, gross EV ¢ and R, SD, SE, t, one-sided p; same for the other buckets and for all trades.
3. Observed-candle EV with fees for the same sets.
4. By-window table with `UNDERPOWERED` flags.
5. H2 difference with 90% CI.
6. Decision per section 6.
7. Deviations from this spec, if any, with timestamps. A deviation voids the affected conclusion.

## 10. Known limitations

- Fixed-fill EV is a convention. The observed-candle check (stop bars close about 3–4¢ below 67¢ on average) cut EV from about +4.5¢ (fixed fills, gross) to about +0.9¢ (observed fills, with fees) per contract.
- The NCAAB universe is limited to games with matched wall-clock play-by-play (849 of 5,280 events in 2025-26). The reason some games have it was not documented. NCAAB Power-5 membership for 2026-27 is unverified (`research/vital/bots/nba-001/ncaab/P5_EVIDENCE.md`), so no conference restriction is applied.
- 2024-25 data cannot serve as out-of-sample (29 playoff games with candles, no wall-clock play-by-play).
- OOS in the research is a date holdout of the same season that selected the 78/67 policy, not a fresh season.
