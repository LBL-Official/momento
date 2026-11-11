# FASTPUCK Goal Shock V1: executive report (2026-11-11, written before the first live game)

**Status: the engine, tracker, ledger and terminal are built and running locally; there are NO measured findings about the edge yet.** The first slate (6 games, puck drop
00:00Z) had not started when this was written, no synchronized Pinnacle/Kalshi hockey data exist, and the earlier football/soccer datasets do not transfer to NHL contracts.
Nothing below claims profitability. The three questions stay open and are answered independently from the recordings:

| Question | Measured by | Status |
|---|---|---|
| A. Can the target event be recognised before ESPN? | `espn_minus_pin_s` on A_TARGET shocks (`pinnacle_kalshi_lead_lag.csv`), detector precision/recall at 3/5/7 pp (`goal_detector_metrics.csv`) | no data yet |
| B. Does Pinnacle lead Kalshi, repeatably? | `kalshi_minus_pin_s`, `pin_first` on our receipt clock; matched controls (`matched_control_comparison.csv`) | no data yet |
| C. Does a passive NO bid capture positive net EV before convergence? | fill-adjusted ledger on production prints per exit policy (`markouts_and_settlement.csv`, `bot/ledger.jsonl`) | no data yet |

## What exists and was verified (tests: 22 Rust, 2+ Python, all passing)
- **Contract mapping.** KXNHLGAME is a two-outcome winner market (OT/SO included); Pinnacle `num_0` money line is the same outcome and is de-vigged two-way. Fair NO of the opponent = 1 - P(opponent wins) = Pinnacle's underdog fair. Buying NO of the opponent = post-only ASK at YES price `1 - NO price`; verified on the Kalshi demo host (`outcome_side=no`, `no_price = 1 - yes_price`; test order cancelled). A three-way soccer mapping (draw inside NO) is NOT implemented because NHL has no draw.
- **Pricing.** Fee-aware cap (assumed maker 1.75% x p(1-p), rounded up to the cent per order), explicit net-edge and buffer, never at fair; A/B/C quote policies computed and logged for every candidate; post-only = strictly below the NO ask (tested); missed opportunities are recorded, never converted to a taker.
- **Execution and ledger.** Shadow fills and exits from production trade prints with configurable latency (default 300 ms), queue ignored (optimistic); four passive exit policies simulated in parallel; final ledger per game: net P&L after fees on both legs per policy, plus hold-to-settlement, with partial fills and unfilled exits carried to settlement; demo orders optional; reconcile on start; stage machine with ACK_UNCERTAIN/REJECTED/PARTIAL; stale-feed cancels.
- **Recording.** 1 Hz tape (ESPN score/clock/age, Pinnacle fair + receipt time + live score if supplied, Kalshi bid/ask/size both teams), every Pinnacle shock >= 3 pp (the control sample), every ESPN score change with category, markouts at 1/5/10/30/60/180 s.
- **Terminal.** Games, Pinnacle shock, divergence, execution/latency/P&L, ledger, and a timeline + replay of any recorded game (checked on a synthetic tape: Pinnacle step, lagging Kalshi series and event markers render; real tape appears from puck drop).
- **Pinnacle freshness today:** the ingestor reports provider data age ~1 s for the live board (X-Data-Age-Ms) and polls every 0.5 s; both SSE streams are open. That bounds how early Pinnacle's price can be seen locally; it is not a lead measurement.

## Exact gaps (engineering vs hypothesis)
1. **Kalshi order-book resolution (engineering).** Public REST at 1 s: no WebSocket book, so sub-second reaction, queue position, suspension/reopen and depth beyond the top level cannot be observed. A real answer to "does a passive bid fill before convergence" needs a Kalshi WebSocket book + trade capture for KXNHLGAME (needs a production READ key; if done in the cloud, an AWS volume/cost estimate comes first). Until then simulated fills are an optimistic upper bound.
2. **Pinnacle channels (engineering).** The REST board is used; the SSE `ld` / `dz` drop channels are recorded raw by the ingestor but not parsed into separate series. Whether hockey frames carry a live score (`pin_score`) is logged but unconfirmed.
3. **Pregame line (engineering).** Needs the engine running before the game starts (it is, as a launchd agent).
4. **Historical replay (data).** No historical synchronized Pinnacle/Kalshi hockey exists; replay works over everything recorded from now on. There is no end-to-end tick replay harness yet (unit-level tests only).
5. **Not implemented:** ML classifier (gated until the catalog, controls and rule-based detector have data), time-based and divergence-closed exits, three-way soccer mapping, parsing queue information.
6. **Fees** are assumed, not read from the exchange; the demo host's fees may differ. The reduce-only passive exit order is untested on demo (no position existed to test it with).

## Ranked next steps (no threshold tuning on results)
1. Let tonight's and the following slates record; run `run_all.sh` daily; read `goal_detector_metrics.csv` and `pinnacle_kalshi_lead_lag.csv` first (A and B), then the ledger (C).
2. If B is positive but fills are the constraint, request approval for a Kalshi WebSocket book capture before anything else.
3. Only with a few dozen A_TARGET events and controls: fit the transparent threshold detector's improvement (logistic/GBM) with match- and time-grouped splits, judged on detection latency and incremental executable opportunities, not AUC.
