# Scoring Dependence and Latent States

`stryke/q2/latent.py` tests hypotheses rather than assuming them (`state/readiness/latent.json`).

1. **Overdispersion** — is team Q2 scoring more variable than independent possessions imply? `Var(pts | n) = nσ²` vs `nσ² + n²τ²` (game-level effect); held-out Gaussian log score of realised Q2 points under both.
2. **Serial dependence** — does a team's previous Q2 possession (scored or not) change `P(score)` beyond the possession origin? Held-out log loss with beta-binomial shrinkage.
3. **Path permutation tests** — two nulls on each game's own Q2 scoring:
   - *scoring order*: permute who scored at each scoring time (ignores possession alternation — a naive event-level independence null);
   - *possession values*: keep the alternating possession sequence and times, permute each team's possession point values among its own possessions — the independent-possession null a possession-based simulator implements.
   Statistics: largest run, longest drought, lead changes, margin excursion range, time to first ±5; observed vs null mean, 95% CI, per-game PIT.
4. **Home/away dependence** — benchmark M5 with the fitted residual ρ vs the same model with ρ = 0 (`M5_q1_rho0`).

## Interface consequences for MACHINE

- Sample possessions in their alternating order; never sample scoring events independently of possession (the scoring-order null overstates runs and excursions).
- If the possession-value null reproduces runs, lead changes and excursions, independent possession sampling is adequate for those path statistics; any statistic where the observed value departs from that null (droughts in the dev run) must be reproduced by conditioning (bonus, foul state, end-of-quarter behaviour) and checked against the path labels.
- No latent game-level scoring environment is assumed unless the overdispersion test supports it.
