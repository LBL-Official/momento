# PRIMARY test (revised), frozen 2026-11-25 before any holdout outcome exists

**Question.** At the first observable state around 16:00 of the second half, does knowing **why** scoring is slow
(few possessions vs low efficiency, measured against an independent team prior) improve the under forecast
beyond the contemporaneous market price?

This supersedes the media-timeout test as the **primary** test. `PROTOCOL_MTO.md` stays frozen and becomes
secondary.

## Definitions

| Item | Frozen choice |
|---|---|
| State | First scoreboard receipt (`first_seen_ns`) with period 2, in progress, clock ≤ 16:00. Accepted only if that clock is ≥ 15:00 (60 s tolerance); otherwise `CLOCK_GAP`, counted, not replaced. |
| Strikes | Every `KXNCAAMBTOTAL` strike quoted at that instant: both sides, spread ≤ 10¢, quote age ≤ 60 s. |
| Strike selection | The strike whose market P(under) = 1 − mid is closest to 0.50; tie → lower strike. One per game. |
| Received possessions | Per team, from plays with `first_seen_ns` ≤ state time: (FGA − OREB + TO + 0.44·FTA) summed over both teams / 2. |
| Tempo prior (independent of the price) | 2025-26 ESPN team box scores (`ncaab-public-dev/dev-export/team_game.parquet`), teams with ≥ 8 games. Expected possessions per team for the game = tempo_A · tempo_B / league tempo; by the clock = that × elapsed/40. |
| Efficiency prior | Expected PPP = (off_A·def_B + off_B·def_A) / (2 · league PPP), same data. |
| Features | `pace_dev_recv` = ln(received possessions / tempo-expected by the clock); `ppp_dev_recv` = score / (2 · received possessions) − expected PPP. Games without priors for both teams are excluded and counted. |
| Market-only comparators | (a) raw mid; (b) calibrated market: logistic under ~ logit(P_mkt), fit on Nov 2–23. |
| Challenger | Logistic under ~ logit(P_mkt) + pace_dev_recv + ppp_dev_recv, fit on Nov 2–23. Coefficients frozen in `frozen_primary16.json`. |
| Settlement | Contract result from the archive catalog (all points including OT; under = result `no`). |

## Primary metric

On the holdout, compute log loss of the challenger minus the calibrated market, per game, with a game bootstrap
95% CI. **Pass:** the upper bound is < 0. Brier and the raw-mid comparison are also reported.

## Economics (secondary, reported separately)

The rule buys the under at the selected strike if P_challenger − NO bid − maker fee ≥ 0.03. Three lines are
reported, never merged:

1. **Hypothetical bid-fill benchmark:** every resting NO bid fills at the state price.
2. **Executable taker:** NO ask (= 1 − YES bid) at the first quote ≥ state time + 2 s, taker fee 0.07·P·(1−P).
3. **Executable maker:** 100 contracts at the NO bid, filled only by YES-taker prints that trade through the level
   within 300 s. Unfilled = 0. Reported per filled contract and per eligible game.

## Holdout, used once

- Games scheduled 2026-11-25 onward.
- The daily job only **counts** usable holdout games (no outcome column is read). It scores the holdout **once**,
  the first morning either ≥ 300 usable games exist or the date is 2026-12-20 or later (with ≥ 100 games).
- The scorer writes `PRIMARY16_SCORED.lock` and refuses to run twice.
- The media-timeout secondary is scored at the same moment, also once.

**Archive cutoff for development:** S3 normalized tables through `ticker_updates/date=2026-11-24/hour=19`.
Development uses schedule dates 2026-11-02 … 2026-11-23. Nov 24 is the motivating replay only.

Development evidence that motivated this design (exploratory, `../persistence/AUDIT.md`):
- Slow possessions persist: 64% of the log pace deviation carries forward. Low PPP partly persists too (43%).
- The market already prices both: per SD of pace the under-vs-market excess is +0.008, with a CI that includes 0.
- The expectation going in is therefore **no improvement**. The holdout decides.

## Amendment A1 (2026-11-25, before any holdout outcome: no lock, no holdout score file, the only daily run scored nothing)

Reason: `RECONCILE.md` showed the frozen economics edge (P − NO bid − fee) is mostly half the bid-ask spread (dev:
4.0¢ of a 4.4¢ edge). The frozen line stays exactly as written. Two **secondary** economics lines are added, using
the same frozen coefficients, strike (nearest 50%) and 3¢ threshold.

- **M1 maker:** trade when P_challenger − market mid − maker fee ≥ 0.03. Rest a NO buy at the NO bid. Reported with
  the separate-figure readout: eligible games, signals, orders filled, contracts filled, net ¢ per filled contract,
  net ¢ per intended contract; 100 and 800 contracts; strict and optimistic print fills; bid-fill benchmark.
- **M2 taker:** trade when P_challenger − NO ask (first quote ≥ state + 2 s) − taker fee ≥ 0.03. Buy at that ask.
  Report net ¢ per contract with a game bootstrap CI. Depth is not checked.

Dev preview (counts only): M1 0 signals, M2 2 signals of 805 games. The challenger's disagreement with the mid never
exceeds 3.2¢ (95th percentile 1.3¢). An empty or near-empty result on the holdout is the expected outcome and will be
reported as such. The threshold is not lowered.
