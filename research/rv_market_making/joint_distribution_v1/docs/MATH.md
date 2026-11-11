# Payoff identities, joint distributions and what a basket can and cannot do

Research only. Nothing here submits an order.

## 1. Scores and contracts

`H`, `A` = final home and away points (integers, overtime included). `T = H + A`, `M = H − A`.

* `H = (T + M)/2`, `A = (T − M)/2`. Exact for realised scores and for expectations.
* `T` and `M` always have the same parity (`T + M = 2H`).
* A final score is never tied: `M ≠ 0`.

Kalshi full-game contracts are indicators at half-point strikes ("over" = strictly greater, so no pushes):

| series | YES pays $1 when |
|---|---|
| `KXNBATOTAL` strike `t` | `H + A > t` |
| `KXNBATEAMTOTAL` home / away strike `h` / `a` | `H > h` / `A > a` |
| `KXNBASPREAD` home / away strike `m` | `H − A > m` / `A − H > m` |
| `KXNBAGAME` home / away | `H > A` / `A > H` |

NO pays `1 − YES`. There is no short selling: selling an event means buying its NO.

## 2. Why (1, −½, −½) is not a replication

`H − ½T − ½M = 0` is an identity between **points**. A contract pays an **indicator**, `1{H > h}`, which is not linear
in `H`. No fixed combination of `1{T > t}` and `1{M > m}` equals `1{H > h}` state by state. Counter-example with
`h = 114.5, t = 219.5, m = 9.5`: the score 114–106 has `T = 220, M = 8, H = 114`, so the total contract pays, the
other two do not; 115–104 pays the team total and the margin but not the total. A (1, −½, −½) contract basket has
settlement values in {−1, −½, 0, ½, 1}, not 0. The identity survives only **locally and in expectation**: for small
moves of the means, `∂P(H>h)/∂μ_H = φ(z_H)/σ_H` etc., which is what a sensitivity-balanced basket uses (section 5).

## 3. Exact relations between indicators

Write `⌈x⌉` for the smallest integer above a half-point strike. Each implication is a settlement inequality between
payoffs and is what the scanner enforces on every feasible score.

