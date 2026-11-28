# SPEC: pace-gap reversion on the NO ladder after low-scoring first halves, with exits and layering (frozen 2026-11-28 before any result)

Why a second study: `ncaab_2h_acceleration_v1` measured a per-strike "required acceleration". The desk and the Kansas / UCSB trades use the market-wide **pace gap**
(`research/ncaab_pace_gap_reversion/PROTOCOL.md`): g = [(I - S) / left] / [S / e] - 1, I = market-implied final total (50% crossing of the YES-mid curve over
fresh two-sided strikes with spread <= 15c, age <= 60 s, >= 3 strikes), S = score, e = elapsed regulation minutes, left = 40 - e. This study uses that definition.
Kansas: S = 52 at the half, I ~ 134.5, g ~ +59%. UCSB (halftime S = 56) is computed from the recorder in the report. Both games are examples only, in no sample.

## Data and splits
DEV = archive dates 2026-11-03..11-17 (all selection). EVAL1 = archive 11-18..11-23. EVAL2 = ladder-recorder games dated 11-26/27 (UCSB-Lehigh, Villanova-Kansas excluded).
DISCLOSURE: no untouched data exist. EVAL1/EVAL2 aggregate tables were seen in `ncaab_2h_acceleration_v1` (different question) and the sibling pace-gap study read
gap distributions on 11-03..11-23. Nothing below is fitted on EVAL1/EVAL2, but they are second-use; the recorder stopped 2026-11-28 10:45Z, so the prospective set starts
at the next recorded day (re-run `evaluate.py` unchanged).

## Windows
HT: first scoreboard receipt of the halftime state (T = 20). TO1: first official 2H media timeout (archive: Official TV Timeout receipt; recorder: clock-stall proxy, flagged).
Gap is computed at the window from the I and S at the window time. TO1 gap, primary = desk gap (observed rate S/e over the whole game); secondary = reference to the
first-half rate H1/20 (kept as a separate field `gap_h1`). Spread (bid-ask, c) is a separate field everywhere and never mixed with the pace gap (%).

## Low scoring (learned on DEV only)
`low_abs`: H1 <= DEV 25th percentile (63). `low_sur`: H1 minus expected H1 <= DEV 25th percentile surprise (-7.5; expectation = expanding OLS of H1 on the pregame total, earlier dates only).
Controls: all windows and non-low windows.

## Entries (assumed filled; fills are a separate follow-up)
Every strike with a valid two-sided snapshot (first within 120 s of the window; spread <= 10c; not already beaten), NO bid in the cell's band, entry at the NO bid (maker fee),
sensitivities at mid / ask. All qualifying strikes are kept. Moneyness frozen at entry: atm_offset = ladder steps from the strike nearest 50c NO mid (OTM < 0, ATM 0, ITM > 0).
Layered baskets = equal contracts on a set of strikes of one game, scored as the game-level mean: ATM; OTM1; ITM1; ATM+OTM1; OTM1+ATM+ITM1; whole band ("ladder").

## Exits (per entry, net of fees, on 5-second blocks of the NO bid; stop is checked before take-profit inside a block; stop fills at the block's low, never better than the stop)
TP (gross cents over entry bid, maker-style limit credited at the limit): 8, 12, 16, 20, 25, none. Stop (taker at bid): none, 8, 12, 20. Deadline: 15 wall minutes, next official timeout, settlement.
Pace-gap reversion exit (taker at the bid when the live gap falls to <= 25%, or to <= half of the entry gap), with stop none/12 and TP none/16, deadline settlement.
Live gap uses the forward score, clock and ladder median on the same receipt clock. Hold to settlement (OT included) is the benchmark. Exit sells use the NO bid with the taker fee.

## Volatility of the spread
At each window: vol_med = standard deviation of 1-minute changes of I over the 10 wall minutes before the window (pts), and mkt_sd = (q75 - q25)/1.349 of the ladder-implied
distribution at the window. Terciles are DEV-learned. Reported as conditioners (EV, drawdown, hit rate by tercile); one pre-declared use: skip the top tercile.

## Candidate search (DEV only) and freeze
Grid: window {HT, TO1} x population {low_abs, low_sur, either, all} x gap floor {>= 0, 15, 30, 45}% x NO bid band {[25,35),[30,40),[35,45),[40,50),[30,50),[45,60)} x basket (6) x exit (about 80).
A cell needs >= 30 unique DEV games and >= 100 entries. Score = mean per-game net EV - 1 clustered SE. Frozen: P = top score; S-STOP = best cell with a stop; S-REV = best cell with the gap-reversion exit;
S-LADDER = best cell whose basket is the 3-strike layer or the whole band. Four candidates are scored once on EVAL1, EVAL2 and pooled; a single pass needs to clear a 1/4 Bonferroni lens.
Reported with game-clustered bootstrap 95% intervals, equal-game weights, best-game share, DEV-vs-EVAL replication of the top 200 cells. "No stable rule" is an allowed answer.
Not claimed: ladder paths are not fills; archive exits are top-of-book only (no sizes); a 972- or 2,200-contract position cannot exit at the touch.


Amendment (same day, after the DEV grid, before any evaluation row): a fifth candidate, `lowscoring` = best DEV cell whose population is low_abs / low_sur / either, is frozen in out/candidate_frozen.json so the owner's hypothesis is tested directly; Bonferroni lens 1/5.
