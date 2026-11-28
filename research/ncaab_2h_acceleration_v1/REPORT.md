# NCAAB second-half scoring acceleration: is the under (NO) underpriced after a slow first half?

Research only. No orders, nothing in `momento-ncaab/auto_params.json` or the demo bot changed. Dates: 2026-11-03..11-27. Spec and freeze: `SPEC.md`, `out/candidate_frozen.json`, `FREEZE.sha256`.

## Verdict

**No repeatable 10-20c gain was found, and no stable acceleration threshold exists.** A development-only search over 3,892 cells found a region that looked like an edge (HALF window, over needs +40..60%, NO bid 75-90c, in-the-money strike: +9.2c per assumed fill at settlement, 181 games). It did not survive later games: **-4.8c** (95% -12.3..+2.3) on 95 unique evaluation games. The sell-at-+10c-else-next-timeout exits earn **-1.2c** on evaluation (+0.3c on development). The two quantities you asked me to keep apart:

* frequent 10c rebounds: yes (72% of all primary-cell entries touch +10c net at some point before the game ends), but only 8% do so by the next official timeout and the median recovery takes ~50 minutes, i.e. it is the drift toward settlement, not a scalp;
* mean EV: scalp -1.15c, settlement -4.76c on evaluation (+0.27c and +9.17c on development). Neither is 2-4c.

## 1. Table to trade from (frozen candidates, all numbers per assumed fill at the NO bid, net of fees)

P is the frozen primary. S1 (best scalp-policy cell) and S2 (best cell with a low-scoring first-half cut) were declared as secondaries in the same freeze; three candidates were tested, so a single pass would need to clear roughly a 1/3 Bonferroni lens. None passed. DEV = where it was selected (optimistic by construction). EVAL pooled = EVAL1 + EVAL2.

| Candidate / sample | Window | 1H scoring surprise | Required acceleration | NO entry price | ITM/ATM/OTM | Unique games | +10c / +20c hit rates (share of ALL entries) | Time to +10c recovery | Drawdown before +10c (NO bid vs entry) | Mean net scalp EV (sell +10c net, else next timeout) | Mean net settlement EV | Uncertainty |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **P** DEV (selected) | HALF | any (no cut) | +40% to +60% | 75-90c bid (mean 83.5; spread 3.9c) | ITM | 181 (389 entries) | 9% / 0% by next TO; 81% / 13% ever | 53.2 min median | -19.0c mean, -47.2c p10 | 0.27c (95% -0.8..1.3) | 9.17c (95% 5.7..12.2) | win 93%; best game 1% of positive total |
| **P** EVAL1 archive 11-18..23 | HALF | any (no cut) | +40% to +60% | 75-90c bid (mean 83.2; spread 2.3c) | ITM | 73 (140 entries) | 8% / 0% by next TO; 69% / 8% ever | 57.5 min median | -15.2c mean, -38.2c p10 | -1.31c (95% -3.5..0.6) | -7.59c (95% -16.5..1.2) | win 76%; best game 0% of positive total |
| **P** EVAL2 recorder 11-26..27 | HALF | any (no cut) | +40% to +60% | 75-90c bid (mean 83.4; spread 2.4c) | ITM | 22 (52 entries) | 8% / 0% by next TO; 79% / 4% ever | 43.0 min median | -6.4c mean, -22.2c p10 | -0.60c (95% -4.0..2.3) | 4.63c (95% -8.9..15.5) | win 89%; best game 21% of positive total |
| **P** EVAL pooled | HALF | any (no cut) | +40% to +60% | 75-90c bid (mean 83.3; spread 2.3c) | ITM | 95 (192 entries) | 8% / 0% by next TO; 72% / 7% ever | 50.6 min median | -12.8c mean, -36.0c p10 | -1.15c (95% -2.9..0.6) | -4.76c (95% -12.3..2.3) | win 79%; best game 0% of positive total |
| **S1** DEV (selected) | HALF | any (no cut) | +50% to +70% | 75-90c bid (mean 84.1; spread 4.0c) | ITM | 123 (255 entries) | 10% / 0% by next TO; 80% / 11% ever | 51.0 min median | -19.5c mean, -48.0c p10 | 1.34c (95% 0.0..2.5) | 7.03c (95% 1.7..11.4) | win 91%; best game 3% of positive total |
| **S1** EVAL1 archive 11-18..23 | HALF | any (no cut) | +50% to +70% | 75-90c bid (mean 83.7; spread 2.9c) | ITM | 38 (90 entries) | 8% / 1% by next TO; 72% / 10% ever | 56.9 min median | -15.1c mean, -40.1c p10 | -1.72c (95% -4.7..1.1) | -10.89c (95% -24.8..0.6) | win 73%; best game 0% of positive total |
| **S1** EVAL2 recorder 11-26..27 | HALF | any (no cut) | +50% to +70% | 75-90c bid (mean 84.1; spread 2.1c) | ITM | 12 (32 entries) | 0% / 0% by next TO; 65% / 1% ever | 50.2 min median | -5.6c mean, -9.9c p10 | -3.12c (95% -6.8..0.3) | -17.68c (95% -43.5..6.7) | win 67%; best game 0% of positive total |
| **S1** EVAL pooled | HALF | any (no cut) | +50% to +70% | 75-90c bid (mean 83.8; spread 2.7c) | ITM | 50 (122 entries) | 6% / 0% by next TO; 70% / 8% ever | 52.4 min median | -12.6c mean, -36.0c p10 | -2.06c (95% -4.5..0.2) | -12.52c (95% -24.7..-2.1) | win 72%; best game 0% of positive total |
| **S2** DEV (selected) | HALF | <= -7.5 pts vs expected | +40% to +60% | 75-90c bid (mean 81.9; spread 3.1c) | ITM | 76 (194 entries) | 14% / 0% by next TO; 88% / 26% ever | 48.1 min median | -20.3c mean, -53.1c p10 | -0.05c (95% -2.0..1.8) | 6.87c (95% 0.1..12.5) | win 89%; best game 5% of positive total |
| **S2** EVAL1 archive 11-18..23 | HALF | <= -7.5 pts vs expected | +40% to +60% | 75-90c bid (mean 81.6; spread 1.9c) | ITM | 37 (76 entries) | 10% / 0% by next TO; 80% / 13% ever | 53.0 min median | -16.8c mean, -41.5c p10 | -2.09c (95% -5.1..0.8) | -11.04c (95% -24.7..2.2) | win 70%; best game 0% of positive total |
| **S2** EVAL2 recorder 11-26..27 | HALF | <= -7.5 pts vs expected | +40% to +60% | 75-90c bid (mean 82.2; spread 2.3c) | ITM | 7 (23 entries) | 14% / 0% by next TO; 67% / 7% ever | 38.0 min median | -3.5c mean, -9.8c p10 | -0.83c (95% -3.7..3.2) | -10.41c (95% -41.4..19.5) | win 71%; best game 0% of positive total |
| **S2** EVAL pooled | HALF | <= -7.5 pts vs expected | +40% to +60% | 75-90c bid (mean 81.7; spread 2.0c) | ITM | 44 (99 entries) | 11% / 0% by next TO; 78% / 12% ever | 47.3 min median | -13.7c mean, -37.6c p10 | -1.89c (95% -4.6..0.5) | -10.94c (95% -23.9..1.0) | win 70%; best game 0% of positive total |

