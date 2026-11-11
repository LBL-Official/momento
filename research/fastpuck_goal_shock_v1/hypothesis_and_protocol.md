# FASTPUCK Goal Shock V1 (NHL): protocol, written 2026-11-11 (supersedes research/nhl_goal_shock_v1)

SHADOW / DEMO ONLY. Decisions use PRODUCTION public Kalshi quotes; orders go to the Kalshi DEMO host; the demo book is not a market, so demo fills are API
mechanics, not evidence. Frozen before any prospective sample: parameters in `divergence/nhl-h2/src/rules.rs` (tests in the same file). Parameter changes
need a new version tag; do not tune on shadow results.

## Thesis (owner, 2026-11-11)
1. Pinnacle is potentially faster at price discovery.
2. Kalshi may temporarily retain prices reflecting the previous game state.
3. We detect the Pinnacle repricing before Kalshi fully converges.
4. We post maker-only NO bids against the opposing team.
5. We attempt to capture convergence through passive exits.

## Hypotheses (judge separately; H1 or H2 true does not imply H3)
- **H1 price discovery:** after a pregame-closing-line underdog goes from +1 to +2 goals, Pinnacle's live fair moves before Kalshi's quotes (our receipt clock).
- **H2 executability:** the divergence lasts long enough for a post-only bid to be filled (timestamps, latency, queue, cancels).
- **H3 profitability:** filled orders have positive net markouts at 10/30/60/180 s and after maker fees, inventory risk and settlement.

## Contract mapping (tested in `rules.rs::no_mapping_two_way`)
KXNHLGAME is a two-outcome winner market (overtime and shootout included). Pinnacle `num_0` money line is the same two-way outcome and is de-vigged with the
two-way power method (no draw). So `P(NO opponent) = 1 - P(opponent wins) = Pinnacle underdog fair`. Buying NO of the opponent = a post-only ASK on the
opponent's ticker at YES price `1 - NO price` (verified on demo: outcome_side=no, no_price = 1 - yes price). Passive exit = post-only reduce-only BID (buy YES). Not
verified: reduce-only acceptance of the exit (no demo position existed when written); postponed-game and ticker-rule edge cases.

## Event and signal (frozen defaults; research thresholds are env-configurable)
- Underdog = side with pregame fair < 50% on the last PREMATCH Pinnacle record before the game starts (frozen). Missing line = skip (NO_PRE_LINE).
- Event classes (catalog, never pooled): TARGET_DOG_1_TO_2, DOG_TAKES_LEAD, TIES, FAV_1_TO_2, DOG_OTHER, FAV_OTHER, MULTI_OR_REVERSAL. 2-1 -> 3-1 is TARGET_DOG_1_TO_2 too, with its pre-event state recorded for later splitting.
- Shock: Pinnacle live fair of a team rises >= X pp above its lowest value in the previous 20 s (receipt time of the REST board). Every shock >= 3 pp is journaled with ge3/ge5/ge7 flags
  for BOTH sides and any score: the control sample (red cards, non-goal moves, favourite goals, false positives).
- Trigger is Pinnacle, not ESPN. ESPN contributes only the pre-shock verified score (underdog up exactly one, <= 15 s old; set `NHL_REQUIRE_ESPN_LEAD1=0` to test a market-only trigger) and later confirms/denies.
- Divergence: `fair NO opponent - Kalshi NO mid >= NHL_MIN_DIV` on a FRESH production book; net edge must clear `NHL_NET_EDGE_C` after maker fee and buffer.
- Max bid = largest cent with `fair - bid - maker fee/contract (ceil to the cent per order) - buffer >= net edge`. Quote policies logged for every candidate: A join the NO bid, B improve one tick, C as aggressive as the cap allows; all must be
  strictly below the NO ask. The configured policy (default C) is submitted; no admissible passive quote = MISSED row (never a taker).
- Cancel: ESPN shows anything other than 1 or 2 goals; no ESPN confirmation in 90 s (false positive); Pinnacle stale; Kalshi book stale; quote gone; divergence < 0.5 pp; 5 min; end of regulation; final.
- Exits (passive only): GAIN_1C, GAIN_2C, GAIN_3C and CONVERGE_FAIR_M1 are all simulated in parallel on production prints; the demo account rests the configured one. Not implemented: time-based and divergence-closed exits.
  An unfilled exit leaves the inventory open to settlement, scored in the ledger. Fees on both legs (assumed maker 1.75% x p(1-p)).

## What is recorded (so conclusions do not depend on demo fills)
`bot/tape/YYYYMMDD.jsonl` 1 Hz per live game (ESPN score/clock/age, Pinnacle fair + receipt time + live score if supplied, Kalshi bid/ask/size both teams);
`bot/decisions.jsonl` (SCORE_CHANGE with category, PIN_SHOCK with eligibility reason, BUY_NO plan incl. signal->send->ack ms, MARKOUT at 1/5/10/30/60/180 s,
SIM_FILL_PRINT / SIM_EXIT_PRINT from production trade prints, ESPN_CONFIRMED lag, cancels). `analyze.py` writes `out/event_catalog.csv`,
`pinnacle_kalshi_lead_lag.csv`, `orderbook_response.csv`, `markouts.csv`.

## Known limits (do not paper over)
- Kalshi data is public REST at 1 s: no WebSocket order book, so sub-second reaction, queue position and suspensions are NOT observable. Needed for a fuller test: Kalshi
  WebSocket book + trade capture for KXNHLGAME (needs a production read key; cloud collection would need an AWS cost estimate first).
- Pinnacle comes from the REST board (polled every 0.5 s); the SSE `ld` / `dz` channels are recorded raw by the ingestor but not split in the bot. Pinnacle timestamp != our action time: all lead/lag uses local receipt order.
- Simulated fills/exits use production prints and ignore queue position: optimistic. Fees not included in gross cents.
- A Pinnacle jump does not prove a goal (control shocks measure how often it is not): hence the ESPN confirmation window and the UNCONFIRMED cancel.
- Pregame line is lost if the bot is not running before the game starts.
- Sample size: a handful of target events per week. No ML before the foundational tables exist (event catalog, order-book response, lead/lag).

## Decision criteria
A. Can the event be recognised before ESPN? (ESPN-minus-Pinnacle seen-time on target events.) B. Does Pinnacle lead Kalshi repeatably? (kalshi_minus_pin_s distribution.)
C. Does a passive NO bid capture positive net EV before the divergence closes? (fill-adjusted, after fees.) Report A, B, C independently; if the only edge needs taking stale offers, say so.
