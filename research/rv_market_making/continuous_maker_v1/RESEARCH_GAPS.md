# What the earlier research did not model

Reviewed: `research/rv_market_making/v1/` (convergence study, 14 hypotheses), `joint_distribution_v1/` (baskets,
arbitrage scan), the archive's normalized tables and raw tape description, the game-state feed. Each gap below
states what was missing, what this study measured instead, and where.

| # | Gap in the earlier work | Why it mattered | Measured here |
|---|---|---|---|
| 1 | Orders were placed only **after** a residual crossed a threshold | The mispriced leg is the one nobody sells at that moment, so fill rates of 1–2% said little about a quote that was already resting | Continuous quoting engine; fills labelled by whether the order rested before the residual formed (`MAKER_POLICY_REPORT.md`) |
| 2 | Nobody measured what **real** resting orders earned | Every public print is a maker's fill. Its later value needs no queue model | 109,887 team-total prints, 39,042 contracts per game: `MICROSTRUCTURE_REPORT.md` §2 |
| 3 | The queue rule "back of the displayed size, nobody ahead cancels" (BASE) | On team totals 99.8% of the size that leaves an unchanged best level is cancelled, not traded. BASE is far more pessimistic than reality about position, and nothing in the archive says how pessimistic | Audit §D; three fill rules reported everywhere; the decisive numbers are from real prints |
| 4 | The optimistic rule (OPT) in `jd/sim.py` | The book row that reflects a trade arrives about 0.1 ms **before** the print, so a size drop was counted as a cancellation ahead and then the print was subtracted again | Audit §C. This module caps the queue only at decision times, before the step's prints |
| 5 | Prints were compared with the contemporaneous book | For the same reason 14–28% of prints look "inside" or "through" the preceding book row. Only the comparison print price vs **order** price is safe | Audit §B. Both simulators use order price; no result depended on the artefact |
| 6 | "Fill" lumped two different events | A print at the displayed touch and a print through a touch that had already gone are different trades with different economics | `MICROSTRUCTURE_REPORT.md` §3: at the touch +0.3¢, through +3.4¢ |
| 7 | Hedges were mandatory and simultaneous | Team totals and total/margin fill at very different rates; the complete basket was the wrong unit | Inventory-level accounting; maker hedges only after a fill; `INVENTORY_RISK_REPORT.md` |
| 8 | Fair value = a five-parameter normal joint fit (χ²/dof 7.7) | Buying deviations from a misfitting curve is buying model error | Distribution-free ladders and a convolution reference (`JOINT_VALUE_REPORT.md`) |
| 9 | The 14% width premium of team-total ladders was never checked against outcomes | It could be mispricing or model shape | Calibration by ladder and price bucket; width variable in fill-conditioned regressions |
| 10 | Divergence was measured only in points | The tradable quantity is cents on a specific contract after a fill | Five divergence variables scored on fill-conditioned returns |
| 11 | Decisions every 15 s, one latency | A quoting strategy lives on reaction time | 1 s decisions, 0.5 s order latency, 5 s sensitivity |
| 12 | Control episodes in `jd/engine.py` are seeded with Python's `hash()` | String hashing is salted per process, so the matched-control rows of the earlier report are not reproducible run to run (the signal rows are) | This module seeds placebos with crc32 of the game key; the earlier controls should be regenerated before being quoted again |
| 13 | Six "unseen" games were read as a forward check | They have now been inspected | Treated as exposed here. No forward claim is made |
| 14 | Mid as the mark in 7¢-wide books | A position bought at the bid cannot be sold at the mid | Settlement P&L is reported next to every mark-out |

## Still not measurable from the archive

* **Order identity.** Kalshi's public feed has no order ids. Queue position among orders at one price cannot be
  reconstructed from any passive capture.
* **Who the takers are.** 59.6% of prints are for fractional contract sizes and 19% of team-total volume is in
  prints of 1,000 contracts or more. If part of that flow is negotiated (request-for-quote), a resting order cannot
  reach it. The archive cannot tell.
* **Reaction of other makers** to a quote of ours, and our own market impact.
* **Depth beyond the best level.** The raw tape holds per-level deltas; the normalized tables used here keep only
  the top level (plus a 3-level size sum on older partitions). Not needed for joining or improving the touch;
  needed for resting behind it.