Reading the columns: *Window* HALF = first receipt of the halftime state (T = 20 min left). *Surprise* = H1 minus expected H1 (expanding OLS on the pregame total; no first-half line was archived). *Hit rates* are shares of ALL entries (unreachable ones included): "by next TO" = reached by the first official 2H timeout after the window (that is 30-50 minutes of wall time at halftime), "ever" = at any time until the game ends, including the grind to 95-99c. *Drawdown* = lowest NO bid before the +10c exit (or over the first 5 minutes if it never came), in cents below the entry bid. *Uncertainty* = game-clustered 95% bootstrap interval; "best game" = largest single game as a share of the total positive game-level EV (equal-game weights; no single game drives anything here). A +20c net exit is unreachable for 85% of these entries: at a 75-90c entry the gross ceiling is 10-25c, and +20c needs an exit bid of about 96c or more.

One sentence, in the requested form (S2, the only candidate that uses the low-scoring cut): *After a first half at least 7.5 points below expectation, when the over required +40..60% more scoring and NO cost 75-90c (mean 81.7c), the in-the-money strike returned **-10.9c** per assumed fill at settlement (**-1.9c** with sell-at-+10c-else-next-timeout) with **-13.7c** typical drawdown across **44** out-of-sample games (on development: +6.9c and 0.0c on 76 games).* P, the best development cell, is the same story: **-4.8c** settlement, **-1.2c** scalp, **-12.8c** drawdown, 95 games.

## 2. What is and is not supported