1. **Monotone ladder.** `k₁ < k₂ ⇒ 1{X > k₁} ≥ 1{X > k₂}`. Basket YES(k₁) + NO(k₂) pays ≥ 1.
2. **Two-sided margin.** `1{M > m} + 1{−M > m'} ≤ 1` for `m, m' ≥ 0`; home-win + away-win = 1 (no tie).
3. **Sum (Fréchet lower).** `T > t` and `M > m` ⇒ `2H = T + M ≥ ⌈t⌉ + ⌈m⌉` ⇒ `H ≥ ⌈(⌈t⌉+⌈m⌉)/2⌉`. Hence
   `1{H > h} ≥ 1{T > t} + 1{M > m} − 1` whenever `h < (⌈t⌉+⌈m⌉)/2`. Basket: **YES `H>h`, NO `T>t`, NO `M>m` pays ≥ 1**
   (the user's example: `T ≥ 220, M ≥ 10 ⇒ H ≥ 115`).
4. **Team totals to total.** `H > h, A > a ⇒ T ≥ ⌈h⌉ + ⌈a⌉`; `H < h, A < a ⇒ T ≤ ⌊h⌋ + ⌊a⌋`.
5. **Team totals to margin.** `H > h, A < a ⇒ M ≥ ⌈h⌉ − ⌊a⌋`.
6. **In play.** Scores never fall, so with current score `(s_H, s_A)`: `H ≥ s_H`, `A ≥ s_A`, `T ≥ s_H + s_A`. Then e.g.
   `H > h ⇒ T ≥ ⌈h⌉ + s_A`. This is the source of the end-of-game hits (section 4). A basket taken off the board on
   review can lower a score, so the scanner uses `s − 3` and reports the no-buffer value separately.

Relations 3–5 are Fréchet bounds. They bind only when the two events are almost perfectly dependent. Total and
margin are close to independent, so before the last minutes these bounds sit tens of cents away from the quotes
(measured: `out/arb_summary.json → bounds_cents`).

## 4. Exact arbitrage as a linear programme, and its dual

Atoms = classes of final scores `(H, A)` with identical payoffs on every listed contract (about 2,400 per game).
Feasible atoms = those containing a score with `H ≥ s_H − 3, A ≥ s_A − 3, H ≠ A`.

```
v* = min  Σ c_i^YES x_i + c_i^NO y_i     s.t.   Σ P_ai x_i + (1 − P_ai) y_i ≥ 1  for every feasible atom a,  x, y ≥ 0
```

`c` = executable cost incl. fee (taker: ask, or 100 − bid for NO). **`v* < 1` ⇔ exact settlement arbitrage.**
Dual: `v* ≥ 1` ⇔ there is one probability measure on the atoms that prices every contract inside its fee-inclusive
bid/ask. So "no arbitrage" and "one joint score distribution fits all the ladders" are the same statement; the joint
fit of section 5 is a parametric member of that set.

Sub/super-replication bounds of one contract `j` from the others:
`L_j = max z − c·(x,y)  s.t.  P_aj + Σ… ≥ z`. Buying `j` below `L_j` locks a profit with the hedge bought as a taker.
`L_j > bid_j` would allow a resting bid inside the spread that is an arbitrage when filled.

## 5. One coherent joint distribution

`(H, A)` bivariate normal `(μ_H, μ_A, σ_H, σ_A, ρ)` read at half-point strikes. Then
`T ~ N(μ_H+μ_A, σ_H²+σ_A²+2ρσ_Hσ_A)`, `M ~ N(μ_H−μ_A, σ_H²+σ_A²−2ρσ_Hσ_A)`, `cov(T, M) = σ_H² − σ_A²`.

| fit | data | identifies | does not identify |
|---|---|---|---|
| A | total + margin ladders | `μ_T, σ_T, μ_M, σ_M` | `σ_H` vs `σ_A` |
| B | team-total ladders | `μ_H, σ_H, μ_A, σ_A` | `ρ` |
| C | all ladders, one 5-parameter fit, weights = 1/quote sd | all five | – |
| D | pregame anchor + score + clock, trained on training games | all five, no market input in play | – |

Testable across A and B with no extra assumption: two means (`μ_H+μ_A = μ_T`, `μ_H−μ_A = μ_M`) and one variance
identity `σ_H²+σ_A² = (σ_T²+σ_M²)/2`. `ρ` needs both. A difference between A and B in anything else (e.g. a
team-total tail) is an assumption about `ρ` or `σ_H/σ_A`, not a mispricing: disagreement between under-identified
models is not evidence.

Skew is an Edgeworth term per ladder, `S(k) = Φ(−u) + φ(u)(γ/6)(u²−1)`.

D: `T_rem ~ N(τ(b_T0·T0 + b_T1·pace_T), a_T + v_T τ)`, the same for `M_rem`, `corr = r`; `τ` = share of regulation left;
`pace` = points ahead of the pregame pace per unit of elapsed game. The pregame line enters only as `T0, M0`.

## 6. The rubber-band basket

For legs `(j, side s_j = ±1, q_j)`: fair value and sensitivities come from fit C.

* edge at mid `= Σ q_j s_j (p_j^C − mid_j)`
* `Δ_H = Σ q_j s_j ∂p_j/∂μ_H`, `Δ_A` likewise, vega `= Σ q_j s_j ∂p_j/∂ln σ`
* terminal payoff on every feasible atom `= Σ q_j [P_aj or 1 − P_aj]`

`JDOPT`: `max edge` s.t. `|Δ_H|, |Δ_A| ≤ 0.04 $/pt`, `|vega| ≤ 0.6`, capital ≤ $40, ≤ 20 contracts per leg, worst
terminal P&L ≥ −60% of cost, ≤ 4 legs. `SENSBAL`: one team-total contract + total + margin with `Δ_H = Δ_A = 0`.
`NAIVE`: (1, ½, ½) counts. `SINGLE`: the team-total contract alone.

First-order neutral is not market-neutral: a `SENSBAL` basket of 10 + 4 + 3 contracts costing ≈ $12 settles
anywhere between −$9 and +$5. That terminal spread, not the delta, is the risk when the basket is not closed.

## 7. Three different things

* **A. Exact settlement arbitrage**: `v* < 1`. Model-free. Proven per trade by the case table in `out/arb_examples.json`.
* **B. Statistical convergence**: prices move toward the joint fit. Needs the model, fills and an exit.
* **C. Inventory / hedge route**: given a position, the cheapest set of contracts that brings its exposure inside
  limits. Lowering the expected loss of an existing position is not a new arbitrage.
