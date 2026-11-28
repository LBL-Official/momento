# Pace-gap reversion at halftime and the first 1H media timeout: results (2026-11-28)

Protocol: `PROTOCOL.md` (sha256 in `FREEZE_PROTOCOL.sha256`, written before any outcome). Data: 833 NCAAB games, schedule dates 11-03..11-23, archived quotes, prints and ESPN receipts (`~/MomentoArchive/ncaab/h2pace`). Code: `study.py`, `analyze.py`; tables in `out/RESULTS_tables.json`. Nothing here is a fill claim beyond the strict/optimistic rules below. The owner's two trades (Kansas 11-27, UCSB 11-27/28) are outside the data and excluded.

"Spread" here = the **pace gap** g = (market-implied 2H rate / observed rate) - 1 (the desk's Gap), since the Kansas trade was S = 52 at the half, line about 134.5: g about +59%.

## Part A
**1. How big is the gap usually?** Halftime (n = 785): median **+11%**, middle half +2% to +23%, 95th percentile +41%; **gap >= +50% in 2.9% of games (23 games in 21 days, about one a day)**, >= +30% in 14.6%, <= 0 in 20%. First 1H TV timeout (n = 816, only about 4-6 game minutes of data): median +15%, 5th-95th pct -22% to +120%; 19.5% are >= +50%, but that is mostly small-sample noise in the observed rate.

**2. How long does it take to reverse?** (g0 >= +50%, "reversed" = g <= +25%.) Halftime: **6 of 23 reverted** before game minute 36; median 41 wall-clock minutes (9.6 game minutes into the 2nd half), IQR 5-12 game minutes. First TV timeout: 126 of 159 (79%), median 12 wall minutes (4 game minutes). **The gap closes because points are scored, not because the market comes down:** at halftime median change in implied total +1.2 and +40 points scored; at the TV timeout +1.7 and +19.5 points. Only 1 of 6 halftime reversions happened before the 2nd-half tip.

**3. What the NO ladder does** (mean cents; n = windows). At the +5 game-minute mark after a halftime gap >= 50%: NO-ITM (NO mid >= 65c) bid +2.6 / ask +3.8; ATM (35-65c) bid +0.7 / ask +6.3; NO-OTM (< 35c) bid +2.1 / ask +6.2 (n = 21-23). At +10 min: mid +5.8 / +6.2 / +7.0. So drift is a few cents up on every strike, the ask moves more than the bid (quotes widen), and the bid, which is what you can sell into, gains the least at the money. At the instant the gap hit +25% (n = 5-6) the ATM NO bid was **down 16c**, because scoring caused it. At the TV timeout the picture is the same direction and smaller (+1 to +2.5c at +5 min).

**4. Is a +50% gap "absurd" (mispriced)?** Final total minus the implied total at the half: gap >= 50%: **+2.95 pts [-2.0, +8.3]**, P(final under implied) 43% (n = 23). Other buckets: gap < 0 +0.2, 0-30% +0.7, 30-50% +1.0. No sign the market over-prices the 2nd-half pace in the high-gap games; if anything they finished higher, with a CI that includes 0. TV timeout: gap >= 50% -1.4 [-3.8, +1.2] (P under 53%); gap < 0: +2.7 [+1.0, +4.6] (market under-prices totals after slow starts: not tested further).

## Part B: the trade (100 NO, strict fills; unfilled = 0)
* **Halftime, gap >= 50%:** 23 windows, 16 DEV (6 filled), 3 EVAL entries with **0 fills**. Best DEV config (TP +20c, no stop): **+$3.82 per eligible window, CI [-0.08, +8.23]** (best of 12, so optimistic). EVAL cannot say anything.
* Fills are rare: 6 of 16 eligible DEV windows, because the resting bid fills only when price trades through it.
* Among those 6 fills with a +12c take-profit and no stop: **5 hit the target, 1 time exit, mean +$9.59 per fill**. With a 10c stop **5 of 6 are stopped out (mean -$12.4)**: the bid series is thin and spiky (worst bid drawdown median -36c, best excursion median +35c), so a hard stop destroys it. This is the opposite of the Kansas experience (max drawdown 7c).
* **Controls, same rule at gap 0-50%:** DEV -$1.66 per window, EVAL -$0.92; all halftime windows: DEV -$2.45 (best config), EVAL -$0.92 (CI [-1.7, -0.11]). With the gap condition removed the trade loses.
* **First TV timeout:** negative everywhere: gap >= 50% DEV -$2.18, **EVAL -$5.01 [-8.5, -1.7]**; controls -$2.4 to -$5.5.

## What this means
1. The Kansas setup (halftime gap >= 50%) is a **rare** event, about one game a day, and only about 1 in 3 of those lets a passive bid fill.
2. The market does not systematically come down: gaps close via scoring. The trade works when the 2nd half starts slow, which is a pace bet.
3. The conditional result is encouraging but tiny (6 fills; 5 of 6 hit +12c; the control with no gap condition loses), and the selection of the exit was on the same 6. **No pass: EVAL has 0 fills.** It needs forward data. The ladder recorder (`~/MomentoArchive/momento-ncaab/ladder`) captures every live game from 11-26 on; the rule above can be scored prospectively, untouched, on its halftime windows (about 1 eligible game per day, so roughly 30 days for 30 windows).
4. Do not size by Kansas: 972 contracts at 52c; the sim's 100-lot assumes no queue priority and no market impact.