Supported:
* Acceleration is a mechanical function of strike, score and clock. A higher strike needs more acceleration and costs more; the question is whether price compensates. In development it under-compensated slightly (see section 5); on later games it over-compensated. Price-adjusted slope of settlement EV per +10pp of acceleration, within 5c price bins: development **+0.27c** (95% -0.67..+1.23), evaluation **-2.17c** (95% -3.99..-0.21). Opposite signs, so no stable threshold.
* Ladder prices were not simply wrong by 10-20c anywhere that replicated. Of the top 20 development cells, 0 had a positive mean on evaluation; of the top 50, 16%; of the top 200, 16%. Mean over the top 200: development +5.6c, evaluation -4.0c; correlation between a cell's development and evaluation mean -0.19 (`out/replicate_top.json`). Only 8% of all development cells had score > 0 in the first place.
* Low-scoring (surprise) did not add anything to acceleration. Table F: among comparable entries (HALF, NO bid 60-90, acceleration >= 30%) a surprise below the development 25th percentile versus an ordinary half gave settlement EV +3.9c vs +6.6c on development and -7.6c vs -0.6c on evaluation.
* The two entry-price sensitivities are worse than the bid, as expected (maker fee at bid and mid, taker at the ask): primary cell on evaluation settlement -4.8c at the bid, -5.9c at mid, -7.7c at the ask; scalp -1.2c, -2.2c, -3.9c (table H).

Not supported / not tested:
* Entry fills are assumed (as requested). Earlier studies in this repo found print-based fills adversely selected by several cents, and the UCSB-Lehigh fills below were exactly that kind (a resting NO bid filled by the basket that moved the total toward the over). Fill probability is the separate follow-up.
* Exit depth: the archive stores top-of-book prices only, so **every archive exit is flagged "top of book only"**; the 100 / 800 contract depth question cannot be answered from it. The recorder keeps L1 sizes only (at halftime in the worked example L1 NO bid size was 749, below 800 and 2,200).
* TO1 (first official 2H timeout) is built for the archive (real "Official TV Timeout" receipts) and for the recorder (a **clock-stall proxy**, flagged). The search included it; no TO1 cell won, so no frozen candidate uses it. Its results are in `out/dev_grid.parquet` but are not validated.
* Possession/shooting/free-throw/bonus fields are stored in the panel (`h1_poss`, `h1_ppp`, `h1_fta_rate`, fouls) but not used to select anything; the sibling study `research/ncaab_h2_pace` found that slow possessions persist but are priced.

## 3. Definition of "low scoring" (development dates only; Table A)

| window | dev games | H1 mean | H1 p25 | H1 p10 | surprise sd | surprise p25 | surprise p10 |
|---|---|---|---|---|---|---|---|
| HALF | 580 | 70.3 | 63 | 56 | 10.2 | -7.5 | -13.5 |

* Absolute: combined first-half points and its percentile among earlier games (strictly earlier dates, `H1_pct`).
* Surprise: H1 minus expected H1. Source: **estimate**, expanding OLS of first-half points on the Kalshi-derived pregame total (`panel/games.pre_total`), earlier dates only (>= 40 prior games with a pregame total, so 11-03 has none and drops from surprise cells). No timestamped pregame first-half line is in the archive (the recorder has no pre-tip records; its pregame proxy is the ladder median in the first 2 minutes, usable for 60% of recorder games).
* Cutoffs learned on development: 25th percentile of surprise = -7.5 points, 10th = -13.5; absolute 25th percentile = 63 points (10th = 56). The two labels agree for 87% of games (corr(surprise, percentile) = 0.85); they disagree for the rest, e.g. a 62-point half when 75 was expected versus 62 when 64 was expected (`out/tables/A_*`). Ordinary halves are included as controls (Table F) and in every band table.

## 4. Required acceleration, band by band (10-point bands; all strikes, spread <= 10c)

Settlement EV and the scalp policy by acceleration band at NO bid 60-90c, development then evaluation. "spread" (bid-ask, c) is a separate column from acceleration (%).

**Development**

