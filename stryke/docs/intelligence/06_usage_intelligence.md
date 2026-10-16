# 6. Usage Intelligence

Who actually controls the offence, under which conditions, and whether that is changing.

## Conditional Shot Share (CSS)
`CSS_i(S) = FGA_i(S) / TeamFGA_on_i(S)`, beta-binomial shrunk toward the player's season share with a prior strength κ estimated from the game-to-game dispersion of his own share (method of moments, bounded 20–400 team attempts). Contexts: lineup, teammate on/off, opponent lineup, period, score margin, possession origin, home/away, stint age, last-n games. Shown with the shrinkage interval and a game-bootstrap interval. Shot share is **not** possession initiation: PBP has no touches.

## Usage Redistribution Elasticity (URE)
Raw: `CSS_i(j off) / CSS_i(j on) − 1` and the percentage-point difference, per teammate, pair and three-man core, with a game-clustered bootstrap interval. Adjusted: the bundle's conditional-logit usage model evaluated on the observed fives containing *i* and *j*, with *j* swapped for his most common replacement, averaged over observed game states (opponent five, period, margin). Observational: substitution patterns correlate with opponent benches, score and game phase.

## Usage–Efficiency Frontier (UEF)
Game-level pairs (shot share, mean xPTS/FGA quality) weighted by attempts; penalized cubic B-spline (second-difference penalty) with a bootstrap band; slope reported at the mean usage and along the curve; regions with fewer than three supporting games are marked unsupported and never extrapolated. A league curve can serve as the hierarchical prior (`usage.league_uef_curve`).

## Offensive Event Intensity (OEI)
Possession-ending events credited to the player (FGA, shooting-foul trip, turnover) per eligible offensive minute (gamma–Poisson shrunk) and as a per-possession distribution with "other player's ending" and "team-attributed ending" as explicit categories — it sums to one. A shooting foul on an attempt is one trip, not an FGA plus a trip.

## Role Stability Index (RSI)
`1 − JSD(P_recent ‖ P_base)/ln 2` on Dirichlet-smoothed (α = 1) distributions of event mix, shot-zone mix and usage share for windows of 3 / 10 / 25 games; bootstrap over recent games widens the interval for small windows instead of lowering the index.

## Usage Surprise Score (USS)
`z = (FGA_i − E[FGA_i]) / sd_pred` over the last-n games, with the expectation from the cutoff-eligible usage model (or the shrunk pre-window share); two-sided tail probability; evidence strength from eligible team attempts. Surprise ≠ confirmed role change.

## Change-points
Across games (binary segmentation on per-game shares, BIC) and within a game (BOCPD on minute bins). Each flag carries sample sizes and a reliability class; `validation.role_change` reports predictive value and false-positive rate.
