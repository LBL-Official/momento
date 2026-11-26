"""Renders the bot write-up (Markdown) from the CURRENT parameters and a LIVE worked example, so the document never drifts from the code.
Shown in the dashboard BOT tab (and copyable for review); regenerated on every request."""
from __future__ import annotations
import json, datetime as dt
import autobot

def _p(v, d=1): return "—" if v is None else f"{v:.{d}f}"

def render(cfg: dict, phash: str, ex: dict | None, status: dict, evidence: dict | None) -> str:
    c = cfg
    params_tbl = "\n".join(f"| `{k}` | {c[k]} | {autobot.PARAM_DOC[k]} |" for k in autobot.BOUNDS)
    if ex and ex.get("quotes"):
        q = ex["quotes"]
        qrows = "\n".join(f"| {x['strike']} | {x['bid_c']} / {x['ask_c']} | {_p(x['anchor_c'])} | {x['tilt_c']:+.1f} | **{_p(x['fair_c'])}** | {x['held']:.0f} | {x['skew_c']:+.1f} | {x.get('bid1','—')} | {x.get('offer1','—')} |" for x in q)
        acts = "\n".join(f"  {i+1:>2}. {a['type']:6} " + (f"{a['kind']:13} {a['ticker'].rsplit('-',1)[-1]:>4} NO @ {a['price_c']}¢ x {a['qty']}   # {a['why']}" if a['type'] == 'place' else f"order {str(a['order_id'])[:8]}   # {a['why']}") for i, a in enumerate(ex["actions"]))
        x0 = q[0]
        worked = f"""Worked fair value for strike {x0['strike']}: anchor (neighbor-implied under-probability) **{_p(x0['anchor_c'])}¢**; the models' mean differs from the anchor, and the tilt is shrunk to **{x0['tilt_c']:+.1f}¢** (`model_weight` {c['model_weight']}, cap ±{c['max_tilt_c']}¢) → fair **{_p(x0['fair_c'])}¢**. Best NO bid/ask is {x0['bid_c']}¢/{x0['ask_c']}¢, so the first bid layer is `min(floor({_p(x0['fair_c'])} − {c['quote_edge_c']} − skew {x0['skew_c']:+.1f}), best_bid+1 = {x0['bid_c']+1}, best_ask−1 = {x0['ask_c']-1})` = **{x0.get('bid1','—')}¢**, then {c['layers']} layers stepping down {c['layer_step_c']}¢, each smaller by ×{c['layer_decay']}."""
        ex_md = f"""**Live example** ({ex['when']}): {ex['game']}, score {ex['score']}, game minute {ex['elapsed']:.1f} of 40, regulation minutes left {ex['left']:.1f}. Budget left for this game: ${_p(ex.get('budget_left'),0)}.

| strike | NO bid/ask ¢ | anchor ¢ | tilt ¢ | fair ¢ | held NO | skew ¢ | bid layer 1 ¢ | offer layer 1 ¢ |
|---|---|---|---|---|---|---|---|---|
{qrows}

{worked}

Terminal view of one pass (what the bot would do with an empty book of its own orders):
```
{acts or '  (no actions: nothing met the rule)'}
```
First order body (demo exchange; NO price p is sent as YES price 100−p):
```json
{json.dumps(ex['body'], indent=2) if ex.get('body') else 'n/a'}
```
Gate result for that order right now: {('PASS' if not ex['gates'] else 'REFUSED — ' + '; '.join(ex['gates']))}."""
    else:
        ex_md = "_No live game inside the bot's game-minute window right now; the worked example fills in when one is in play._"
    ev = ""
    if evidence:
        a = evidence["accuracy_all_eligible_strikes"]["all"]; tc = evidence["top_ranked_calibration_house"]
        ev = f"""Historical evidence (archived ladders 2026-11-03..11-23, {evidence['scope']['games']} games, {evidence['scope']['states']} decision states, top-of-book prices, models fitted only on earlier P5 history):
- Log loss (lower is better): market {a['p_mkt']['logloss']:.4f}, house v0 {a['p_house']['logloss']:.4f}, historical baseline {a['p_hist']['logloss']:.4f}: **neither model beats the market**. That is why fair value is anchored to the market and the model only tilts it.
- For TAKER entries chosen by the largest displayed model edge: +5 to +10¢ displayed realized {tc['+5 to +10']['realized_net_c']:+.1f}¢; above +10¢ displayed {tc['>+10']['displayed_edge_c']:+.1f}¢ realized {tc['>+10']['realized_net_c']:+.1f}¢ (95% CIs include zero). The model overstates large edges.
- Maker fills, adverse selection, inventory risk and layering have **no historical evidence**; this bot measures them forward on the demo exchange."""
    return f"""# NCAAB totals demo market maker: how it works (rule NCAAB_TOTALS_MM_V1)

_Generated {dt.datetime.now(dt.UTC):%Y-%m-%d %H:%M:%S} UTC from the live code and parameters. Parameter set `{phash}`. Edit parameters in the dashboard BOT tab or `momento-ncaab/auto_params.json`; this document updates itself. Every parameter change starts a new evaluation segment (the hash is stamped on every log record)._

## 1. What it is and is not
- An autonomous **market maker with a selective taker** on **Kalshi's DEMO exchange** (fake money), in college-basketball **total-points** markets (`KXNCAAMBTOTAL-<date><teams>-<strike code>`, one market per strike, e.g. "total ≥ 178").
- It works the **NO side** (NO = final total ≤ strike). It quotes **layered bids** (buy NO) below fair value and **layered offers** (sell NO) above fair value against the NO inventory it holds, skews both by inventory, and **takes** only genuine dislocations. Each game has a **${c['game_budget_usd']:.0f}** dollar budget for inventory cost plus resting-bid notional.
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
2. **Model tilt**: `house v0` (regression + resampled residuals, 1,655 P5 games) and the `historical comparable` (kernel-weighted earlier games at the same game minute) each give P(final ≤ strike). If they agree within **{c['max_model_gap']}**, `tilt = clip({c['model_weight']} × (mean(models) − anchor), ±{c['max_tilt_c']}¢)`; otherwise tilt = 0.
3. **fair = anchor + tilt** (cents). Pure shrinkage toward the market because the models did not beat it.

## 5. Where and what it quotes (`autobot.plan`)
- **Window:** quoting starts at game minute **{c['min_elapsed']}**; new bids stop after minute **{c['max_elapsed']}** (offers and exits continue; resting bids are cancelled outside the window). Regulation only.
- **Strikes:** per game the **{c['max_strikes_per_game']}** strikes with the widest spread ≥ {c['min_spread_c']}¢ and mid between {c['strike_band_lo_c']}¢ and {c['strike_band_hi_c']}¢ (wide spread = room to earn it), plus any strike where it holds inventory.
- **Bid layers:** layer 1 = `min(floor(fair − {c['quote_edge_c']} − skew), best_bid + 1, best_ask − 1)`: it **penny-improves** the best bid only if that is still `quote_edge` below fair; it never crosses. Layers 2..{c['layers']} step down {c['layer_step_c']}¢ each, sized ×{c['layer_decay']} per layer. Quantity per layer = the strike's share of the remaining game budget ÷ price (fee included), capped at {c['max_order_qty']}.
- **Offer layers (only against held NO inventory):** layer 1 = `max(ceil(fair + {c['quote_edge_c']} − skew), best_ask − 1, best_bid + 1)`, stepping up; total offered ≤ inventory held (never naked).
- **Inventory skew:** both quotes shift down {c['inv_skew_c_per_10']}¢ per 10 contracts of NO inventory (buy slower, sell faster).
- **Budget:** `game_budget_usd − inventory cost` is what resting bids may commit; split across the quoted strikes and layers.

## 6. Layering and refresh
- Orders rest **GTC with a {c['order_expiry_s']} s exchange-side expiry** (they die by themselves if the bot stops) and are reconciled every **{c['loop_s']} s**: a resting quote within **{c['requote_c']}¢** of the desired price (and not more aggressive than desired) is **left alone to keep its queue position**; anything else is cancelled and replaced. Missing layers are placed.
- Queue position is unknown: a quote at the best bid sits behind earlier orders, so fills mostly arrive when sellers push through or the market moves (adverse selection).

## 7. Selective taking (`take_enabled` = {c['take_enabled']})
- **Buy (IOC, never rests):** only if `fair − (ask + taker fee) ≥ {c['take_edge_c']}¢` **and** the ask is at least **{c['take_disl_c']}¢ below the neighbor-implied value** (a local dislocation vs the rest of the ladder, not just a model opinion). Size = min(`take_clip` {c['take_clip']}, displayed ask size, remaining budget). At most **{c['max_takes_per_pass']}** per pass.
- **Sell (IOC, reduce-only):** hits the NO bid with held inventory if `bid − fee ≥ fair + {c['take_edge_c']}¢` (take profit).
- The limit price always equals the current best ask/bid, so a taker order cannot pay through the book.

## 7b. Gates every order passes (`orders.gates`)
Identity (game/strike/side verified against the demo market), 1¢ tick, size/notional caps, kind-specific crossing rules (maker bid below the NO ask, maker offer above the NO bid, taker price equals the touch), Kalshi ladder ≤ 5 s, book ≤ 3 s (≤ 1.5 s for taker), ESPN poll ≤ 10 s, score/clock source ≤ 25 s outside a timeout, game not final, no DISARM file, order-rate cap ({c['max_orders_per_min']}/min). Pause file `~/.kalshi/ncaab-AUTO-PAUSE` stops the bot; if feeds go stale it cancels its own resting orders. It only ever touches orders with the `man-` prefix (never the other demo bots' orders).

## 8. One evaluation pass (pseudocode)
```
every {c['loop_s']} s:
  reload params if auto_params.json changed (new hash = new evaluation segment)
  if paused/DISARM: skip;  if feeds stale: cancel our resting orders, skip
  resting = our resting orders (demo);  for each live game:
      rows   = per-strike bid/ask/sizes + p_house, p_hist, neighbor fair
      inv    = positions on the game's markets (NO held, cost)
      plan   = autobot.plan(game, rows, inv, resting, params)     # fair value, layers, skew, takes
      execute: cancels first, then placements (each passes the gates; rate limited)
  every 60 s: for settled markets compute net $ from OUR fills (cash flows + payout - fees)
```

## 9. Current parameters (hash `{phash}`)
| parameter | value | meaning |
|---|---|---|
{params_tbl}

## 10. Worked example
{ex_md}

## 11. Live status
```json
{json.dumps(status, indent=2, default=str)[:3500]}
```

## 12. Evidence and known limitations
{ev}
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
"""
