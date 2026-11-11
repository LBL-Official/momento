# NHL Goal Shock V1: Pinnacle-led maker NO entries (protocol, written 2026-11-11)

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

## Event and signal
- Underdog = side with pregame fair < 50% on the last PREMATCH Pinnacle record before the game starts (frozen; no live odds, no result). Missing line = skip (NO_PRE_LINE).
- Target event (catalog): underdog 1 -> 2 goal lead. Separate categories: DOG_TAKES_LEAD, TIES, FAV_1_TO_2, DOG_OTHER, FAV_OTHER, MULTI_OR_REVERSAL. Never pooled.
- Shock: Pinnacle live fair of a team rises >= 6 pp above its lowest value in the previous 20 s (provider receipt time `rt` of the REST board). Every shock for either
  side is journaled (PIN_SHOCK), whether or not a goal follows: those are the control sample (false positives included).
- Entry candidate: underdog shock, last ESPN score (<= 15 s old) shows the underdog up exactly one, period 2 and 0 < clock <= 10:05, Pinnacle record age <= 5 s,
  valid opponent quote (NO spread <= 8c), divergence `fair NO - Kalshi NO mid >= 2 pp` re-checked on a FRESH production book.
- Order (policy C): post-only BUY NO at `min(floor(fair cents) - 2, NO ask - 1)`; never at fair, never crossing, never chasing. $10 per game (floor($10 / price) contracts), one per game, persisted before sending.
- Cancel: ESPN shows anything other than 1 or 2 goals; ESPN has not confirmed 2 goals within 90 s (UNCONFIRMED = false positive); Pinnacle stale > 10 s; quote gone;
  divergence < 0.5 pp; 5 min TTL; end of regulation; final.
- Exit (passive only): after a fill, rest a post-only reduce-only bid so the NO position sells at `max(fair - 1c, entry + 2c)` capped at 98c; no stops, no taker exits; unfilled exits stay until the game is final, then settlement.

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
