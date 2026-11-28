# NCAAB pace-gap reversion at halftime and the first 1H media timeout (written 2026-11-28 BEFORE any outcome was computed)

Origin: the owner's two discretionary trades, read from the production account (fills only, GET): Villanova at Kansas 2026-11-27, 972 NO on the 134 line bought at 0.52 as maker around halftime, sold at 0.75 (maker) about 6 game minutes into the 2nd half, +$220 net of fees; UCSB at Lehigh 2026-11-27/28, 2,200 NO on the 138 line at 0.74-0.75 (not yet closed when read). Both games are in-sample inspiration and are excluded from every test. Production data stops at 2026-11-23 in the study panel; nothing after it is used.

**"Pace gap"** (the desk's Gap): g = [(I - S) / left] / [S / e] - 1, I = market-implied final total (the 50% crossing of the YES-mid curve over fresh, two-sided strikes with spread <= 15c, age <= 60 s), S = score, e = elapsed regulation minutes, left = 40 - e. At halftime e = left = 20, so g = (I - S)/S - 1: the market's implied 2H points per minute relative to the 1H rate. Kansas: S = 52, I about 134.5, g about +59%.

**Decision instants (our receipt, no lookahead).** HT: first scoreboard receipt with STATUS_HALFTIME. TO1: first receipt of an "Official TV Timeout" play in period 1 (score/clock = latest scoreboard row at or before it). TO2: same for period 2 (used for exits only).

## Part A: descriptive questions (no model, no tuning)
1. Distribution of g at HT and TO1 (percentiles; share >= +50%, >= +30%, <= 0).
2. Reversion for windows with g0 >= +50%: wall-clock seconds and game minutes until g <= +25% ("halved" definition fixed here), censored at e >= 36 (HT) or at the half's end (TO1). Decomposition: change in I vs change in observed rate.
3. NO price ladder at reversion: strikes bucketed at t0 by NO mid: NO-ITM >= 65c, ATM 35-65c, NO-OTM < 35c. For each bucket the change in NO bid, NO ask and NO mid from t0 to the reversion instant and to fixed horizons (+5, +10 game minutes).
4. Calibration of the market at the window: realized final total minus I, by g bucket (< 0, 0-30, 30-50, >= 50), game-clustered bootstrap 95% CI. If high-g games finish below I by more than noise, the market over-prices the pace correction; if not, the "absurd" gap is not mispricing.

## Part B: the trade (one rule, small fixed grid)
Eligible: HT or TO1 window with g0 >= +50%. Strike: NO mid closest to 50c within [40, 60], spread <= 8c. Entry: 100 NO contracts resting at the NO bid, live 300 s. Fill (primary, strict): a YES-taker print with NO price strictly below our bid; optimistic: at or below. Exit grid: maker sell at entry + TP, TP in {8, 12, 16, 20} cents (fills on a NO-taker print strictly above it; optimistic at or above), stop: taker sale at the NO bid when it is <= entry - SL, SL in {7, 10, none}, time stop: taker at the bid at game minute 32 (HT) / entry +8 game minutes (TO1); otherwise held to settlement. Fees: Kalshi maker/taker fee per fill (calc.fee). 12 exit configs x 2 windows. DEV = 11-03..11-17, EVAL = 11-18..11-23. The config is chosen on DEV only (best DEV net $/eligible window, strict fills); EVAL is reported once. Controls: same entry rule with g0 in [0, 50) and with all windows, to see whether the gap condition matters. Pass: EVAL net $/eligible window > 0 with the lower bound of the game-clustered 95% CI > 0 for the DEV-chosen config; reported regardless.

Not claimed: candle or mid paths are not fills; strict fills are conservative, optimistic is an upper bound; the real trades were sized 972-2,200 contracts, this simulates 100.
