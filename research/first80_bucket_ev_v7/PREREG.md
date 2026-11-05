# FIRST80 (live V7 rules) bucket / filter study — preregistration

- **Written:** 2026-11-05, before any outcome was computed (owner request after the 4–3 night of 2026-11-04).
- **Purpose:** find whether any observable at the signal splits the live NBA trade into buckets with a reliably different (positive) EV. Only a split that survives a multiple-testing-corrected test on last season *and* holds on this season would change the bot.
- **Prior evidence:** `research/first80_stops_lead/REPORT.md` (2026-10-12).
  - NBA 2025-26 hold ≈ −0.4¢ (through) / +0.4¢ (touch) per contract, 79–80% win.
  - Stops significantly lowered EV.
  - A lead ≥ 13 filter did nothing in the NBA.

## Data split (fixed)

**DEV:** NBA 2025-26 regular season, Kalshi trade tape plus ESPN/NBA play-by-play (the warehouse used by `research/first80_stops_lead`).

**HOLDOUT** (never used for selecting buckets, cut points or models):
- (a) NBA 2026-27, every game with tape in the warehouse, by the same engine;
- (b) the live bot's actual NBA FIRST80 trades from 2026-10-05 to 2026-11-04 (PORTFOLIO ledger, `owner=bot_1`, KXNBAGAME), outcome per contract.

## Strategy replicated: the live V7 rules (owner, not tuned here)

- **Signal:** the first in-window ask ≥ 80 for a team. On the tape this is the first taker BUY print ≥ 80 after that contract printed < 80.
  - The window is the Q1→Q2 break, Q2, halftime, Q3 and the Q3→Q4 break.
  - **Strict rule:** a print ≥ 80 by that team pregame (within the 24 h before tip) or in Q1 while the clock runs consumes the game. One signal per game.
  - A trigger ≥ 86 is dead.
  - The in-window spread rule (≤ 5¢) cannot be checked on a tape. Record that.
- **Entry:** maker bid at min(trigger − 1, cap), raised (never lowered) at later prints; cap 81, or 82 in NBA Q4. Dead at any print ≥ 86 before the fill; alive to game end.
  - Fill models: **through** (primary; a taker SELL strictly below our bid) and **touch** (a taker SELL at or below).
- **Exit:** the V6.2 stop, absolute. The first print ≤ 22 after the fill and before the game ends fires it. The trade sells as taker into the real taker-SELL prints from 2 s later (VWAP), with whatever cannot be sold held to settlement. Otherwise it settles at 100/0. A hold variant (no stop) is reported alongside.
- **Fees:** Kalshi quadratic, maker 0.0175 on entry, taker 0.07 on exit, settlement free.

**Outcome:** net ¢ per contract after fees, plus win = net > 0. EV is per filled trade; per-signal EV (unfilled = 0) is reported too. Breakeven win rate at the V7 economics is reported.

## Features: all measured at the signal instant t, information available at t only

| ID | Feature | Definition | Buckets |
|---|---|---|---|
| F1 | opening price | the signalled team's Kalshi price at tip-off (last print before the ESPN tip; if none in the last 30 min, the 1-min candle close) | <50, 50–65, 65–75, 75–80 |
| F2 | price change from open | trigger price − F1 (¢) | DEV tertiles |
| F3 | score margin | signalled team − opponent at t | DEV tertiles; also ≤0 / 1–9 / ≥10 |
| F4 | game time | seconds remaining in regulation at t | DEV tertiles; also by segment (Q1→Q2 break / Q2 / halftime / Q3 / Q3→Q4 break) |
| F5 | lead vs time | F3 / sqrt(minutes remaining + 1) | DEV tertiles |
| F6 | home/away | of the signalled team | home / away |
| F7 | total points scored | at t | DEV tertiles |
| F8 | pace | possessions per 48 min so far, both teams (FGA + 0.44·FTA − OREB + TOV from play-by-play); if a component is unavailable, points per minute | DEV tertiles |
| F9 | spread deviation | F3 − (expected margin at t), expected margin = −pregame spread (signalled team) × elapsed fraction of regulation; pregame spread/total from ESPN game summaries (pickcenter / odds), else missing | DEV tertiles |
| F10 | total deviation | F7 − pregame total × elapsed fraction | DEV tertiles |
| F11 | 3-point shooting | signalled team 3PM − opponent 3PM at t, and signalled team 3P% − opponent 3P% | DEV tertiles of each |
| F12 | rebounds | signalled team − opponent at t | DEV tertiles |
| F13 | price path speed | minutes from the signalled team's last print ≤ 70 to t | DEV tertiles |
| F14 | price volatility | std of 1-min price changes over the 10 min before t | DEV tertiles |
| F15 | pre-signal swing | max − min of the team's price over the 15 min before t | DEV tertiles |
| F16 | lead changes so far | count | 0–2 / 3–6 / ≥7 |

**Missing values** are their own bucket and never imputed. Every cut point is computed once on the DEV filled trades and frozen before any EV is looked at in DEV or HOLDOUT.

## Inference and decision rule (fixed)

1. **DEV scan.** For every feature × bucket: n, win rate, EV with a bootstrap 95% CI (10,000 resamples). Candidate filters:
   - "drop bucket b" for every bucket;
   - for ordered features, "keep only the top tertile" and "keep only the bottom tertile".
   - Statistic: Δ = EV(kept) − EV(all), with kept n ≥ 25% of all.
2. **Family-wise control** across all candidates of all features together. Permute the outcome over signals 2,000 times, recompute the max Δ each time, and adjusted p = the share of permuted maxima ≥ the observed Δ.
   - A candidate goes to validation only if adjusted p < 0.10, at most 3 candidates (the smallest adjusted p).
3. **Multivariate.** L2 logistic regression of win on F1–F16 (standardized; missing → indicator), with the C value chosen by 5-fold CV on DEV. It is then frozen and scored on HOLDOUT:
   - Brier score against the base rate;
   - the rule "trade only if p̂ ≥ breakeven win rate", EV of the trades kept against all trades.
4. **HOLDOUT validation.** A candidate is **RECOMMENDED** only if on the HOLDOUT the kept set's EV > 0, and kept EV > dropped EV with one-sided permutation p < 0.10, in both fill models.
   - Live trades (b) are reported separately as a direction check, because their sizing and rules changed during the season.
5. **Reporting.** If nothing passes, the report says plainly that no robust bucket was found.
   - All buckets and all numbers are published.
   - Anything tried after this file is labelled EXPLORATORY and cannot be adopted on its own.
