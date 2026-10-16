# 9. Lineup and Interaction Intelligence

## Lineup Interaction Effect (LIE)
Per team-season ridge regression on possession points: intercept, offence indicator, own-player-on-offence effects, own-player-on-defence (allowed) effects, offensive pair interactions for pairs with ≥ 150 shared possessions, and game-state controls (blowout, fourth period, close). Penalties λ_player = 30, λ_pair = 300 (strong partial pooling); effects per 100 possessions with a 90% game-clustered bootstrap interval. Small-sample pairs shrink to zero and carry wide intervals. Team-level results feed the pairwise matrix on the player's Lineup tab.

## Teammate Shot-Mix Influence (TSMI)
For each frequent teammate: the player's zone mix with the teammate on vs off (Dirichlet-smoothed), per-zone percentage-point deltas, JSD/ln2, rim / three / pull-up shares, Δ expected shot value (quality), bootstrap interval on the three-point-share delta; ≥ 40 attempts per state.

## Stint-Conditioned Efficiency (SCE)
Event intensity, shot share, xSV, points per attempt, FG%, three share, turnover rate and team points per 100 by stint-age bin (0–2, 2–4, 4–6, 6–8, 8–12, 12+ minutes since the last entry), a kernel-smoothed attempt-rate curve, and defence (opponent points per 100) by the player's own stint age. An observational fatigue / rotation proxy; exertion is not measured.

## Post-Substitution Adaptation (PSA)
Player event rates in the 0–2, 2–5 and 5+ minute windows after a substitution on his team, by substitution type (primary scorer out / in, multi-substitution, any), gamma–Poisson shrunk toward the player's base rate, with Δ vs base; immediate vs persistent change separated.

## Offensive Role Entropy (ORE)
`H_norm = −Σ p_i ln p_i / ln 5` across the five on court for shot attempts, credited terminal events and points, per lineup (and per lineup stint within a game as a time series). Team-attributed endings are reported as coverage, never forced into the five.

## Conditional Performance Surprise (CPS)
Standardized surprises for the last-n games vs pre-window expectations (shot frequency, turnovers, trips, offensive rebounds, three share, rim share, shot making vs the conversion model, team points per possession on court) with Benjamini–Hochberg flags at q = 0.10.
