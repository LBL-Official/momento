# SPEC: the owner's deep-ITM NO rule, fill-calibrated backtest on all archived NCAAB games (frozen 2026-11-30 BEFORE any result was computed)
Research only: no orders; nothing in `momento-ncaab/auto_params.json`, the demo bot, `momento-nba`, `momento-replay` or the backfill session's folders is touched.

## The rule (owner's words, formalised)
* **Deeply ITM** = a strike `atm_offset >= 3` ladder steps above the ATM strike (ATM = the strike whose NO mid is nearest 50c, among valid strikes at the snapshot, frozen at entry). Also reported at `>= 2`, exactly 3 and `>= 4`.
* **NO best bid >= 59c** at the snapshot; spread <= 4c (the owner's 1-4c books; spread <= 10c and any spread are sensitivity). "Hit" = NO wins at settlement (final total including OT below the strike).
* **Entry signal ("spread difference and sigma of the scoring structure")**: model the remaining points as Normal(mu, sigma). mu = ridge regression (fixed lambda = 3 on standardised features, fitted per window on DEV games only) of final_total - S on: S, regulation minutes left, observed pace S/e, pregame total (DEV mean if missing), |margin| with hinges at 10 and 15, first-half score (2H windows). sigma = DEV residual sd for that window. P(under K) = Phi((K - S - mu)/sigma).
  The **market-implied total** I0 is the 50% crossing of the YES-mid curve (fresh two-sided strikes, spread <= 15c, >= 3 strikes). **Mispricing** D = I0 - (S + mu) in points and D/sigma in sigma units (market total above the model total = the over is overpriced = NO underpriced). Per-strike edge in cents = 100 x P_model(under K) - NO price.
  Normality is checked on DEV residuals per window (excess kurtosis, tail share beyond +-1.645 sigma, Shapiro-Wilk, QQ quantiles). If excess kurtosis > 1.0 or the 5% tail share is off by > 2 points the empirical standardised-residual CDF is reported as a second version; the primary stays the Normal (the owner's rule).
* **Signal threshold grid (pre-declared, 5 values)**: D/sigma >= none, 0, 0.25, 0.5, 0.75. Per-strike edge >= 0, 3, 6c is shown as sensitivity, not selection.

## Windows (clock-based, first scoreboard receipt, same rule archive and recorder)
1H12, 1H6 (1st-half clock <= 12:00 / 6:00), HALF, 2H16, 2H12, 2H8, 2H5, 2H3 (2nd-half clock). Pooled for the headline; per window in the report.

## Entry prices and fills (all assumptions labelled)
* Resting NO bid at the best bid b, b+1c and b+2c (variant exists only if price < ask), placed 1 s after the snapshot, live 300 s (also to the game end). Fills from trade prints only, receipt order: STRICT = a YES-taker print with NO price strictly below our price (our level was swept); OPTIMISTIC = at or below (we were first in the queue). Partial fills from cumulative print volume (100 contracts). Unfilled = 0. Maker fee 0.0175 p(1-p).
* MID (reference, not executable, maker fee) and ASK (taker, 0.07 p(1-p), ceil to the cent per 100). Held to settlement.
* The fill model is checked against the owner's own 39 NO-buy orders (`mytrades/orders_joined.json`) and reported where it matches or misses; the owner's games are development examples and are excluded from EVAL2.

## Samples
DEV = archive 11-03..11-17 (all fitting and the threshold choice). EVAL = archive 11-18..11-23 (scored once). EVAL2 = ladder-recorder complete games dated 11-26..11-30, excluding every game the owner traded. The owner's 20 totals markets are labelled development examples. Model code is parameter-free apart from the DEV fit, so it re-runs unchanged on a later out-of-time sample.
Threshold choice: among the five, the one with the highest DEV net EV at the ASK (unique-game mean) with >= 100 unique DEV games; if none is positive on DEV the answer is "no edge on DEV" and EVAL is still reported for all five without selection.

## Decision rule
EDGE SUPPORTED only if, on EVAL and EVAL2 pooled (unique games), the chosen signal version has net EV > 0 with a game-clustered 95% lower bound > 0 at the ASK or at the strict-fill bid+1 (unfilled = 0), AND the signal improves on the same deep-ITM entries without the signal (paired difference with lower bound > 0). A result that is positive only at the bid with assumed fills is reported as a fill artifact, not an edge. Win rate vs price and vs model probability, net cents at bid / +1 / +2 / mid / ask, unique-game counts and calibration by price bin and signal bucket are reported with game-clustered intervals.