| band | games | entries | bid | spread | win | settle_EV | settle_lo | settle_hi | scalp10_nto | scalp10_5m | hit10_ever | hit20_ever | unreach20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [-10, 0) | 28 | 47 | 66.15 | 2.70 | 0.79 | 12.03 | -3.23 | 25.71 | -5.97 | -4.06 | 0.86 | 0.79 | 0.04 |
| [0, 10) | 131 | 297 | 67.60 | 2.70 | 0.65 | -3.28 | -10.83 | 3.98 | -5.13 | -2.90 | 0.79 | 0.62 | 0.09 |
| [10, 20) | 242 | 623 | 71.50 | 2.83 | 0.76 | 3.70 | -1.33 | 9.05 | -2.97 | -2.53 | 0.83 | 0.56 | 0.25 |
| [20, 30) | 303 | 782 | 74.89 | 3.24 | 0.77 | 2.25 | -1.81 | 6.68 | -2.14 | -2.38 | 0.80 | 0.43 | 0.41 |
| [30, 40) | 300 | 796 | 77.38 | 3.41 | 0.85 | 7.22 | 3.70 | 10.64 | -1.30 | -1.69 | 0.79 | 0.36 | 0.53 |
| [40, 50) | 261 | 646 | 80.39 | 3.85 | 0.89 | 8.65 | 5.25 | 11.88 | -1.22 | -1.61 | 0.76 | 0.29 | 0.65 |
| [50, 60) | 206 | 470 | 81.82 | 4.28 | 0.89 | 6.72 | 3.04 | 10.17 | -0.11 | -1.05 | 0.70 | 0.20 | 0.74 |
| [60, 70) | 149 | 292 | 82.95 | 4.81 | 0.89 | 5.32 | 0.96 | 9.36 | 0.14 | -1.43 | 0.67 | 0.14 | 0.80 |
| [70, 80) | 103 | 176 | 84.45 | 4.83 | 0.89 | 4.16 | -1.89 | 9.72 | -0.16 | -1.33 | 0.60 | 0.12 | 0.84 |
| [80, 90) | 61 | 98 | 84.54 | 5.59 | 0.89 | 4.03 | -4.15 | 10.80 | 0.94 | -0.83 | 0.57 | 0.13 | 0.86 |
| [90, 100) | 43 | 69 | 85.30 | 5.83 | 0.88 | 2.85 | -7.05 | 10.58 | 0.71 | -1.19 | 0.66 | 0.05 | 0.92 |
| [100, 110) | 28 | 34 | 86.16 | 6.38 | 0.93 | 6.49 | -4.53 | 14.45 | 0.29 | -1.49 | 0.53 | 0.05 | 0.95 |
| [110, 120) | 22 | 29 | 87.96 | 6.92 | 1.00 | 11.85 | 11.09 | 12.79 | 1.02 | -0.36 | 0.48 | 0.00 | 1.00 |
| [120, 130) | 13 | 18 | 88.41 | 7.12 | 1.00 | 11.41 | 10.67 | 12.14 | 1.10 | -0.32 | 0.44 | 0.00 | 1.00 |
| [130, 999) | 10 | 18 | 89.57 | 7.09 | 1.00 | 10.26 | 9.84 | 10.69 | 4.18 | 1.13 | 0.07 | 0.00 | 1.00 |

**Evaluation (EVAL1 + EVAL2)**

| band | games | entries | bid | spread | win | settle_EV | settle_lo | settle_hi | scalp10_nto | scalp10_5m | hit10_ever | hit20_ever | unreach20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [-10, 0) | 25 | 53 | 68.17 | 2.33 | 0.67 | -1.88 | -20.37 | 15.02 | -4.60 | -2.04 | 0.80 | 0.69 | 0.12 |
| [0, 10) | 78 | 202 | 69.32 | 2.18 | 0.69 | -0.61 | -10.98 | 9.24 | -4.56 | -2.06 | 0.75 | 0.58 | 0.16 |
| [10, 20) | 156 | 428 | 72.87 | 2.25 | 0.78 | 4.31 | -1.82 | 10.24 | -2.37 | -2.44 | 0.84 | 0.52 | 0.31 |
| [20, 30) | 182 | 507 | 76.07 | 2.11 | 0.78 | 2.03 | -3.25 | 7.04 | -1.69 | -2.13 | 0.77 | 0.38 | 0.48 |
| [30, 40) | 178 | 501 | 79.19 | 2.20 | 0.77 | -2.05 | -7.43 | 3.47 | -2.19 | -1.69 | 0.68 | 0.28 | 0.58 |
| [40, 50) | 145 | 364 | 80.77 | 2.42 | 0.80 | -1.32 | -7.38 | 4.77 | -2.86 | -1.23 | 0.66 | 0.19 | 0.70 |
| [50, 60) | 102 | 241 | 83.66 | 2.74 | 0.78 | -5.77 | -13.59 | 0.98 | -2.02 | -0.89 | 0.56 | 0.13 | 0.79 |
| [60, 70) | 54 | 139 | 84.20 | 2.98 | 0.75 | -9.58 | -21.48 | 0.41 | -0.40 | -1.00 | 0.59 | 0.07 | 0.85 |
| [70, 80) | 35 | 51 | 85.96 | 3.23 | 0.79 | -7.59 | -20.94 | 5.09 | 2.57 | -0.32 | 0.41 | 0.07 | 0.91 |
| [80, 90) | 14 | 28 | 87.12 | 3.00 | 0.71 | -15.89 | -39.08 | 5.90 | 1.57 | -0.59 | 0.33 | 0.06 | 0.94 |

