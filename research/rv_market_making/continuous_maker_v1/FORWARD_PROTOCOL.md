# Forward protocol (frozen 2026-11-11)

Nothing here is evidence yet. All 133 development games **and** the six games of 2026-11-10 are research-exposed
and are excluded. Only NBA games that tip after 2026-11-11 12:00Z count. No live order is authorized by this
document; section 5 describes a live measurement that would need separate approval.

Frozen files: `out/frozen_spec.json` (policies and parameters), `out/frozen_manifest.json` (sha256 of the code and
of the spec, written by `scripts/s08_freeze.py`). Any change to a hashed file after the freeze starts a new protocol
with a new id.

## 1. Hypothesis registry (immutable; new ideas get new ids)

| id | statement | quantity | development value | status |
|---|---|---|---|---|
| **P1** (primary) | The residual-aware maker (FULL) beats the ordinary maker (INV_SHOCK) on the same games | paired net $ per game, CONS | +5.83 (3.03, 8.80); test split alone +1.95 (−3.87, 7.44) | to confirm |
| **P2** | The residual-aware maker is profitable | net $ per game, CONS | −0.92 (−3.92, 2.32) | **expected to fail**; registered so that a pass cannot be claimed later as a surprise |
| **M1** | Real maker fills at the touch earn more than zero when the residual favours the maker, less than zero when it is against | 300 s mark-out of public prints, ¢ per contract | +2.40 (1.06, 3.73) favourable; −1.64 (−2.66, −0.64) adverse | to confirm; needs no fill model |
| **M2** | Real maker fills in books 5¢ wide or more are worth more than one tick to settlement | settlement value minus price minus 1¢ | +3.47 (0.85, 5.99) | to confirm; needs no fill model |
| **G2** | A maker short the wings of a team-total ladder earns more than zero to settlement | settlement, ¢ per contract | +2.45 (−1.07, 5.97) | exploratory; under-powered (section 3) |
| **Q1** | A new resting order at the touch receives a meaningful share of trades at the touch | share of at-touch volume filled, by state | **unknown** | cannot be tested without real orders (section 5) |
| C1 (control) | Sign-randomised, sign-flipped and 20-minute-old residuals do not beat the ordinary maker | paired net $ per game | −0.44, −4.80, −0.44 | must stay non-positive |

Retired, not to be re-tested on new games: fair-value quoting (FV), quoting inside the touch, maker hedges in total
and margin, episodic baskets, exact-arbitrage harvesting.

## 2. Frozen policies

Decision clock 1 s; order latency 0.5 s; post-only; size 5; soft / hard inventory 5 / 15 per strike; band 20–80¢;
run-off in the last two minutes; fill rule CONS for every pass/fail statement (BASE and SHARE reported beside it).

* `INV_SHOCK` (S0): join the touch both sides; inventory skew; no quotes for 10 s after a score change.
* `FULL` (S1): S0 plus, when `|x| ≥ 1.5¢`, the favoured side one tick in and the exposed side not quoted.
  `x = −slope × δ_flex`, from the 15 s distribution rows, flexible convolution estimator.
* Placebos: `FULL~randsign`, `FULL~flip`, `FULL~lagged`.
* Signal estimator and κ are fixed in `out/signal_model.json` (trained on the training split only).

## 3. Sample size (from the development variance, not assumed)

| quantity | sd per game | smallest effect detectable with 80% power, 95% two-sided | CI half-width |
|---|---|---|---|
| P1 paired difference | $16.65 | 60 games: $6.0 · 100: $4.7 · 150: $3.8 · 300: $2.7 | 60 games: ±$4.2 |
| P2 net of the residual-aware maker | $18.26 | 60 games: $6.6 · 150: $4.2 · 650: $2.0 | 60 games: ±$4.6 |
| net of the ordinary maker | $13.95 | 60 games: $5.0 | ±$3.5 |

* **60 games is enough for P1 only if the true effect is as large as in development** (5.83). The test split
  alone gave 1.95. Planning value: half the development effect ($2.9), which needs about **260 games**.
  Pre-registered: an interim look at 60 games (report only, no decision), decision at 150 games, final at 260 or
  the end of the regular season, whichever comes first. Two looks: α = 0.025 each.
* M1 and M2 use every public print (about 39,000 team-total contracts per game) and reach their precision much
  sooner: the development intervals above came from 133 games; 60 new games give roughly ±2¢.
* G2 is a settlement bet: the development interval is ±3.5¢ on 133 games. Detecting +2.45¢ needs about 550 games.
  It is recorded, not planned.

Pass rules. P1: lower bound of the game-clustered 95% interval of the paired difference above zero under CONS,
and C1 holds. P2: lower bound of net $ per game above zero under CONS **and** under BASE. M1, M2: lower bound
above zero. A pass on P1 without P2 is a statement about the signal, not a tradable strategy.

## 4. What the archive must capture from now on

Already captured and sufficient for sections 1–3: top-of-book after every change, every public print with taker
side and exchange time, market lifecycle, league game state with first-seen times.

Missing or unused, in order of value:

1. **Per-level book deltas in the normalized layer.** The raw tape already records Kalshi `orderbook_delta`
   messages; the normalized tables keep only the best level (older partitions also a 3-level size sum). Needed:
   one row per (ticker, side, price, size delta, receipt time, sequence). Use: how size ahead at a price decays
   (cancel vs trade) for orders behind the touch; depth for resting away from it.
2. **Whatever the trade message says about how the trade arose.** 59.6% of prints are fractional sizes and 19% of
   team-total volume is in prints of 1,000 contracts or more. If the raw `trade` payload distinguishes negotiated
   or multi-leg executions, keep that field; if it does not, record that it does not.
3. **Exchange timestamps on book messages**, if the feed carries one. Today only trades have one
   (receipt minus exchange time: median 12 ms, 99th percentile 24–29 ms).
4. Nothing in a public feed gives **order identity**. Queue position among orders at one price is not
   recoverable from any passive capture, however deep.

## 5. The queue question needs real orders (not authorized)

A no-order shadow can test P1, P2 (as simulations), M1, M2 and G2. It cannot test Q1: the fills of an order that
never existed are an assumption, whichever fill rule is used. The measurement that would settle it:

* One-contract post-only orders at the touch on team-total strikes, in three pre-declared states (residual
  favourable, neutral, adverse) and two spread classes (≤ 4¢, ≥ 5¢), placed by a fixed schedule, never repriced,
  cancelled after 60 s.
* Recorded per order: placement and acknowledgement times, displayed size at the price on arrival, the exchange's
  own queue-position figure for the order if its API exposes one, fill time and size, cancel time; then the same
  mark-outs as here.
* Outcome: the share of at-touch volume a new order receives by state, and the mark-out of those fills. With about
  300 fills the ±1¢ precision of M1 is matched.
* Maximum exposure at one contract per order and a 15-contract cap per strike: under $40 per game.

This is a proposal only. It requires the owner's separate authorization and is outside this study.

## 6. Reporting

Every forward report states: games and episodes, the three fill rules side by side, the paired difference and
each placebo, per-game distribution, and whether any hashed file changed. A result on fewer games than the plan is
labelled interim.
