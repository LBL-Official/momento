# Cross-market value: which disagreement matters, and how much

All games are research-exposed (133 development games plus the 6 games of 2026-11-10, now also exposed).
Numbers are from `out/signal.json`, `out/micro.json`, `out/wings.json`. Intervals are game-clustered.

## Answer

* **Q1. The location residual is the right variable, and a distribution-free version of it is slightly better
  than the normal one.** Width (variance) disagreement is a second, weaker variable that shows up at settlement
  rather than in the next few minutes.
* **Q6. The 14% width premium of team-total ladders is not pure model misspecification, but the evidence that
  it is tradable is weak.** Makers who were short the wings of a team-total ladder earned +2.5¢ per contract to
  settlement, those long the wings −1.0¢. The sign is the same in all three chronological splits and neither
  interval excludes zero.
* The residual moves the **next minutes' price**, not the **settlement probability**. It is a liquidity signal:
  it tells a maker which side of the book is about to be right, not who wins.

## 1. Fair-value estimators (none of them fits a curve to the market it then calls mispriced)

Each ladder's survival curve is used as quoted (monotone, probit-linear between strikes). The team-total reference
is the convolution of the **total** and **margin** ladders:

`P(H > h) = Σ_m p_M(m) · S_T(2h − m − shift(m))`, away with `+m`; `shift` carries the small dependence of total on
margin implied by the ladder widths. Skew and tails of the two tight ladders carry through; no normal family.

The team-total ladder is compared with that reference by a location shift `δ` (points) and a scale `s`. For a
contract with local slope `f` (cents per point): `x = −f·δ` is the YES-mid move at full convergence, in cents.

| estimator of δ | what it uses |
|---|---|
| flexible (`dflex`) | convolution reference, shift + scale fit over the quoted strikes |
| normal (`dnorm`) | the earlier study's normal means: `μ_H − (μ_T + μ_M)/2` |
| median (`dmed`) | ladder medians |

`|x|` is small: median 0.9¢, 90th percentile 2.5¢, 99th 5.1¢. Pregame closing lines enter only the live model D of
the earlier study, which did not beat the market and is not used as a fair value here.

## 2. Does it predict the team-total mid? (1,039,717 rows, 15 s apart, contracts priced 15–85¢)

Coefficient κ = share of full convergence realised, estimated on training games with controls (60 s momentum,
60 s taker flow, book imbalance, lead × time). Out-of-sample skill = reduction in squared error against the
controls-only model.

| signal | κ at 60 s (t) | validation gain (95% CI), R² | test gain (95% CI), R² | κ at 180 s (t) |
|---|---|---|---|---|
| flexible | 0.211 (10.5) | 0.111 (0.070, 0.154), +1.02% | 0.103 (0.058, 0.148), +0.83% | 0.331 (6.7) |
| normal | 0.190 (9.8) | 0.110 (0.071, 0.150), +1.01% | 0.101 (0.058, 0.141), +0.81% | 0.302 (6.7) |
| median | 0.194 (11.4) | 0.083 (0.048, 0.121), +0.76% | 0.071 (0.028, 0.115), +0.57% | 0.299 (7.6) |
| placebo: same game, 20 min earlier | 0.015 (1.4) | −0.002 (−0.004, 0.000) | 0.001 (−0.003, 0.004) | 0.025 (0.7) |
| placebo: sign randomised | −0.003 (−0.6) | 0.000 | 0.000 | −0.001 (−0.1) |

Without controls κ = 0.204: the controls take nothing away. The flexible estimator was chosen on validation.

κ by state (train + validation): quote younger than 2 s 0.25, 2–10 s 0.14, older than 10 s 0.05; spread ≤ 2¢ 0.35,
wider 0.18–0.21; last quarter of the game 0.35; with taker flow in the last minute 0.27–0.34. The signal works on
fresh, active books and dies on stale ones.

**Size in cents.** Mean move in the signal's direction:

| `|x|` | share of rows | 60 s | 180 s | half-spread |
|---|---|---|---|---|
| 1–2¢ | 28% | +0.21¢ | +0.32¢ | 2.1¢ |
| 2–3¢ | 11% | +0.44¢ | +0.73¢ | 2.2¢ |
| 3–5¢ | 5.7% | +0.80¢ | +1.13¢ | 2.3¢ |
| ≥ 5¢ | 1.2% | +2.02¢ | +2.89¢ | 2.4¢ |

The test split gives 0.25 / 0.43 / 0.83 / 2.18¢ at 60 s. A real, replicated drift, always smaller than the
half-spread it would have to pay.

**Settlement.** Adding `κ·x` to the mid does not improve the Brier score: validation −0.00005
(−0.00027, 0.00018), test −0.00011 (−0.00039, 0.00016), the six late games −0.00022. The team-total mid is the
better settlement forecast; the residual is noise that reverts.

