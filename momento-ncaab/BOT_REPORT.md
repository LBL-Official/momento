# NCAAB totals demo market maker: how it works (rule NCAAB_TOTALS_MM_V1)

_Generated 2026-11-26 22:42:13 UTC from the live code and parameters. Parameter set `d4fdaa53e847`. Edit parameters in the dashboard BOT tab or `momento-ncaab/auto_params.json`; this document updates itself. Every parameter change starts a new evaluation segment (the hash is stamped on every log record)._

## 1. What it is and is not
- An autonomous **market maker with a selective taker** on **Kalshi's DEMO exchange** (fake money), in college-basketball **total-points** markets (`KXNCAAMBTOTAL-<date><teams>-<strike code>`, one market per strike, e.g. "total ≥ 178").
- It works the **NO side** (NO = final total ≤ strike). It quotes **layered bids** (buy NO) below fair value and **layered offers** (sell NO) above fair value against the NO inventory it holds, skews both by inventory, and **takes** only genuine dislocations. Each game has a **$300** dollar budget for inventory cost plus resting-bid notional.
- It refuses to run unless the order target is the demo host. Production orders are a separate, owner-armed path this bot cannot use.
- **No model edge is assumed.** See section 12.

## 2. Contract and book mechanics
- Market `…-178` has strike 177.5: **YES = final total ≥ 178**, **NO = ≤ 177** (OT included); $1 to the winning side.
- The book is on the YES side. **Buying NO at p¢ = YES ask at (100−p)¢; selling NO at p¢ = YES bid at (100−p)¢.** Best NO bid = 100 − best YES ask; best NO ask = 100 − best YES bid.
- Fees (`quadratic_with_maker_fees`): taker 0.07·p(1−p), maker 0.0175·p(1−p) per contract, rounded up to the cent per fill. Makers only pay if filled.

## 3. Data (all server-side)
| input | source | cadence | used for |
|---|---|---|---|
| Every strike's bid/ask and top-of-book sizes | Kalshi REST market list | 2 s | quotes, spreads, neighbor fair value |
| Order book (depth) + tick + status of the demo market | Kalshi demo REST | at order time | crossing check, identity |
| Score and clock | Kalshi exchange live feed (txodds) when ahead of ESPN, else ESPN | 1.5 s / 3 s | window, models |
| Pregame total | ESPN pickcenter | per game | models |
| Our resting orders, positions, fills | Kalshi demo REST (signed GETs) | every pass | inventory, reconciliation, P&L |

## 4. Fair value (`autobot.fair_value`)
1. **Anchor** = neighbor-implied NO value: a monotone (isotonic) fit to the OTHER strikes' NO mids, interpolated at this strike (the strike itself is excluded so a mispriced strike cannot anchor to itself); falls back to the mid.
2. **Model tilt**: `house v0` (regression + resampled residuals, 1,655 P5 games) and the `historical comparable` (kernel-weighted earlier games at the same game minute) each give P(final ≤ strike). If they agree within **0.1**, `tilt = clip(0.25 × (mean(models) − anchor), ±4.0¢)`; otherwise tilt = 0.
3. **fair = anchor + tilt** (cents). Pure shrinkage toward the market because the models did not beat it.

## 5. Where and what it quotes (`autobot.plan`)
- **Window:** quoting starts at game minute **5.0**; new bids stop after minute **36.0** (offers and exits continue; resting bids are cancelled outside the window). Regulation only.
- **Strikes:** per game the **3** strikes with the widest spread ≥ 2¢ and mid between 25¢ and 75¢ (wide spread = room to earn it), plus any strike where it holds inventory.
- **Bid layers:** layer 1 = `min(floor(fair − 2.0 − skew), best_bid + 1, best_ask − 1)`: it **penny-improves** the best bid only if that is still `quote_edge` below fair; it never crosses. Layers 2..3 step down 2¢ each, sized ×0.6 per layer. Quantity per layer = the strike's share of the remaining game budget ÷ price (fee included), capped at 60.
- **Offer layers (only against held NO inventory):** layer 1 = `max(ceil(fair + 2.0 − skew), best_ask − 1, best_bid + 1)`, stepping up; total offered ≤ inventory held (never naked).
- **Inventory skew:** both quotes shift down 0.5¢ per 10 contracts of NO inventory (buy slower, sell faster).
- **Budget:** `game_budget_usd − inventory cost` is what resting bids may commit; split across the quoted strikes and layers.