The development table shows a settlement EV of +4 to +9c from +30% upward at an 80-85c bid with ~89% win rate; the same bands on evaluation are -1 to -16c with 75-80% win rates. Price-adjusted (settlement EV minus the 5c price-bin mean on the same split, Table B2):

| band | games | entries | resid_settle | lo | hi | resid_scalp10 |
|---|---|---|---|---|---|---|
| [-20, -10) | 24 | 46 | 3.97 | -14.29 | 22.42 | -5.50 |
| [-10, 0) | 114 | 259 | -0.69 | -9.47 | 7.74 | -2.82 |
| [0, 10) | 257 | 829 | -1.79 | -6.99 | 3.46 | -1.44 |
| [10, 20) | 360 | 1150 | -0.43 | -4.91 | 3.83 | -0.62 |
| [20, 30) | 395 | 1156 | -0.69 | -4.71 | 3.19 | -0.94 |
| [30, 40) | 381 | 1111 | 2.68 | -0.45 | 5.89 | 0.03 |
| [40, 50) | 334 | 891 | 3.15 | -0.31 | 6.28 | -0.15 |
| [50, 60) | 278 | 725 | 1.20 | -1.77 | 4.19 | 0.55 |
| [60, 70) | 218 | 494 | -0.26 | -3.28 | 2.68 | 0.85 |
| [70, 80) | 161 | 335 | -1.17 | -5.30 | 2.55 | 0.53 |
| [80, 90) | 120 | 224 | -0.36 | -5.09 | 3.93 | 1.39 |
| [90, 100) | 76 | 157 | -2.77 | -9.21 | 2.11 | 1.30 |
| [100, 110) | 56 | 91 | 2.06 | -2.50 | 5.24 | 0.78 |
| [110, 120) | 39 | 67 | 1.62 | -3.75 | 4.75 | 0.90 |
| [120, 130) | 27 | 42 | -0.06 | -7.72 | 4.16 | 0.76 |
| [130, 999) | 16 | 46 | 3.83 | 3.27 | 4.40 | 2.80 |

Slope of settlement EV vs acceleration within 5c price bins (bid >= 40, per +10pp acceleration): 0.27c  95% CI [-0.67, 1.23]  (DEV)

| band | games | entries | resid_settle | lo | hi | resid_scalp10 |
|---|---|---|---|---|---|---|
| [-20, -10) | 19 | 38 | 5.14 | -16.59 | 26.20 | 1.42 |
| [-10, 0) | 70 | 176 | 5.70 | -5.65 | 15.61 | -1.58 |
| [0, 10) | 152 | 500 | 3.66 | -3.35 | 10.88 | -0.59 |
| [10, 20) | 218 | 727 | 2.70 | -2.33 | 8.14 | -0.14 |
| [20, 30) | 237 | 740 | 2.96 | -1.85 | 7.54 | -0.34 |
| [30, 40) | 223 | 717 | 1.55 | -3.50 | 6.08 | 0.19 |
| [40, 50) | 189 | 553 | -0.39 | -5.46 | 4.09 | -0.36 |
| [50, 60) | 158 | 419 | -2.36 | -7.53 | 2.67 | -0.12 |
| [60, 70) | 116 | 275 | -2.03 | -7.42 | 3.48 | 1.05 |
| [70, 80) | 68 | 139 | -5.21 | -14.35 | 2.86 | 0.77 |
| [80, 90) | 43 | 87 | -2.67 | -14.14 | 6.60 | 2.03 |
| [90, 100) | 22 | 43 | 3.00 | -6.98 | 9.52 | 1.28 |
| [100, 110) | 12 | 19 | -6.95 | -32.10 | 10.28 | 0.96 |

Slope of settlement EV vs acceleration within 5c price bins (bid >= 40, per +10pp acceleration): -2.17c  95% CI [-3.99, -0.21]  (EVAL)

Where does an advantage "first appear and persist"? Nowhere that holds across both: development shows a hint from +30..50% (+2.7..+3.2c residual, intervals touching 0), evaluation shows its worst residuals in the same region at higher accelerations (-2..-5c). **Answer: no stable threshold; if forced, an unconfirmed development range of +30..+60% that failed evaluation.**

## 5. The NO ladder as a family of strikes

Moneyness is frozen at entry: ATM = the strike nearest 50c NO mid among valid strikes in that game-window; `atm_offset` counts ladder steps (ITM = higher strike). Distance from the ladder-implied median (`dist_med`, points) is stored per entry.

