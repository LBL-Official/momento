# Pace-gap reversion on the NO ladder: low-scoring first halves, stops, take-profits and layering

Research only: no orders, nothing in the demo bot, `halfbot` or `auto_params.json` touched. Spec and freeze: `SPEC.md`, `out/candidate_frozen.json`, `FREEZE.sha256`. Run order: `code/build_gw.py` -> `dev_grid2.py` (DEV only) -> `evaluate2.py`.

## Answer

**No setup in this data is a repeatable trade. Nothing the development search liked held up, and every active exit loses.**

* The market-implied total is already high relative to a slow first half, but buying NO (the under) at the half or the first 2H timeout does not pay. The best DEV cells were holds to settlement, a 20c stop and a gap-reversion exit, all in the 25-60c NO range (+3 to +8c per contract on 106-233 games); on EVAL (the later games) the same cells were -1.9c, -4.8c, -4.0c, -4.1c and -4.8c. Replication: top 20 DEV cells: 5% positive on EVAL (DEV mean 5.8c, EVAL -4.7c); top 200: 5% positive (DEV 1.8c, EVAL -3.8c); correlation of a cell's DEV and EVAL mean -0.47. Of 20,240 DEV cells only 1.5% had a positive mean at all and 0.2% a positive score.
* **Stops hurt.** A 12c stop averages -7c on DEV and -4c on EVAL (table below). Bids on this ladder are thin and spiky; the stop is hit on a wiggle and the position that would have recovered is gone (the 10c-stop result in the sibling pace-gap study says the same). Take-profits (+8 to +25c) with a next-timeout or 15-minute deadline lose 1-6c: the target is rarely reached before the deadline and the fallback exit pays the spread and the taker fee.
* **Low-scoring does not help.** The best low-scoring cell (S-LOW) is the same hold-to-settlement pattern as the "any first half" cells, +6.3c on DEV and -4.8c on EVAL. Low-scoring populations never beat the full population in the DEV search.
* **OTM / ATM / ITM and layering.** The low-30s and low-40s NO prices you described are mostly OTM1 and OTM2+ strikes. At those prices hold-to-settlement wins about 40% (DEV) and 20-35% (EVAL) of the time against a 30-45c price. Holding several strikes together (ATM+OTM1, three strikes, the whole band) just averages the same sign: no combination of strikes turned a negative single-strike result positive.
* **Volatility of the implied total.** Splitting by the 10-minute volatility of the ladder-implied total gives no consistent pattern between DEV and EVAL (table below; top tercile hold +9.9c on 17 EVAL games but -2.7c on 70 DEV games).
* The pace gap itself is rare and mostly closed by scoring, not by the market repricing (sibling study); this study agrees: gap >= 15% is about 40% of halftimes and does not by itself select winners.

## The five frozen candidates (net of fees, per assumed fill at the NO bid; equal game weights; game-clustered bootstrap)

| Candidate | Window | First half | Pace gap | NO bid | Strikes held | Exit | DEV: games, net EV | EVAL (11-18..23 + 11-26/27): games, net EV [95% CI] | EVAL hold-to-settlement | EVAL win rate |
|---|---|---|---|---|---|---|---|---|---|---|
| P (top DEV score) | HALF | any | >= 15% | 45-60 | ITM1+ | TP-|SL-|settle | 106, **8.5c** | 51, **-1.9c** [-15.5, 11.6] | -1.9c | 55% |
| S-STOP (best with a stop) | TO1 | any | >= 0% | 25-35 | OTM2+ | TP-|SL20|settle | 233, **3.5c** | 123, **-4.8c** [-11.0, 2.1] | -4.2c | 25% |
| S-REV (best gap-reversion exit) | TO1 | any | >= 15% | 35-45 | OTM1 | TP-|SL-|REVhalf|settle | 121, **5.2c** | 73, **-4.0c** [-11.9, 4.5] | -5.1c | 34% |
| S-LADDER (best 3-strike / whole-band layer) | TO1 | any | >= 15% | 45-60 | L3 | TP-|SL-|settle | 222, **4.9c** | 129, **-4.1c** [-12.8, 4.4] | -4.1c | 48% |
| S-LOW (best low-scoring-population cell) | TO1 | low (<=63 pts or <= -7.5 vs expected) | >= 0% | 45-60 | ATM+OTM1 | TP-|SL-|settle | 127, **6.3c** | 73, **-4.8c** [-16.1, 6.7] | -4.8c | 46% |

`out/tables/candidates.md` has the full per-split detail (EVAL1, EVAL2 separately, mid and ask entry, +10c / +20c touch rates, worst bid within 60 minutes, best-game share). A single pass needs to clear a 1/5 Bonferroni lens; none came close, since every EVAL interval includes zero or is negative.

