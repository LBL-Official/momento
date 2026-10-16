# 7. Probabilistic Player Availability

`P(active)` · `P(starts | active)` · `P(plays | active)` · `P(minutes | plays, context)` are separated.

- `P(eligible)` for group C: `(played + 1) / (gp + 2)` over the team's last 15 completed games, × 0.55 (questionable) / 0.2 (doubtful) / 0.9 (probable), bounded [0.02, 0.98].
- `P(enter Q2 | X)`: L2-logistic on Q1 minutes, Q1 start, on-court at the buzzer, fouls, bench rest, stint age, prior mpg / start rate / played rate, role rank, eligibility prior, margin, home, group indicators, prior Q2 minutes / entry / opener rates (last 10 games), number of Q1 participants; multiplied by the eligibility prior for groups C/E.
- Minutes: ridge regression of Q2 minutes given entry on the same features; residual sd; team reconciliation to 60 player-minutes; 80% interval.
- Scenarios (not participate / normal / reduced / restriction / early exit) are represented through the mixture P(enter) × minutes distribution and the hazard-simulated exit probabilities; a documented restriction is read from the report reason category when present.

Validation: `rotation/backtest.py` — Brier and log loss of P(enter Q2) over the **entire candidate universe** (not survivors), minutes MAE and 80% coverage, by replay tier, with game-clustered bootstrap intervals (chapter 18/22). A calibrated pregame availability model from status + hours-to-tip requires the status histories for many games: it is produced from the backfilled reports (chapter 22) and reported there with its coverage.
