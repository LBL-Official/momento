# Does Pinnacle help an NCAAB O/U NO maker? Results (2026-11-29)

Protocol `PROTOCOL.md` (hash in `FREEZE.sha256`, written before outcomes). Code `build_pin.py`, `study.py`, `analyze.py`; tables `out/RESULTS_tables.json`. Replay only: strict fills, local archives, 11-12..11-23, 439 Kalshi games matched to Pinnacle, 137 of them with a LIVE Pinnacle fit at a trading window (live Pinnacle recording is thin before 11-17: the DEV half is small).

## Test 1: does (Pinnacle fair under - Kalshi NO mid) predict where the price goes?
Slope of the 5-minute change in NO mid on the gap (fraction of the gap closed), game-clustered 95% CI: all windows **+0.23 [+0.10, +0.34]**; 1H-LAST +0.36 [+0.14, +0.67]; HT +0.10 [+0.04, +0.16]; 2H-TO1 +0.18 [-0.05, +0.45] (not significant). Typical |gap| is 2.2-2.7c, so a 3c gap closes about 0.8c in 5 minutes (NO mid +0.76c when the gap is >= +3c, -2.0c when <= -3c; in 1H-LAST +2.6c / -2.3c).
So Kalshi does move toward Pinnacle, but the convergence is worth about 1c per 5 minutes, not 5-8c. Bid and ask move together (the gap does not widen or tighten the spread).
Not predicted by Pinnacle but large: after the first 2H TV timeout the NO mid falls on average 1-4c over 5 minutes at every gap level (play resumes and points score): the drift you hold against when you are long NO.

## Test 2: Pin-bid maker, $1000 per quote, 5-minute exit, strict fills
Net per entry (a chosen strike; unfilled = $0), pooled 11-12..11-23, all windows (PIN: 232 entries, 71 fills; control C0 = nearest-50c strike, bid at the touch, no Pinnacle: 362 entries, 171 fills):
| exit | PIN net / entry | C0 net / entry |
|---|---|---|
| +8c maker | -$11 [-18, -4] | -$23 [-33, -15] |
| +12c maker | -$10 [-18, -4] | -$23 [-33, -14] |
| +16c maker | -$10 [-18, -4] | -$23 [-32, -14] |
| at Pinnacle fair | -$11 [-19, -5] | n/a |
| +12c, Pinnacle stop (fair -3c) | **-$7 [-12, -2]** | n/a |
DEV-chosen config per window, EVAL only: HT PIN -$0 (3 fills) vs C0 -$10; 2H-TO1 PIN -$19 [-31, -9] vs C0 -$48; 1H-LAST PIN -$5 [-10, 0] vs C0 -$10; all windows PIN -$9 [-15, -5] vs C0 -$23 [-34, -12]. **Pass condition not met** (EVAL lower bound is below 0 everywhere).
* Pinnacle-based selection **reduces the loss** (about half) and halves the number of fills (31% vs 47% of entries): it avoids some adverse fills. It does not create profit.
* **Size:** the strict-print fill of a $1000 order (median 1,515 contracts at 66c) is a median **102 contracts, 6% of the target**, in 300 s. Passive size at the touch on these markets does not fill; large fills are the moments price runs through the bid.
* Edge at the bid (Pin edge) is not monotone in P&L: <2c -$57/fill (17% winners), 2-4c -$17 (31%), >=4c -$30 (23%).
* Loss per fill is dominated by the 5-minute exit: fees on both legs plus a taker exit at the bid after a fill that came with an adverse move.

## What this does and does not say
* Not shown: a profitable maker rule on these windows. Shown: Pinnacle is a useful filter (fewer bad fills, a small drift signal in the last 1H timeout), not an edge source by itself at these horizons.
* One hypothesis for later, NOT tested (post-hoc, many cuts looked at): when the Kalshi NO price is rich versus Pinnacle (gap <= -3c), the NO price falls 2-4c in 5 minutes in 2H-TO1 and 1H-LAST, so the offer side (sell NO / bid YES) at rich strikes may be the better quote than the bid side. Needs its own frozen protocol.
* Limits: live Pinnacle exists for 28% of windows (DEV period mostly missing); 'live_delay' Pinnacle lines may lag; exit by taker at the bid assumes the bid is there; no queue model beyond through-prints.
