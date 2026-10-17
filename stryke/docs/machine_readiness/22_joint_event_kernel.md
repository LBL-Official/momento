# Joint Basketball Event Modeling

`stryke/q2/kernel.py` estimates ONE coherent conditional distribution `P(next play-event class, elapsed game clock | S_t)` — the transition contract MACHINE samples from. No simulation loop runs here.

## State

`phase` (LIVE / REB / FT / DEAD), `origin` (how the phase was reached), shot-clock proxy (seconds since the offence gained the ball: 0-4 … 20+; play-by-play has no shot clock), Q2 remaining bucket, offence margin band, bonus, offence team. The phase machine is deterministic from observed events (made shot → LIVE for the other team, miss → REB, shooting foul → FT, non-shooting foul / violation → DEAD, free throw x of y …).

## Classes and structural zeros

17 closed classes (FGA made / missed, FT made / missed, offensive / defensive rebound by player / team, player / team turnover, shooting / personal / offensive / technical foul, jump ball, violation, period end). Each phase allows only its legal next classes; the model has exact zeros outside them, so impossible transitions cannot be sampled. Observed transitions outside the graph are counted per season as feed anomalies, excluded from fitting and scoring and reported (the feed's dead-ball team rebound between free throws is legal).

## Estimation

Discrete-time competing risks over game-clock bins: hazards `h_c(b | S)` from life-table counts (an interval reaching the end of the quarter is censored and its mass is `PERIOD_END`), hierarchical backoff phase → +origin → +shot clock → +Q2 clock → +margin/bonus with α pseudo-observations at risk. Depth and α are chosen on the last training season (never on the test season). An online, shrunk team-by-class multiplicative effect is evaluated as a variant.

## Chain for a full transition (sampling contract)

1. Bin from the survival chain, class within the bin (`state_distribution().sampling`).
2. Participants: shooter from the bundle's `P(shooter | five)`; turnover / foul actor likewise.
3. Subtype: zone `P(zone | shooter)`, turnover type, foul type (`q2/transitions.py` empirical mixes).
4. Result: `P(make | shooter, zone)`; free-throw outcomes by FT%.
5. Rules: and-one, free-throw counts, bonus, technicals.
6. Continuation: rebound kind after a miss (`OREB_*` continues the possession).
7. State update by the phase machine.

## Evaluation (held out, chronological)

Joint log score per event, class log loss / Brier, timing CRPS / MAE / PIT, reliability of `P(FGA made)`. Baselines: league by phase, league by phase + origin, independent class and timing given the phase, previous-season full model, the online team variant. Results: dashboard **Models → Joint event kernel**, `state/readiness/event_kernel.json`.

API: `GET /api/q2/kernel/{gid}?phase=&origin=&sc=&rem=` (kernel trained on the three seasons before the game's).
