# Probability Calibration

Mandatory principle: an event predicted at 60 % over an evaluation population should occur about 60 % of the time within sampling uncertainty — checked per bucket, never only on the average.

| quantity | where | proper score | reliability |
|---|---|---|---|
| player participation | `rotation_evaluation.json` → `participation` | Brier, log loss | 10 buckets; by role, report status, group, tier, team, fouls |
| Q2-opening lineup (joint) | `rotation_evaluation.json` → `opener_joint` | log loss of the actual five, top-k | p_actual vs hit |
| substitution hazards | `substitution_hazard` | Σ predicted vs Σ realised exits by bucket | ratio per bucket |
| return to court | `return_to_court` | Brier | 5 buckets |
| minutes | `minutes` | MAE | 80 % interval coverage |
| shot selection (zone) | `ablation_events-*.json` → `zone` | multiclass log loss | top-1 |
| shot making | `ablation_events-*.json` → `make` | log loss, Brier | 10 buckets (E) |
| fouls (trip) / turnovers / rebounds | `ablation_events-*.json` | log loss, Brier | — |
| possession duration | `ablation_events-*.json` → `duration` | MAE of the median forecast | — |
| Q2 outcome mix by clock | `transitions_evaluation.json` | multiclass log loss | P(made_fg) by bucket |
| Q2 scoring (margin, total) | `q2b-*.json` | CRPS, log score | PIT histogram, 50/80/90 coverage, P(home wins Q2) reliability |
| team assimilation | `assimilation-*.json` | MAE, CRPS | — |
| player Q2 share | `assimilation-*.json` → `player_eval` | binomial NLL | posterior share buckets |

Model (epistemic) uncertainty is reported separately from sampling uncertainty: bundle sds (`p_use_sd`, `p_make_sd`), ridge residual sds, bootstrap CIs on every aggregate; finite-simulation uncertainty is MACHINE's and is not mixed in.

## Dependence validation (`state/readiness/dependence.json`)

Observed associations with CIs: home vs away Q2 scoring (raw and residual), attempts vs efficiency, usage vs lineup composition (excess within-game share variance across lineups), OREB vs possession duration, Q1 fouls vs Q2 minutes, substitutions vs scoring, stint age vs shot rate. `interface_consequences` lists what MACHINE must not sample independently: duration conditional on outcome **and** OREB continuation; joint home/away draws; shooter conditional on the five; minutes conditional on fouls.