| money | bid_band | games | entries | bid | accel | win | settle_EV | scalp10_nto | hit10_ever |
|---|---|---|---|---|---|---|---|---|---|
| OTM1-2 | [40, 60) | 294 | 400 | 42.14 | 10.47 | 0.42 | -0.74 | -3.70 | 0.69 |
| ATM | [40, 60) | 568 | 1085 | 49.11 | 16.19 | 0.49 | -0.78 | -3.25 | 0.72 |
| ITM1-2 | [40, 60) | 366 | 492 | 56.54 | 20.52 | 0.58 | 1.06 | -2.25 | 0.77 |
| ITM1-2 | [60, 75) | 540 | 1329 | 66.18 | 25.49 | 0.69 | 2.23 | -2.57 | 0.81 |
| ITM1-2 | [75, 90) | 164 | 198 | 77.55 | 31.91 | 0.78 | 0.50 | -2.90 | 0.85 |
| ITM3+ | [60, 75) | 215 | 341 | 71.08 | 29.49 | 0.72 | 0.19 | -1.64 | 0.82 |
| ITM3+ | [75, 90) | 515 | 2289 | 83.35 | 42.18 | 0.90 | 6.31 | -1.36 | 0.83 |
| ITM3+ | [90, 96) | 390 | 1485 | 92.20 | 59.41 | 0.96 | 3.82 | -0.79 | 0.00 |

| money | bid_band | games | entries | bid | accel | win | settle_EV | scalp10_nto | hit10_ever |
|---|---|---|---|---|---|---|---|---|---|
| OTM1-2 | [40, 60) | 156 | 206 | 41.96 | 10.98 | 0.46 | 3.55 | -2.48 | 0.71 |
| ATM | [40, 60) | 308 | 592 | 49.12 | 14.03 | 0.49 | -0.70 | -3.94 | 0.72 |
| ITM1-2 | [40, 60) | 191 | 269 | 56.51 | 17.54 | 0.56 | -0.75 | -1.33 | 0.80 |
| ITM1-2 | [60, 75) | 299 | 743 | 66.17 | 22.36 | 0.65 | -1.07 | -2.74 | 0.80 |
| ITM1-2 | [75, 90) | 112 | 143 | 77.92 | 28.33 | 0.76 | -2.33 | -2.36 | 0.84 |
| ITM3+ | [60, 75) | 118 | 218 | 70.71 | 25.31 | 0.74 | 2.78 | -1.46 | 0.86 |
| ITM3+ | [75, 90) | 295 | 1286 | 83.52 | 35.03 | 0.84 | 0.46 | -1.74 | 0.77 |
| ITM3+ | [90, 96) | 255 | 990 | 92.42 | 50.24 | 0.92 | -0.60 | -0.72 | 0.00 |

(EVAL acceleration shows as `inf` in these two moneyness tables because of one recorder game whose scoreboard read 0-0 at halftime; it is excluded from every table that selects on acceleration and from the figures above, and no frozen cell can contain it.)

Paired within-game comparison (higher strike vs the ATM strike of the same game-window, same snapshot, both held to settlement):

| pair | games | pairs | extra_cost_c | extra_accel_pp | extra_settle_return_c | lo | hi | extra_scalp10_nto | same_outcome_share |
|---|---|---|---|---|---|---|---|---|---|
| ATM+1 vs ATM | 549 | 1020 | 11.21 | 5.59 | 1.74 | -0.55 | 4.10 | 0.16 | 0.87 |
| ATM+2 vs ATM | 534 | 963 | 20.72 | 11.10 | 3.51 | 0.61 | 6.62 | 0.82 | 0.76 |
| ATM+3 vs ATM | 498 | 879 | 28.40 | 16.58 | 3.76 | 0.28 | 7.82 | 1.39 | 0.68 |

| pair | games | pairs | extra_cost_c | extra_accel_pp | extra_settle_return_c | lo | hi | extra_scalp10_nto | same_outcome_share |
|---|---|---|---|---|---|---|---|---|---|
| ATM+1 vs ATM | 299 | 580 | 11.35 | 5.36 | -1.80 | -4.49 | 0.92 | 0.79 | 0.90 |
| ATM+2 vs ATM | 300 | 568 | 20.95 | 10.46 | -2.87 | -6.43 | 0.64 | 1.28 | 0.82 |
| ATM+3 vs ATM | 290 | 548 | 28.79 | 15.57 | -1.75 | -6.32 | 2.64 | 1.66 | 0.73 |

The ATM+2 strike costs about 21c more and needs ~11pp more acceleration; it returned +3.5c more on development (95% +0.6..+6.6) and -2.8c on evaluation (-6.3..+1.1). Outcome overlap is high (68-91% of pairs resolve the same way), so pair results are not independent evidence. **The data cannot separate a high-acceleration effect from simply buying an expensive NO**: the expensive NO wins more, and whether price over- or under-compensates flips between development and evaluation.

