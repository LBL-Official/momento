# Reconciliation of two denominators (existing outputs only; frozen rules unchanged)

## A. Pace-study EVAL (Nov 18–23), 16:00 state

| Figure | Rows that produced it | Count |
|---|---|---|
| 243 quoted games | EVAL games whose 16:00 state had ≥1 strike with a valid quote (both sides, spread ≤ 10¢, age ≤ 60 s); one row per game = strike nearest 50% | 243 |
| −4.3¢ taker | the **all-primary benchmark**: every one of those games that also had a taker quote ≥ 2 s after the decision, buy NO at that ask, taker fee, hold | 242 games, mean -4.26¢ |
| 3 qualifying trades | the frozen rule **U1** (z ≥ 1 and raw acceleration ≥ 30%) inside those 242 rows | 3 games, mean +5.30¢ |

So −4.3¢ is **not** the rule's result: it is buying the 50% strike in every game. The rule itself fired 3 times.

The three U1 trades:

| sched_date   | title                      | ticker                           |   clock_s |   S |   H |   raw_accel |     z |   p_under_mkt |   no_ask_taker |   no_bid_maker | under   |   net_taker_c |   net_maker_bench_c |
|:-------------|:---------------------------|:---------------------------------|----------:|----:|----:|------------:|------:|--------------:|---------------:|---------------:|:--------|--------------:|--------------------:|
| 2026-11-18   | Brown at Holy Cross        | KXNCAAMBTOTAL-26NOV18BRWNHC-171  |       955 |  78 |  93 |       0.804 | 2.83  |          0.94 |           0.99 |           0.89 | True    |          0.93 |               10.82 |
| 2026-11-18   | Coppin St. at La Salle     | KXNCAAMBTOTAL-26NOV18COPPLAS-158 |       950 |  84 |  74 |       0.345 | 1.344 |          0.89 |           0.92 |           0.86 | True    |          7.48 |               13.78 |
| 2026-11-18   | Louisiana at San Francisco | KXNCAAMBTOTAL-26NOV18ULLSF-148   |       960 |  71 |  77 |       0.627 | 2.282 |          0.9  |           0.92 |           0.88 | True    |          7.48 |               11.81 |

## B. Media-timeout selection: what the 'edge' measures

Implemented (`mto_models.py` `select`, also `primary16.py`): **edge = P_under(source) − NO bid − maker fee**, trade if ≥ 3¢, one max-edge strike per game in the 25–60¢ band. Because NO bid = 1 − YES ask and market P(under) = 1 − mid, edge = **(P_source − P_mkt) + (YES ask − mid) − fee = model-vs-mid + half spread − fee**. For the market control P_source = P_mkt, so its edge is half the spread minus the fee: it is ≥ 3¢ whenever the spread is wide enough. The label 'edge<0 always' was **wrong**; the 41 market-control signals are wide-spread strikes.

| source         |   signals (frozen rule) |   mean edge ¢ |   of which model−mid ¢ |   of which half-spread ¢ |   fee ¢ |   mean spread ¢ |   share of edge from half-spread |   signals if edge vs MID |   signals if edge vs taker ASK |   under (frozen sel.) |   mkt P(u) (frozen sel.) |
|:---------------|------------------------:|--------------:|-----------------------:|-------------------------:|--------:|----------------:|---------------------------------:|-------------------------:|-------------------------------:|----------------------:|-------------------------:|
| challenger     |                     163 |         8.015 |                  7.304 |                    1.135 |  -0.424 |           2.27  |                            0.109 |                      143 |                             97 |                 0.509 |                    0.49  |
| baseline       |                     132 |         6.599 |                  5.954 |                    1.068 |  -0.424 |           2.136 |                            0.121 |                      103 |                             65 |                 0.508 |                    0.497 |
| market control |                      41 |         3.911 |                  0     |                    4.317 |  -0.406 |           8.634 |                            1     |                        0 |                              0 |                 0.293 |                    0.444 |

Reading: for the market control every cent of 'edge' is spread (its 41 signals have an 8.6¢ mean spread). For the media-timeout models the spread is a minor part (~11% of the pre-fee edge; most selections survive an edge measured vs the mid, about 60% survive vs the taker ask). 'Edge vs mid' (model disagreement only) and 'edge vs taker ask' (what a taker must beat) are reported for information; the frozen Nov 25+ rules are not changed by this file.


Note on A: the three U1 trades were deep under favourites (market P(under) 0.89–0.94, NO ask 0.92–0.99). In those games no strike near 50% had a valid quote at 16:00, so the 'strike nearest 50%' was a ~90% strike. They are not 25–60¢ trades.


PRIMARY16 (dev games, frozen coefficients, strike nearest 50%): 100 of 805 games pass edge ≥ 3¢; mean edge 4.37¢ = model−mid +0.78¢ + half-spread 3.99¢ − fee 0.40¢. With edge measured vs the mid, 0 games would pass.
