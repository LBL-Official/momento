# GA search for an out-of-sample edge on live NCAAB under (NO) trades

Research only: no orders, nothing in `momento-ncaab/auto_params.json`, the demo bot, `halfbot` or `momento-nba/` was touched. Entries **assume fills at the NO bid** (maker fee in, taker fee out); earlier studies (`ncaab_2h_acceleration_v1`, `ncaab_pace_gap_ladder_v2`) found no stable edge and found passive fills adversely selected. Frozen spec `SPEC.md`; frozen candidates `out/frozen_candidates.json` (sha256 in `FREEZE.sha256`, written before any 11-28 row was built).

## Verdict: NOT SUPPORTED on the null, INSUFFICIENT DATA out of sample

* **The best genome the GA found is no better than a GA finds on data with no information.** Real best fitness 8.68 (raw EV 12.0c on 60 unique games) vs the label-permutation null of 200 full GA reruns: median 10.22, 95th percentile 14.78, max 17.91. **81% of null runs beat the real best fitness; 96% beat its raw EV.** Random search with the same budget (B = 7,914 distinct genomes) reached only 3.00, so the GA is a better optimiser, but of noise.
* **Fresh out-of-sample data is too thin.** Recorder games dated 11-28 (the day the sealed block opened; 25 complete games, DELSTON-NCAT excluded) give each frozen candidate only 1-5 games (1, 2, 1, 2, 1); the rule requires >= 40. No OOS verdict is possible and none is claimed. The only candidate with a loss, #4 (broad: 272 DEV games), traded one OOS game and lost 75c.
* Walk-forward inside development did not rescue it either (below).

## Table to trade from (the five frozen genomes; DEV is where they were selected, so it is optimistic by construction)

| # | Window | 1H scoring surprise | Pace gap | Required acceleration | NO bid (c) | Spread cap (c) | Moneyness | Dislocation (c) | Margin | Exit | DEV unique games | DEV hit +10c / +20c | DEV drawdown (worst bid below entry) | DEV scalp EV / settlement EV (c) | DEV uncertainty | FRESH OOS games, net EV |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 1H12 | any | <= 60% | >= 60% and <= 150% | 75-95 | 10 | any | >= -4 | >= 5 and <= 15 | hold to settlement | 60 | 56% / 13% | 22c (late-game swing 15c) | n/a (hold) / 12.0 | win 100%, SE 0.5c, folds 12, 13, 12, 15, 10 | 1 games, 12.6c |
| 1 | 1H12 | any | <= 60% | >= 60% | 70-90 | 10 | any | <= 0 | >= 0 | hold to settlement | 75 | 99% / 33% | 26c (late-game swing 21c) | n/a (hold) / 13.5 | win 96%, SE 2.1c, folds 15, 13, 13, 10, 16 | 2 games, 12.3c |
| 2 | 1H8 | any | <= 60% | >= 60% | 75-95 | 10 | OTM1/ATM/ITM2+ | <= 0 | >= 0 and <= 5 | sell +20c | 79 | 61% / 11% | 28c (late-game swing 23c) | 11.3 / 11.6 | win 99%, SE 0.9c, folds 8, 12, 11, 13, 12 | 1 games, 8.8c |
| 3 | 1H12 | any | >= 10% and <= 60% | >= 60% | 75-85 | 10 | any | any | >= 0 | hold to settlement | 78 | 99% / 44% | 29c (late-game swing 24c) | n/a (hold) / 13.7 | win 94%, SE 2.6c, folds 20, 12, 13, 8, 17 | 2 games, 20.2c |
| 4 | 1H12 | any | <= 60% | >= 0% | 75-85 | 10 | any | <= 0 | >= 0 | hold to settlement | 272 | 94% / 51% | 31c (late-game swing 23c) | n/a (hold) / 11.0 | win 90%, SE 1.8c, folds 13, 9, 12, 8, 11 | 1 games, -75.3c |

