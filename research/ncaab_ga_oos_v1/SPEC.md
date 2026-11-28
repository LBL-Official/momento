# SPEC: genetic search for an out-of-sample edge on live NCAAB under (NO) trades (frozen 2026-11-28 before any GA run)

Purpose is honesty about overfitting, not finding a number. Earlier studies (`ncaab_2h_acceleration_v1`, `ncaab_pace_gap_ladder_v2`) found no stable edge; this
search is expected to find in-sample "edges" and must be judged against a null of equal flexibility. Research only: no orders, no demo/production writes.
Motivating trade (in-sample example, excluded from every sample): Delaware State at NC A&T 2026-11-28, 1,410 NO on 133.5 bought in the 1st half at 61-68c,
held to settlement, +$488, won by one point, mark -$366 early and -$690 in the last minute.

## Data
Reused loaders (`momento-ncaab/replay_mm/data.py`, `ncaab_2h_acceleration_v1/code`), fee model of `momento-ncaab/calc.py` (maker 0.0175 p(1-p) at the entry bid, taker 0.07 p(1-p) on every
sell into the bid, ceil to the cent per 100-contract order, settlement no fee), entry = the NO bid at the first valid, fresh, two-sided snapshot at or after the window time, assumed fully filled.
DEV = archive schedule dates 2026-11-03..11-23 plus recorder games dated 11-26/27 (the earlier EVAL1/EVAL2 blocks are now development folds). Five chronological folds by date (balanced by unique games).
Games dated >= 2026-11-28 are SEALED: the development builder refuses them. Fresh OOS = recorder games dated 11-28 onward (recorder is live), excluding the DELSTON-NCAT game; they are built and read only after the candidates are frozen.

## Windows (clock-based, first scoreboard receipt; identical rule for archive and recorder)
1H16, 1H12, 1H8, 1H4 (first receipt with 1st-half clock <= 16:00 / 12:00 / 8:00 / 4:00), HALF (1st-half clock 0:00), 2H16, 2H12, 2H8. (The earlier official-timeout windows are not used: the recorder has no play feed.)

## Genome (all fields discrete)
Entry: window; pace-gap band [lo, hi] (desk definition g = ((I-S)/left)/(S/e) - 1, I = 50% crossing of the YES-mid ladder over fresh two-sided strikes, spread <= 15c, >= 3 strikes); per-strike required-acceleration
band (((floor(K)+1-S)/left)/(S/e) - 1; a SEPARATE field from the gap and from the bid-ask spread); first-half scoring surprise cutoff (pace-adjusted in the 1st half: S - expected_1H*e/20; expected 1H = expanding OLS of 1H points on the
pregame total, earlier dates only; surprise-gated genomes cannot trade games with no pregame total); NO bid band; bid-ask spread cap (c, separate field); moneyness set of {OTM2+, OTM1, ATM, ITM1, ITM2+} (atm_offset frozen at entry);
neighbor-strike dislocation band (NO mid minus the leave-one-out neighbor-implied NO value, cents; monotone fit by running minimum of YES mids over fresh neighbors, linear interpolation, needs a neighbor on each side); |score margin| band.
Foul/bonus state is NOT in the genome: the archive has fouls only at HALF/TVTO anchors and the recorder has no play feed, so it cannot be tested out of sample.
Exit: hold to settlement | take-profit at +{10,15,20,25,30}c gross over the entry bid | scale out a third or half at NO bid >= {85, 88, 90}c while >= {5, 8} regulation minutes remain |
de-risk: flatten or trim half at the first scoreboard receipt with <= {8, 6, 4, 3} regulation minutes left (taker at the NO bid; book depth is not in the archive, so "depth collapse" is proxied by the clock) | time stop at {15, 30, 60} wall minutes.
Exits are checked on 10-second blocks of the NO bid; take-profit and scale-out fill at their limit, de-risk and time-stop at the block-end bid. Position fractions are tracked per genome; unsold remainder follows the full-exit rule or settlement (OT included).
Metrics reported separately: scalp EV (net EV of genomes with a non-settlement exit, as a policy), settlement EV (same entries held), drawdown (mean worst NO bid below entry before exit, cents), late-game swing (bid at 5 min left minus the lowest bid after), hit rates (touch +10c/+20c).

## Fitness (DEV only, per unique game)
Equal weight per unique game (entries of one game in the genome's window averaged first). fitness = EV_net - 1.0*SE_games - 0.5*std_across_folds - 0.05*mean_adverse_c - 2.0*concentration - 0.15*n_active_genes (c per contract),
concentration = largest single game share of sum |game EV|. Hard minimums: >= 60 unique games overall and >= 8 in every fold with data and >= 4 folds with data, else fitness = -1000 + games/1000.
GA: population 200, 40 generations, tournament 3, uniform crossover, per-gene mutation 8%, elitism 5, 10% random immigrants, fitness cached by genome. Budget B = the number of distinct genomes evaluated.

## Multiplicity and nulls
1. Log B and the number of distinct entry-sets. 2. Random-search baseline with the same B. 3. Label null: the game-level state fields (pace gap, surprise, margin) are permuted across games inside each window (keeping each game's quotes, price and outcome together,
so price-outcome calibration is preserved; a literal outcome swap would break it and make the null arbitrarily biased). The whole GA is rerun (same B) on >= 100 permutations; report where the real best fitness and the real best raw EV fall.
4. Deflation: EV - SE*sqrt(2 ln N_eff), N_eff = participation ratio of per-game EV vectors over a 500-genome random sample of evaluated genomes; also the null p-value. 5. Walk-forward: GA on folds 1-3 -> frozen winner tested on fold 4; GA on folds 1-4 -> winner on fold 5.

## Freeze and OOS
Final GA on all folds; top 5 genomes distinct by entry overlap (Jaccard < 0.5), written to `out/frozen_candidates.json` with sha256 in `FREEZE.sha256` BEFORE any 11-28 row is built. Evaluate once on the fresh block with the same fee/entry model; verdict rule:
SUPPORTED only if a candidate's OOS net EV > 0 with game-clustered 95% lower bound > 0 on >= 40 unique OOS games AND the DEV best fitness lies above the 95th percentile of the null; INSUFFICIENT DATA if < 40 OOS games for every candidate;
otherwise NOT SUPPORTED. Insufficient data triggers a prospective shadow (`code/score_new.py`, frozen genomes, re-run on each new recorder day; records entries and exits, no orders).
Entries assume fills; passive fills were adversely selected in prior studies, and a 1,410-2,200 contract size cannot exit at the touch.
