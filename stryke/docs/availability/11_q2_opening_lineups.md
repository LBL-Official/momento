# 11. Q2-Opening Lineup Prediction

Cutoff: the wallclock of the last Q1 event + 45 s feed latency (`snapshot.q1_cutoff`). Inputs: everything in chapters 6–9 as of that instant. Output: P(open Q2) per player (logit × P(enter)), the joint distribution over fives, expected first substitutions (hazards), bench re-entry, Q2 minutes with intervals, and the opening-distribution entropy as scenario coverage.

The realized Q2-opening lineup is a label (`rotation.labels.q2_facts`) revealed only after the forecast is frozen (`/api/rotation/labels/{gid}?reveal=true`; the UI hides it until the user asks). `observed.q2_opening_lineup_known = false` in the context unless a confirmed observation with a receipt time before the cutoff exists (live Tier A only). Baselines: last-10 Q2 opener rates; the Q1-rule (the five on court at the buzzer).