Read it as a list of what the search liked, not as trades. Nearly all five are the same thing: a **first-half NO (under) at 75-95c** on a strike needing a big acceleration, held to settlement. Hit rates are touches of +10c/+20c gross over the entry bid at any time; "drawdown" is the mean worst NO bid below entry before the exit; the late-game swing is the bid at 5 minutes left minus the lowest bid afterwards (the -$690-in-the-last-minute risk). None of the exit families (take-profit, scale-out, de-risk, time-stop) won a place among the top candidates except a +20c take-profit in #2; de-risk and scale-out were available to the GA and not chosen on net EV.

## Multiplicity controls

* Genomes evaluated: **7,914** distinct in the real run (4,711 met the minimum-games rules); the null runs evaluated 7,665-7,964 each; random search the same B as the real run. 200 null GA reruns, 4 workers.
* Null design: the game-level state fields (pace gap, surprise, margin) are permuted across games inside each window while each game's quotes, price and outcome stay together (price-outcome calibration preserved). This is the "label permutation" in a form whose null is not arbitrarily biased; a literal outcome swap between games breaks price/outcome calibration and would make "best fitness by chance" meaningless.
* Deflation: effective number of trials N_eff = 12 (participation ratio of per-game EV vectors on 500 sampled genomes). The haircut EV - SE*sqrt(2 ln N_eff) = 10.8c is **not informative here**, because the best genome wins 99.7% of its games so its SE is ~0.5c; the null comparison above is the multiplicity-aware number to trust.
* Walk-forward (chronological folds, GA rerun on the earlier folds only):

| Train | Winner on train | Test games | Test EV |
|---|---|---|---|
| folds 1-3 -> fold 4 | 42 games, 19.5c | 0 games | n/a |
| folds 1-4 -> fold 5 | 59 games, 12.5c | 10 games | 11.9c |

Step 1's winner traded zero games in the next fold (its pocket vanished); step 2's traded 10 games (+11.9c, near-certain wins) which is exactly what a narrow lucky pocket looks like.

## What the data does show (diagnostic, post-hoc: a hypothesis for the shadow, not a finding)

Buying NO at a 75-90c bid on any first-half strike (windows 1H16 to 1H4) won more often than the price implies in all five development folds: 1H12 pooled **+4.8c per contract on 804 unique games (95% CI 2.6 to 6.8)**, win 86-90% against an 82c bid; fold means 6.2, 3.6, 7.5, 3.8, 2.9. About half of that is the half-spread (the mid is ~84.5c): assuming a fill at the bid hands the strategy the spread. On the fresh 11-28 games the same buckets were **-8.6 to -14.7c on 22 games** (tiny and one day). The pattern shrinks in the later folds and flips on the only fresh day, which fits an artefact of assumed fills as much as a real tail bias. It needs the prospective shadow, not a trade.

## Late-game risk, and the Delaware State trade

The motivating trade (1,410 NO, 133.5, 61-68c in the first half, +$488, won by one point, -$690 mark in the last minute) fits the table's pattern (first-half NO, held to settlement). The GA's exits did not find a de-risk rule that improved net EV on development: held positions swing 15-24c against the holder in the last five minutes on average (column "late-game swing"), and flattening or trimming before the last 4 minutes pays the taker fee and the spread. Book depth is not in the archive, so "depth collapses" is only proxied by the clock; the recorder has L1 sizes only.

## Limits

Assumed fills (adverse selection ignored); archive exits top-of-book only; 1,410-2,200 contracts could not exit at the touch; foul/bonus state not testable out of sample (omitted from the genome); the earlier EVAL blocks were development folds here; the recorder joined many 11-28 games late, so some windows are missing; N_eff is a rough estimate; one fresh day only.

## Prospective shadow (set up, no orders)

`code/score_oos.py --rebuild` rebuilds the sealed block from the recorder (events dated >= 11-28, DELSTON excluded), refuses to run if the frozen file's hash changed, scores the five frozen genomes with the same fee/entry model and writes every entry and modelled exit to `out/shadow/cand*.csv`. Run it after each recorded slate day; nothing is retuned. I did not schedule it (a standing job needs your OK).

## Files
`SPEC.md`, `code/` (`build.py` panel, `ga_core.py` genome/fitness/exits, `ga_run.py` GA/random search/walk-forward/null/freeze, `score_oos.py`), `out/real.json`, `out/null.json`, `out/wf.json`, `out/frozen_candidates.json`, `out/oos_results.json`, `out/shadow/`.