## 3. Which variable forecasts **fill-conditioned** returns? (Hypothesis F)

Scored on the 109,887 real maker fills in the 20–80¢ band (`MICROSTRUCTURE_REPORT.md` §2), each variable aligned
with the maker's side, with controls (momentum, flow, spread, quote age, recent move, time). Coefficient = maker
cents per cent of the variable; in brackets the effect of one standard deviation.

| variable | 60 s | 300 s | settlement |
|---|---|---|---|
| location, flexible `x` | 0.42, t 7.2 (1.24¢) | 0.49, t 4.2 (1.39¢) | 0.50, t 1.2 |
| location, normal | 0.29, t 4.4 (1.04¢) | 0.42, t 4.1 (1.35¢) | 0.31, t 1.1 |
| location, median | 0.37, t 6.8 (1.13¢) | 0.41, t 4.6 (1.19¢) | 0.31, t 0.9 |
| width / tail `x_var = −f·(k − centre)·(1 − 1/s)` | 0.45, t 4.8 (0.54¢) | 0.71, t 4.5 (0.80¢) | **1.58, t 3.2 (1.94¢)** |
| location shrunk by fit error and spread | 1.72, t 6.4 (1.07¢) | 1.70, t 3.0 (1.04¢) | 2.27, t 0.9 |
| location + width together | 0.41 (t 7.1) + 0.39 (t 3.9) | 0.47 (t 4.0) + 0.62 (t 3.7) | 0.46 (t 1.1) + **1.50 (t 3.0)** |

Among the controls only the spread matters (+0.25¢ of maker result per cent of spread, t 10). Momentum, flow and
quote age add nothing once the residual is in.

Reading: location is the variable for the minutes after a fill; width is independent of it and is the only one
that reaches settlement. Fifteen coefficient tests were run; the width result at settlement (t ≈ 3) is exploratory.

## 4. Is the width premium a mispricing? (Hypothesis G)

Team-total ladders price `(σ_H² + σ_A²)` 14% above what the total and margin ladders imply (earlier study, 69% of
the time significantly). Three tests:

**Calibration against outcomes** (mean of settlement minus price, P(over) terms, cents):

| price of the over | team total | total | spread |
|---|---|---|---|
| 3–15¢ | −1.2 (−3.4, 1.5) | +1.3 (−2.2, 5.3) | +0.5 (−2.4, 3.7) |
| 15–35¢ | −3.4 (−7.4, 1.0) | −1.6 (−7.0, 4.3) | +0.7 (−4.8, 6.4) |
| 35–65¢ | −1.9 (−6.4, 2.8) | −5.7 (−11.8, 0.6) | −1.8 (−8.6, 4.6) |
| 65–85¢ | −0.2 (−4.0, 3.6) | −4.2 (−9.7, 1.0) | −1.0 (−6.8, 4.8) |
| 85–97¢ | **+2.0 (0.2, 3.8)** | +1.1 (−1.8, 3.5) | +0.2 (−3.0, 3.1) |

Team totals show the pattern of a ladder that is too wide (cheap overs too dear, dear overs too cheap); one bucket
of five is significant. The other ladders show no pattern.

**Real makers by side** (settlement, cents per contract):

| ladder | short the wings (sold an over < 35¢ or bought one > 65¢) | long the wings |
|---|---|---|
| team total | **+2.45 (−1.07, 5.97)**, 8,267 contracts per game; train +2.9, validation +1.9, test +1.8 | −1.01 (−2.83, 1.04), 16,263 per game; −0.5 / −1.4 / −1.7 |
| total | −0.28 (−2.97, 2.12) | +0.47 (−1.72, 2.81) |
| spread | +0.07 (−2.10, 2.50) | −0.81 (−3.42, 1.99) |

**Fill-conditioned regression**: `x_var` t = 3.2 at settlement (section 3).

Three weak, same-signed pieces of evidence, only on the ladder that has the premium. With 133 games a binary
settlement P&L has a ±3.5¢ interval, so this cannot be settled here. It is registered as hypothesis H-G2 in
`FORWARD_PROTOCOL.md`: a maker short the team-total wings earns more than zero to settlement.

## 5. What this means for quoting

* Use `x` (flexible) to choose **which side to quote**, on **fresh, active** books. It is worth about 1.2¢ per
  standard deviation on a real fill within a minute.
* Do not use it as a settlement edge and do not hold inventory because of it.
* Width is a separate, slower bet with settlement risk. It does not combine with the residual into a basket.
* Exact basket payoffs remain what the earlier study found: no static combination of total and margin contracts
  replicates a team-total digital (bounds 80–90¢ wide).