## 6. Layering and refresh
- Orders rest **GTC with a 90 s exchange-side expiry** (they die by themselves if the bot stops) and are reconciled every **4 s**: a resting quote within **2¢** of the desired price (and not more aggressive than desired) is **left alone to keep its queue position**; anything else is cancelled and replaced. Missing layers are placed.
- Queue position is unknown: a quote at the best bid sits behind earlier orders, so fills mostly arrive when sellers push through or the market moves (adverse selection).

## 7. Selective taking (`take_enabled` = 1)
- **Buy (IOC, never rests):** only if `fair − (ask + taker fee) ≥ 5.0¢` **and** the ask is at least **4.0¢ below the neighbor-implied value** (a local dislocation vs the rest of the ladder, not just a model opinion). Size = min(`take_clip` 20, displayed ask size, remaining budget). At most **1** per pass.
- **Sell (IOC, reduce-only):** hits the NO bid with held inventory if `bid − fee ≥ fair + 5.0¢` (take profit).
- The limit price always equals the current best ask/bid, so a taker order cannot pay through the book.

## 7b. Gates every order passes (`orders.gates`)
Identity (game/strike/side verified against the demo market), 1¢ tick, size/notional caps, kind-specific crossing rules (maker bid below the NO ask, maker offer above the NO bid, taker price equals the touch), Kalshi ladder ≤ 5 s, book ≤ 3 s (≤ 1.5 s for taker), ESPN poll ≤ 10 s, score/clock source ≤ 25 s outside a timeout, game not final, no DISARM file, order-rate cap (90/min). Pause file `~/.kalshi/ncaab-AUTO-PAUSE` stops the bot; if feeds go stale it cancels its own resting orders. It only ever touches orders with the `man-` prefix (never the other demo bots' orders).

## 8. One evaluation pass (pseudocode)
```
every 4 s:
  reload params if auto_params.json changed (new hash = new evaluation segment)
  if paused/DISARM: skip;  if feeds stale: cancel our resting orders, skip
  resting = our resting orders (demo);  for each live game:
      rows   = per-strike bid/ask/sizes + p_house, p_hist, neighbor fair
      inv    = positions on the game's markets (NO held, cost)
      plan   = autobot.plan(game, rows, inv, resting, params)     # fair value, layers, skew, takes
      execute: cancels first, then placements (each passes the gates; rate limited)
  every 60 s: for settled markets compute net $ from OUR fills (cash flows + payout - fees)
```

## 9. Current parameters (hash `d4fdaa53e847`)
| parameter | value | meaning |
|---|---|---|
| `min_elapsed` | 5.0 | earliest game minute (of 40) it may quote |
| `max_elapsed` | 36.0 | latest game minute it may place NEW bids (offers/exits continue) |
| `game_budget_usd` | 300.0 | maximum dollars at risk per game: inventory cost + resting bid notional |
| `max_strikes_per_game` | 3 | how many strikes it quotes per game |
| `strike_band_lo_c` | 25 | lowest mid price (¢) of a strike it quotes |
| `strike_band_hi_c` | 75 | highest mid price (¢) of a strike it quotes |
| `min_spread_c` | 2 | narrowest bid–ask spread (¢) worth quoting |
| `model_weight` | 0.25 | share of the model-vs-market difference added to fair value (0 = pure market, 1 = pure model) |
| `max_tilt_c` | 4.0 | cap on the model's shift of fair value (¢) |
| `max_model_gap` | 0.1 | if house and historical under-probabilities differ by more than this, the model tilt is ignored |
| `quote_edge_c` | 2.0 | required edge (¢) between fair value and our quote |
| `layers` | 3 | resting bid levels per strike (and offer levels per strike with inventory) |
| `layer_step_c` | 2 | ¢ between layers |
| `layer_decay` | 0.6 | each deeper layer gets this fraction of the previous layer's size |
| `inv_skew_c_per_10` | 0.5 | ¢ both quotes shift down per 10 contracts of NO inventory (sell faster, buy slower) |
| `requote_c` | 2 | leave a resting quote alone if it is within this many ¢ of the desired price |
| `order_expiry_s` | 90 | exchange-side expiry of resting orders (seconds) |
| `take_enabled` | 1 | 1 allows selective taker orders (IOC) |
| `take_edge_c` | 5.0 | taker only if fair value beats the all-in price by this many ¢ |
| `take_disl_c` | 4.0 | taker buy also requires the ask to be this many ¢ below the neighbor-implied value (a local dislocation, not just a model view) |
| `take_clip` | 20 | max contracts per taker order |
| `max_takes_per_pass` | 1 | taker orders per evaluation pass |
| `offer_enabled` | 1 | 1 allows maker sells of held NO inventory |
| `max_order_qty` | 60 | max contracts in any single order |
| `max_orders_per_min` | 90 | order placements per minute (bot rate limit) |
| `daily_order_cap` | 3000 | orders per UTC day |
| `loop_s` | 4 | seconds between evaluation passes |

## 10. Worked example
**Live example** (22:42:13 UTC): Tennessee @ Iowa State, score 56-48, game minute 33.0 of 40, regulation minutes left 7.0. Budget left for this game: $300.

| strike | NO bid/ask ¢ | anchor ¢ | tilt ¢ | fair ¢ | held NO | skew ¢ | bid layer 1 ¢ | offer layer 1 ¢ |
|---|---|---|---|---|---|---|---|---|
| 135.5 | 57 / 60 | 57.8 | +1.3 | **59.1** | 0 | +0.0 | 57 | — |
| 137.5 | 67 / 69 | 67.8 | +0.7 | **68.6** | 0 | +0.0 | 66 | — |
| 129.5 | 25 / 27 | 27.3 | +2.0 | **29.2** | 0 | +0.0 | 26 | — |

Worked fair value for strike 135.5: anchor (neighbor-implied under-probability) **57.8¢**; the models' mean differs from the anchor, and the tilt is shrunk to **+1.3¢** (`model_weight` 0.25, cap ±4.0¢) → fair **59.1¢**. Best NO bid/ask is 57¢/60¢, so the first bid layer is `min(floor(59.1 − 2.0 − skew +0.0), best_bid+1 = 58, best_ask−1 = 59)` = **57¢**, then 3 layers stepping down 2¢, each smaller by ×0.6.

Terminal view of one pass (what the bot would do with an empty book of its own orders):
```
   1. place  maker_buy_no   136 NO @ 57¢ x 60   # layer bid
   2. place  maker_buy_no   136 NO @ 55¢ x 54   # layer bid
   3. place  maker_buy_no   136 NO @ 53¢ x 34   # layer bid
   4. place  maker_buy_no   138 NO @ 66¢ x 60   # layer bid
   5. place  maker_buy_no   138 NO @ 64¢ x 47   # layer bid
   6. place  maker_buy_no   138 NO @ 62¢ x 29   # layer bid
   7. place  maker_buy_no   130 NO @ 26¢ x 60   # layer bid
   8. place  maker_buy_no   130 NO @ 24¢ x 60   # layer bid
   9. place  maker_buy_no   130 NO @ 22¢ x 60   # layer bid
```
First order body (demo exchange; NO price p is sent as YES price 100−p):
```json
{
  "ticker": "KXNCAAMBTOTAL-26NOV26TENNISU-136",
  "client_order_id": "man-b68f3607-fb01-4856-82e7-0c46fd466ea8",
  "side": "ask",
  "count": "60.00",
  "price": "0.4300",
  "time_in_force": "good_till_canceled",
  "self_trade_prevention_type": "taker_at_cross",
  "post_only": true,
  "reduce_only": false,
  "expiration_time": 1795733023
}
```
Gate result for that order right now: PASS.

## 11. Live status
```json
{
  "enabled": true,
  "mode": "DEMO",
  "paused": false,
  "params_hash": "d4fdaa53e847",
  "orders_today": 12,
  "last_pass_age_s": 4.43527889251709,
  "error": null,
  "stats_by_params": {
    "d4fdaa53e847": {
      "orders": 12,
      "takes": 0,
      "cancels": 6,
      "refused": 10,
      "filled_qty": 0.0,
      "settled_tickers": 0,
      "net_usd": 0.0
    }
  },
  "games": [
    {
      "gid": "401920529",
      "game": "TENN@ISU",
      "score": "56-48",
      "clock": "7:19",
      "elapsed": 32.68333333333334,
      "n_actions": 6,
      "state": "quoting",
      "inv_cost_usd": 0,
      "budget_left_usd": 300.0,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401920537",
      "game": "MIA@MICH",
      "score": "97-70",
      "clock": "0:00",
      "elapsed": 40.0,
      "n_actions": 0,
      "state": "quoting",
      "inv_cost_usd": 0.92,
      "budget_left_usd": 299.08,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401921673",
      "game": "USC@USU",
      "score": "30-36",
      "clock": "2:04",
      "elapsed": 17.933333333333334,
      "n_actions": 0,
      "state": "quoting",
      "inv_cost_usd": 0,
      "budget_left_usd": 300.0,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401917547",
      "game": "UCLA@SMC",
      "score": "11-14",
      "clock": "15:11",
      "elapsed": 4.816666666666666,
      "n_actions": 0,
      "state": "outside window",
      "inv_cost_usd": null,
      "budget_left_usd": null,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401925757",
      "game": "ARK@MSU",
      "score": "31-27",
      "clock": "0:00",
      "elapsed": 20.0,
      "n_actions": 0,
      "state": "quoting",
      "inv_cost_usd": 0,
      "budget_left_usd": 300.0,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    }
  ],
  "decisions": [
    {
      "gid": "401925757",
      "game": "ARK@MSU",
      "score": "31-27",
      "clock": "0:00",
      "elapsed": 20.0,
      "n_actions": 0,
      "state": "quoting",
      "inv_cost_usd": 0,
      "budget_left_usd": 300.0,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401917547",
      "game": "UCLA@SMC",
      "score": "11-14",
      "clock": "15:11",
      "elapsed": 4.816666666666666,
      "n_actions": 0,
      "state": "outside window",
      "inv_cost_usd": null,
      "budget_left_usd": null,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401921673",
      "game": "USC@USU",
      "score": "30-36",
      "clock": "2:04",
      "elapsed": 17.933333333333334,
      "n_actions": 0,
      "state": "quoting",
      "inv_cost_usd": 0,
      "budget_left_usd": 300.0,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401920537",
      "game": "MIA@MICH",
      "score": "97-70",
      "clock": "0:00",
      "elapsed": 40.0,
      "n_actions": 0,
      "state": "quoting",
      "inv_cost_usd": 0.92,
      "budget_left_usd": 299.08,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
    },
    {
      "gid": "401920529",
      "game": "TENN@ISU",
      "score": "56-48",
      "clock": "7:19",
      "elapsed": 32.68333333333334,
      "n_actions": 6,
      "state": "quoting",
      "inv_cost_usd": 0,
      "budget_left_usd": 300.0,
      "hash": "d4fdaa53e847",
      "t": 1795732928.760672
 
```

## 12. Evidence and known limitations
Historical evidence (archived ladders 2026-11-03..11-23, 827 games, 7404 decision states, top-of-book prices, models fitted only on earlier P5 history):
- Log loss (lower is better): market 0.4287, house v0 0.4333, historical baseline 0.4416: **neither model beats the market**. That is why fair value is anchored to the market and the model only tilts it.
- For TAKER entries chosen by the largest displayed model edge: +5 to +10¢ displayed realized -0.7¢; above +10¢ displayed +15.8¢ realized +1.4¢ (95% CIs include zero). The model overstates large edges.
- Maker fills, adverse selection, inventory risk and layering have **no historical evidence**; this bot measures them forward on the demo exchange.
- House v0 uses P5-only history and is applied to all D-I games; no team tempo/efficiency priors, shot mix, lineups, bonus or foul modelling.
- Score/clock may lag real time; the market can reprice first. The demo book is thin, so fill rates and prices are not production-like; demo fee behaviour is assumed identical.
- No stop-loss: inventory is held to settlement or sold via offers/takes; end-of-game risk (late fouling, OT) is not modelled beyond the game-minute window.
- Inventory and per-game budget are enforced from positions the bot reads; the demo account is shared with other demo bots, so positions on the same markets by other bots would be counted as inventory.

## 13. Questions for the reviewer
1. Is anchoring to a monotone neighbor fit plus a shrunk model tilt a sound fair value for a ladder of correlated strikes, or should the ladder be modelled as one distribution?
2. How should adverse selection of resting layers be priced into `quote_edge_c` and the skew, and is penny-improving the best bid wise in a thin book?
3. Is the taker rule (neighbor dislocation + model fair) sufficient to avoid picking off stale quotes after score changes?
4. Is a per-game dollar budget with no exit rule before the end of the game reasonable, or should inventory be flattened by a game-minute deadline?
5. What sample size per parameter segment is needed to judge net dollars per game?

## 14. Files
`autobot.py` (fair value, planning, bookkeeping) · `orders.py` (gates, senders, kinds) · `server.py` (runner, endpoints) · `autoreport.py` (this document) · `auto_params.json` (editable parameters) · `auto_rule_v1.json` (rule spec) · logs `~/MomentoArchive/momento-ncaab/auto/*.jsonl` (params, plan, order, cancel, refused, outcome).