## 6. Recovery path and repricing (NO 75-90c, acceleration >= 40%, ITM)

| window | games | entries | dbid_5m | dmid_5m | dnbr_mid_5m | dmedian_pts_5m | corr_dbid_dmedian | game_min_elapsed_5m | bid_30s | bid_1m | bid_3m | bid_5m | bid_nto | mfe_nto | mae_nto | dd10 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| HALF | 225 | 597 | 0.79 | 0.56 | 0.26 | -0.01 | 0.03 | 0.02 | 0.35 | 0.49 | 0.63 | 0.79 | 1.41 | 5.75 | -13.71 | -19.39 |
| TO1 | 292 | 731 | -0.58 | 0.38 | 0.39 | -0.15 | -0.60 | 1.37 | -0.27 | -0.29 | -0.97 | -0.58 | 0.81 | 5.21 | -13.73 | -22.50 |

| window | games | entries | dbid_5m | dmid_5m | dnbr_mid_5m | dmedian_pts_5m | corr_dbid_dmedian | game_min_elapsed_5m | bid_30s | bid_1m | bid_3m | bid_5m | bid_nto | mfe_nto | mae_nto | dd10 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| HALF | 106 | 258 | 1.26 | 1.02 | 0.95 | -0.35 | -0.57 | -0.16 | 0.36 | 0.81 | 1.15 | 1.26 | 0.06 | 5.37 | -9.19 | -12.82 |
| TO1 | 142 | 343 | -0.34 | 0.22 | -0.00 | -0.07 | -0.80 | 1.40 | -0.29 | -0.20 | -1.04 | -0.34 | 0.26 | 5.22 | -11.12 | -15.47 |

At HALF essentially no game time passes during the first 5 wall minutes (dead ball): the NO bid drifts about +0.8c on development and +1.3c on evaluation, the neighbours and the ladder median barely move, so whatever moves is the quote, not a repricing of the total. At TO1 the correlation of the selected bid's change with the ladder-median change is -0.6 to -0.8: the whole ladder reprices together (the median rising means the NO bid falls). Targets: unreachable +10c for 13-16% of entries and +20c for ~85%; entries that never recovered are kept (92% of primary-cell entries fall back at the next timeout). Maximum excursions to the next timeout: favourable +5c, adverse -10c to -13c on average; the NO bid is below the net break-even for ~61% of the path.

## 7. Entry-price sensitivity (Table H)

| set | split | games | entries | settle_bid | scalp10nto_bid | scalp10_5m_bid | settle_mid | scalp10nto_mid | scalp10_5m_mid | settle_ask | scalp10nto_ask | scalp10_5m_ask |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| primary cell | DEV | 181 | 389 | 9.17 | 0.27 | -0.49 | 7.19 | -2.10 | -2.48 | 4.66 | -4.61 | -5.00 |
| primary cell | EVAL | 95 | 192 | -4.76 | -1.15 | -0.31 | -5.94 | -2.20 | -1.49 | -7.73 | -3.93 | -3.29 |
| all HALF accel>=40, bid 60-90 | DEV | 231 | 745 | 7.73 | 0.06 | -0.57 | 5.68 | -2.08 | -2.61 | 3.05 | -4.69 | -5.25 |
| all HALF accel>=40, bid 60-90 | EVAL | 106 | 319 | -3.12 | -0.38 | -0.08 | -4.33 | -1.52 | -1.29 | -6.20 | -3.27 | -3.16 |

## 8. Worked example: UCSB-Lehigh, 2026-11-27 (development example, not in the panel)

Account history was read with read-only signed GETs (`code/pull_ucsb.py`; fills, orders, settlements, positions). The fills file in `out/` is not committed (it lists all your recent trades); `out/worked_example.json` has the UCSB-Lehigh numbers.

