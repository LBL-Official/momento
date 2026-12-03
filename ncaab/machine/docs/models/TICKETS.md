# Tickets (M5-M8 NCAAB), none of these has placeholder output behind it

| id | what cannot transfer / is open | blocker | next step |
|---|---|---|---|
| TK-M5-PLAYER | NBA M5's per-player ridge on 5v5 stints | STRYKE-NCAAB has no on-court lineups (plays carry no lineup); player impact from box scores only | derive substitution-based stints from `sub` plays (period clock + substitutions), validate coverage on 2026-27 before any player ridge; until then team-level M5 is the registered form |
| TK-M5-VENUE | home term not decomposed (venue, travel, neutral-by-name) | one month | revisit after conference play starts |
| TK-M6-DATA | six-learner stack validated | 221-800 training rows (NBA ~10,000+); OOF scaled down; slope 0.69 | re-evaluate with the pre-registered NBA scale only when >= ~2,000 qualifying games exist; no ensemble weight meanwhile |
| TK-M7-DATA | RF selection is essentially noise (110 DEV rows) | same | same; keep raw and calibrated; variant selection optimistic |
| TK-CAL-1 | Platt on small OOF hurts M7 and M8 (EVAL raw better than calibrated) | n_oof 100-300 | v1.1 rule fixed now, not on EVAL: identity calibrator until n_oof >= 400; new version, recompute |
| TK-M8-XLEAGUE | published NBA coefficients do not transfer (log loss 2.28, 16% saturated) | different league | keep refit as registered form, published as reference only; do not average |
| TK-AVAIL-2 | excess-absence availability feature | lost value tracks star quality here | design on DEV, register, then EVAL |
| TK-AVAIL-3 | no college injury listing source | no feed | build/collect announcements; calibrate a status table from 2026-27 listings only |
| TK-BASE-1 | stronger baseline | Elo has no conference prior; M5/M1 do | add a conference-aware Elo to the benchmark set before any "beats baseline" is published |
| TK-CLOSE | market comparison uses a stale pre-tip line (281 games) | no closing line | use Kalshi/closing capture once an NCAAB archive exists |
| TK-REFIT | constants frozen from DEV 2026-11-17 | one month | refit as a new version after conference play (target mid-January); the public page shows `development` until then |
