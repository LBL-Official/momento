# Q2 Event Transition Models

Source: `stryke.q2.transitions` (`GET /api/q2/transitions/{gid}`, inside the context as `predictive.transitions`), evaluation `state/readiness/transitions_evaluation.json`.

## Event system (closed categories)

- possession terminal: `made_fg | missed_fg | ft_trip | turnover | end_period | no_usage_event` (exhaustive, exactly one)
- after a missed FGA: `oreb_player | oreb_team | dreb_player | dreb_team` (continuation only through `oreb_*`)
- foul: `shooting | non_shooting_personal | offensive | technical | other`
- turnover: `bad_pass | lost_ball | offensive_foul | traveling | shot_clock | out_of_bounds | other`
- possession origin: `after_made_fg | after_def_rebound | after_turnover | after_ft | period_start | other_dead_ball`

## Two sources, labelled

**Bundle** (`models.machine.infer`, cutoff-eligible, knowledge cutoff enforced — a later bundle raises `CutoffViolation`): for each offence, `P(shooter)` over the five (sums to 1), terminal outcome `fga / ft_trip / turnover`, per player `P(zone | player)`, `P(make | player, zone)` with sd, `P(oreb | miss, zone)`, expected points, FT%, `P(tov | use)`, `P(ft | use)`, duration quantiles by outcome, xPPP, defensive indices. Chains are conditional: `P(shooter)·P(zone|shooter)·P(make|shooter,zone)`.

**Empirical Q2** (prior games before the date; team mixes shrunk to league with 200 pseudo-events; previous-season league fallback when < 100 prior games): outcome mix by Q2 clock bucket (12–9, 9–6, 6–3, 3–0), origin mix, duration quantiles by origin, rebound-kind split, foul-type mix, turnover-type mix, free-throw trip attempt mix, FT%, substitutions per Q2 minute.

`validate()` checks every exhaustive distribution sums to one (|Σp − 1| < 1e−6) and every probability is in [0, 1]; the context validator inherits it.

## Updateability

The state is re-queried after every event (new fives / clock / score → new bundle state; the empirical mixes are clock-bucketed). No simulation loop exists here.

## Held-out evaluation

Multiclass log loss of the empirical mixes estimated as of the split date on Q2 events of later games vs uniform and vs the previous-season mix; reliability of `P(made_fg)` by bucket. Smoke (2025-26, 150 games): outcome-by-clock 1.293 vs uniform 1.792; rebound kind 1.039 vs 1.386; foul type 0.998 vs 1.609; turnover type 1.567 vs 1.946; `P(made_fg)` reliability within 0.011. The previous-season mixes are equally good — Q2 league mixes are stable year to year, which is itself a useful finding for MACHINE's priors.
