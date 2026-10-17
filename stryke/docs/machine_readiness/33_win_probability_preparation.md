# Final-Game Win-Probability Preparation

`stryke/q2/wp.py` prepares the data contract for `P(home wins the final game | information at S_t)` — a MACHINE prerequisite that is NOT built here.

- `wp_states`: every eligible game × minute of game time (regulation and overtime): period, clock, score, margin, possession, team fouls in the period, regulation time remaining, point-in-time strength priors (offence / defence PPP), information cutoff.
- `wp_labels`: final points, `home_win`, `went_to_ot` — a separate table read only with an evaluation token; the outcome never enters a state row.
- A **DIAGNOSTIC** logistic baseline (margin, margin/√remaining, remaining fraction, possession, strength) trained on earlier seasons and scored on a later one proves the labels are usable. It is labelled diagnostic, is not served to MACHINE and is not a calibrated win-probability model.

Halftime-leader probabilities are not final-game win probabilities; M5/M7 Q2 scoring distributions are not win-probability models.