## Exits, averaged over the low-scoring ladder cells you asked about

Low-scoring first half (either definition), pace gap >= 15%, NO bid 30-40c or 40-50c, strikes OTM2+/OTM1/ATM/ITM1+/three-strike layer, HT and TO1, 24 cells per sample with at least 8 games (`out/tables/descriptive_ladder_exits.csv`):

| Exit | DEV (net c/contract, game-weighted over 24 cells) | EVAL |
|---|---|---|
| TP-/SL-/settle | 1.6 | -4.5 |
| TP12/SL-/nto | -1.8 | -3.0 |
| TP16/SL-/nto | -1.3 | -2.9 |
| TP20/SL-/settle | -3.8 | -5.7 |
| TP12/SL12/nto | -7.0 | -3.8 |
| TP16/SL20/nto | -3.8 | -4.2 |
| TP-/SL12/settle | -7.2 | -4.0 |
| TP-/SL-/REVhalf/settle | 0.4 | -4.0 |
| TP-/SL-/REV25/settle | -2.4 | -3.3 |

The only entries above zero are DEV holds and the gap-reversion exit, both of which turn negative on EVAL. Exiting when the gap falls to half its entry value (REVhalf) is a bet that the market comes down; the gap actually closes because points are scored (sibling study), so the exit mostly sells the position after the NO bid has already dropped.

## Volatility of the spread (implied total), price 30-60c, gap >= 15%

| Window | Sample | Vol of the implied total, tercile (DEV cut) | Games | Win | Hold to settlement | TP12 then next timeout | Stop 12 |
|---|---|---|---|---|---|---|---|
| HALF | DEV | low (1.07/1.40) | 82 | 43% | -2.6 | -4.8 | -9.6 |
| HALF | DEV | mid (1.07/1.40) | 75 | 58% | 11.9 | -0.7 | -4.9 |
| HALF | DEV | high (1.07/1.40) | 70 | 44% | -2.7 | -2.6 | -8.4 |
| HALF | EVAL | low (1.07/1.40) | 61 | 40% | -5.6 | -2.4 | -5.5 |
| HALF | EVAL | mid (1.07/1.40) | 38 | 43% | -1.5 | -2.0 | 0.7 |
| HALF | EVAL | high (1.07/1.40) | 17 | 55% | 9.9 | -3.9 | -2.9 |
| TO1 | DEV | low (1.06/1.41) | 66 | 47% | 1.5 | 0.0 | -9.6 |
| TO1 | DEV | mid (1.06/1.41) | 86 | 49% | 3.7 | -2.2 | -5.4 |
| TO1 | DEV | high (1.06/1.41) | 79 | 47% | 1.3 | -0.9 | -9.3 |
| TO1 | EVAL | low (1.06/1.41) | 49 | 35% | -10.8 | -6.1 | -5.7 |
| TO1 | EVAL | mid (1.06/1.41) | 51 | 37% | -7.9 | -1.8 | -7.2 |
| TO1 | EVAL | high (1.06/1.41) | 29 | 49% | 4.0 | -2.2 | -4.5 |

## How the pace gap is measured, and the two examples

Desk definition, not the per-strike required acceleration of the earlier study: g = [(I - S)/left] / [S/e] - 1, with I the 50% crossing of the YES-mid ladder (fresh, two-sided, spread <= 15c, >= 3 strikes). Bid-ask spread (c) is a separate field everywhere.
* Kansas (Villanova): halftime S = 52, I about 134.5, gap **+59%** (sibling study; the recorder starts after the fills, so I cannot recompute it).
* UCSB: halftime S = 56, I = 132.2 from the recorder, gap **+36%**; at the fill (44 points, 2:46 left in the first half) gap +48%. (Recorder books are wide at the tails, so for these two examples I allowed a 30c spread when finding the median.)
Both trades are one-game wins, outside every sample here. A +36% to +59% gap is the common high end: only 2.9% of halftimes reach +50% (sibling study), too few to select on.

## What is and is not supported

Supported: stops lose on this ladder; low-scoring first halves do not carry a pace-gap discount; layering across strikes does not rescue a negative single-strike edge; development cells are overfit (corr -0.47).
Not supported / not tested: any positive EV. Entry fills are assumed, and prior work found passive fills strongly adverse; the Kansas 52c entry and UCSB 75c fills were maker fills at much larger size than the 1-contract math here. Archive exits are top-of-book only (no depth). TO1 on the recorder is a clock-stall proxy. No untouched data exists: EVAL1/EVAL2 were second-use (see `SPEC.md`), and the recorder stopped at 2026-11-28 10:45Z; the same frozen candidates can be re-scored on later recorder days by re-running `evaluate2.py` unchanged. Sizes of 972-2,200 contracts could not exit at the touch.