* **Orders and fills** (all maker, `NO` on KXNCAAMBTOTAL-26NOV27UCSBLEH-138 = over/under 137.5): order 00:33:59Z NO bid 74 (650 asked, 700 filled), order 00:38:34Z NO bid 75 (500 asked, 1,500 filled); both filled at **00:39:32.010Z**: 700 @ 74c and 1,500 @ 75c = **2,200 @ 74.68c average**, fees $7.2788 (our formula 0.0175 p(1-p) per fill matches Kalshi's per-fill fee: $2.3569 and $4.9219), **all-in 75.01c = the screenshot's 75.01c**. No exit order; held to settlement. Result NO, revenue $2,200, **net +$549.72 = +24.99c per contract** (Kalshi's `realized_pnl` $557.00 is before the $7.28 fee).
* **Entry state (not halftime).** The fill came in the FIRST half. By our receipt-stamped recorder (as of 1.7 s before the fill, ESPN receipt age 3.9 s): 1st half, 2:46 left, score 29-15 = **44 points**, NO bid 75 / ask 76, bid size 1,705, ladder 133.5: 60/62, **137.5: 75/76**, 141.5: 83/85. Over 137.5 then needed 94 in 22.77 minutes = 4.13 pts/min vs the 2.55/min pace so far (+61.7%), or +47.5% against the 2.80/min first-half rate the half ended at. The ESPN play-by-play wallclock puts Lehigh's layup (17-30, clock 2:23) at 00:39:32 exactly, the same second as the fills: the resting NO bids were hit by the basket that moved the total toward the over, and our scoreboard showed it ~25 s later (the same adverse-selection pattern the sibling studies measured).
* **Later state (the screenshot at halftime).** 36-20 = 56; 82 needed in 20 minutes = 4.10/min vs 2.80/min = **+46.43%**. Reproduced by `panel.accel_cols` (asserted in `code/worked_example.py`). NO 137.5 at halftime: bid 69 / ask 70 (receipt 00:43:36Z), L1 bid size 749, i.e. 6c under your average and not fillable in 800 or 2,200 from L1.
* **Path after the fill** (recorder, NO bid, exit net of taker fee vs 75.01c): net >= 0 at 00:40:16, then down to a **low of 59c at 01:00:20 (-16c)**, underwater 33% of records; net +5 / +10 / +15 / +20c first reached at 01:05:23 / 01:07:29 / 01:08:30 / 01:11:46 (the +20c needs a bid of 96c); settled at 100c. Final 75-43 = 118, 19.5 points under the line.
* **Does the study apply to it?** The entry was neither a HALF nor a TO1 window, the halftime bid (69c) was outside the frozen 75-90c range, and the frozen cell failed evaluation anyway. It is one game and one win (+25c gross, the maximum a 75c entry can earn); it is a development example, not evidence of an edge.

## 9. Method notes and caveats

* Data: `~/MomentoArchive/ncaab/h2pace` panel quotes (receipt-timed top of book per ticker, 1-second as-of grid, quote age <= 60 s, 120-second scan for the first valid two-sided snapshot per strike), ESPN game_state receipts, panel `states` for HALF/TVTO anchors and possessions; recorder `~/MomentoArchive/momento-ncaab/ladder` for EVAL2 (2-second snapshots, each rung re-posted from the live book, so freshness is the record staleness, a different and more permissive population than the archive's quote-age rule). Builder code: `code/build_archive.py`, `code/build_recorder.py`; policies and fees: `code/panel.py`.
* The 11-02 ladder has no totals quotes; 11-24 and 11-25 exist in neither source; the recorder gives 57 games dated 11-26/27 with a halftime anchor (66 events; 6 incomplete and 3 without a halftime record dropped, UCSB-Lehigh excluded). Games dated 11-28 are not in the recorder files.
* Evaluation disclosure: EVAL1 dates were read by the sibling study `ncaab_h2_pace` for a different rule; nothing here was fitted on them, but they are second-use. EVAL2 is first-use. The pooled evaluation does not change the conclusion in either part (EVAL1 -7.6c, EVAL2 +4.6c on 22 games, a wide interval).
* Paths are 5-second blocks (max / min / last NO bid); a +10c exit is credited at the first block whose max reaches the limit bid, at the limit price (no price improvement). Candle/ladder paths are not fills.
* Overtime is in settlement (final total including OT) and in nothing else; regulation minutes T are used for acceleration. Data-quality rule applied after the fact to tables only: one recorder game with a 0-0 halftime scoreboard (H1 = 0) is excluded from acceleration tables.
* Equal-game weighting: entries are averaged within a game first, then across games; game-clustered bootstrap (2,000 resamples for cells, 1,000 for band tables, 300 for the slope).
* Prospective shadow: evaluation was available, so no new shadow study was started. Re-running `evaluate.py` on later recorder days (11-28 onward) scores the same frozen candidates without any change.

## Files

`code/` builders + analysis (`build_archive.py`, `build_recorder.py`, `panel.py`, `dev_grid.py`, `evaluate.py`, `tables.py`, `replicate_top.py`, `worked_example.py`, `pull_ucsb.py`), `out/candidate_frozen.json`, `out/dev_grid.parquet` (all 3,892 development cells), `out/eval_results.json` (every number in the table, including +5/+15 targets and mid/ask variants), `out/tables/*.md`, `out/worked_example.json`, `out/ucsb_137_5_path.csv`. Entry panels (`out/entries/`) are rebuildable and not committed.
