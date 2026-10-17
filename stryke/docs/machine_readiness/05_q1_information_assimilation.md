# Q1 Information Assimilation

Source: `state/readiness/assimilation-*.json` (`stryke.q2.assimilation.run`, `GET /api/readiness/assimilation`); per game inside the Q2PredictionContext (`predictive.assimilation`); per player `GET /api/q2/player/{pid}/{gid}` and the player **Q2 12:00** tab.

## Team level

Prior: the pregame strength model (benchmark M4 columns: league mean as of date, team Q2 for/against, full-game offence/defence PPP, pace, previous season, home, rest). Evidence vector `e` (19 Q1 variables: scoring surprise for/against, shot-value surprise for/against, pace surprise, PPP for/against, TOV, OREB, fouls both sides, FTA, substitutions, bench-minute share, starters deviation, minutes surprise, expected minutes absent both sides, 3PA). Update:

`posterior = prior + w₀ + Σ_k w_k · (e_k − μ_k)/σ_k`, ridge λ = 1 on standardised evidence, fitted on earlier seasons only.

Each `w_k` is the carry-over of one standard deviation of that Q1 surprise into Q2 points. A univariate pass reports every variable's raw carry-over with a game-clustered CI, so "does 70 % Q1 shooting persist" is answered by `q1_shot_surprise`'s weight (small). `q1_scoring_persistence_slope` is the slope of the Q2 residual on the Q1 residual; `variance_explained_by_q1` the share of Q2 residual variance the evidence removes in training.

Evaluation on held-out later seasons: prior-only MAE vs posterior MAE vs the naive "Q2 = Q1 points" carry-forward, with a bootstrap CI on posterior − prior.

## Player level

`posterior_share = prior + n_q1/(n_q1 + k) · (q1_share − prior)` with `prior = (prior_fga + 40·0.2)/(prior_team_fga_on + 40)` over the season's prior games and `k` chosen by binomial likelihood on training seasons (grid 5–160). Held-out: binomial NLL per team FGA for prior / naive Q1 / posterior, reliability of the posterior share, and the split by role (high / mid / low usage).

## What the player sees (Q2 12:00 tab)

Pregame expected share and its exposure, Q1 observed share, surprise, the weight applied, the posterior Q2 share; plus the rotation context (P(enter), P(open), expected minutes with interval, P(on court at half)), the most likely opening five, confirmed-unavailable teammates, the conditional shooter probability and expected shot selection from the transition set, model versions. The realised Q2 is shown only after "enter evaluation mode".
