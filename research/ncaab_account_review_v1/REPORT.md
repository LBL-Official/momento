# Account review: manual NO trades on NCAAB totals (read-only; no orders)

Source: production account fills and settlements via signed GETs (`code/pull.py`), 2026-10-01 to 2026-11-29. NCAAB totals appear only from 2026-11-24 on: **19 markets in 11 games, all manual (no bot client ids), all maker fills.** Ledger per ticker and per game: `out/ncaab_totals_ledger.csv`, `out/ncaab_totals_by_game.csv`. Games, spreads and the NBA/MLS markets in the account are not analysed here.

## Result
* **11 settled games, +$2,368 net of fees** (stake $7,352, +32% on stake); 9 winning games, 2 losing (BCUCF -$191, OKLAPUR -$91). Mean +$215 per game, median +$216, SD $238; largest game (UCSB-Lehigh +$550) is 21% of gross profit.
* The two losers include a 200-contract YES (over) buy at 55c (-$111) and the BCUCF ladder (NO 120/125, partly sold) -- i.e. you do sometimes trade the over and exit early.

## Is that more than luck?
* Zero-edge benchmark: each contract wins with probability equal to the price paid. Expected P&L = -fees; SD of the 11-game total about $1,850 (hold-to-settlement approximation, which overstates it where you sold early). **Gross P&L $2,548 is z = 1.4 (about a 9% one-sided p-value).** Suggestive, not significant.
* Sign test: average entry 57.7c, so a game profits about 58% of the time under zero edge. P(9 or more of 11 profitable games) = **9%**.
* A naive bootstrap of the 11 game P&Ls gives a 95% interval of +$77 to +$346 per game. With 11 skewed observations that interval is too narrow to trust; the price-based z above is the honest number.
* Power: with a per-game SD of about $240 and about 670 contracts a game, you need roughly **130 games to detect a 5c-per-contract edge**, 800+ for 2c, about 35 for 10c. At about two games a day that is two to three months for 5c.

## What the fills look like (41 buy fills matched to the 2 s ladder recorder, 11-26 onward, 7,886 contracts)
* Spread at your fill about 1.6c; you bought **0.5c below the best bid** on average (contract-weighted), 1.2c under mid. You trade tight books, unlike the wide-spread entries in the late-game study.
* After your fills the NO bid fell: -0.3c at 30 s, -2.8c at 1 min, **-6.2c at 3 min, -9.5c at 10 min** (contract-weighted). Your P&L is not coming from price moving your way after the fill; it comes from the NO side winning at settlement more often than the price implied in this sample (contract-weighted entry 57.7c; 9 of 11 games profitable).
* So the same adverse-selection pattern as in the studies is present in your fills; the wins are settlement outcomes in a small sample.

## What this does and does not say
* It does **not** show an edge, and does not rule one out. Eleven games, six days, one stretch of slates.
* Everything I could test mechanically (pace gap, fixed late-game rules, GA search, endgame model) showed no stable edge, so if you have one it is probably in the discretionary part: which game, which strike, when you step in and when you sell early. That part can be measured only with more of your trades (and the entry state at each: score, clock, ladder).
* Entry state is recoverable from the recorder for 11-26 onward; for 11-24/25 trades (MISSBYU, APPYALE, UVAMARQ, the biggest winners early on) the recorder had not started.
