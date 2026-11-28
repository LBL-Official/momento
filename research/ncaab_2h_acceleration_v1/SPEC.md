# SPEC (frozen 2026-11-28, before any per-cell result was read)

Question: after a low-scoring first half, at what required scoring acceleration, NO entry price and strike does buying NO on a
KXNCAAMBTOTAL ladder return a repeatable 10-20c per contract (entry assumed filled)?

## Data and splits
* DEV  = archive schedule dates 2026-11-03 .. 2026-11-17 (+ UCSB-Lehigh 2026-11-27 as a worked example only; it is not in the panel).
* EVAL1 = archive dates 2026-11-18 .. 2026-11-23. DISCLOSURE: the sibling study `research/ncaab_h2_pace` already read these dates for a different
  rule and a different question (it declared them spent for that idea). They are untouched for THIS study's candidate (nothing here was fitted on them) but
  they are not fresh to the owner. Treated as second-use.
* EVAL2 = ladder-recorder dates 2026-11-26 .. 2026-11-28 (`~/MomentoArchive/momento-ncaab/ladder`, 2 s snapshots with ESPN score/clock stamped on
  each record). Never analysed before this study except the UCSB-Lehigh game. UCSB-Lehigh is excluded from EVAL2.
* 2026-11-02 has no totals quotes. 2026-11-24/25 are absent from both sources (archive ends 11-24, recorder starts 11-26).
* Primary evaluation = EVAL1 + EVAL2 pooled by unique game; each reported separately too.
* Nothing selected on DEV is re-tuned after an evaluation date is read. One candidate is frozen in `out/candidate_frozen.json` (sha256 in `FREEZE.sha256`).

## Windows (two separate receipt-timed snapshots per game)
* HALF: first receipt of the end-of-first-half scoreboard state (archive: `panel/states` HALF t_dec; recorder: first record with period 1 clock 0:00 or period 2).
* TO1: first official 2H media timeout. Archive: receipt of the first "Official TV Timeout" play in the 2H with 10 <= minutes-left <= 19.6.
  Recorder (no play feed): a PROXY = first 2H clock stall >= 75 s at clock <= 16:30, decision time = stall start + 30 s. Flagged everywhere EVAL2/TO1 is used.
* S, T at the window are the scoreboard receipt at/before the decision time; T = regulation minutes remaining (clock). First-half rate = H1/20 always.

## Entries
Every strike with a first valid, fresh (quote age <= 60 s), two-sided (bid < ask) snapshot within 120 s of the window time; strike not already beaten.
No selection of one strike per game; all retained. Prices are NO side: bid = 1 - YES ask, ask = 1 - YES bid. Primary entry = NO bid (maker fee), sensitivities
= midpoint (maker fee) and ask (taker fee). Fees: maker 0.0175 p(1-p), taker 0.07 p(1-p), per 100-contract order rounded up to the cent. Exits sell into the NO
bid (taker fee). Settlement holds to the final total including overtime, no exit fee.

## Measurements
points_needed = max(0, floor(K)+1-S); first_half_rate = H1/20; required_rate = needed/T; acceleration = required/first_half_rate - 1 (percent).
gap_usual = required_rate - usual remaining rate (mean of earlier games' (regulation total - S)/T at the same window).
First-half scoring: (a) absolute = H1 and its percentile among earlier games; (b) surprise = H1 - expected H1, expected H1 = expanding OLS of H1 on the pregame
total (`panel/games.pre_total`, the Kalshi-derived pregame close) using strictly earlier dates only (no first-half line archived). Low-scoring cutoffs
are quantiles of DEV surprise / DEV H1. Spread (c) and acceleration (%) are separate fields everywhere.

## Paths and outcomes
5-second blocks of the NO bid (max / min / last) from entry to the end of the game. Targets +5/+10/+15/+20 c NET (exit bid minus taker fee minus all-in entry cost).
Target hit rate = share of ALL entries reaching the target (unreachable targets, those needing an exit above 99c, stay in the denominator and are counted).
Scalp EV = mean net exit proceeds - all-in entry cost for "sell at the first executable net target, else exit at deadline" (deadline = next official timeout,
or 5 wall minutes, separate policies). Settlement EV = payout - all-in cost (OT included). Reported per unique game (entries averaged within game, games equal weight);
game-clustered bootstrap 95% intervals (2000 resamples).
Exit depth: the archive stores top-of-book prices only, so every archive exit is flagged "top of book only"; recorder days carry L1 sizes (used for the worked example).

## Candidate search (DEV only)
Grid: window {HALF, TO1} x surprise cut {none, <= DEV q25, <= DEV q10} x acceleration {lower bound -10..+60 step 10, width 20pp or open} x NO bid band
{[40,60),[50,65),[60,75),[65,80),[70,85),[75,90),[60,80),[50,80)} x moneyness {any, ITM (atm_offset>=1), ATM-or-OTM} x policy {NTO or 5m deadline x target 10/15/20, settlement}.
Spread <= 10c. A cell needs >= 40 unique DEV games and >= 150 entries. Score = mean per-game net EV - 1 clustered SE. The top score is frozen even if it is not positive;
the DEV score distribution (share of cells with score > 0) is reported as the multiplicity check. Result is allowed to be "no stable threshold".
