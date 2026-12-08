# SM V1 checkpoint coverage and reconciliation (spec §2)

Basis: **event-time replay of the stored (corrected) archive**; the store holds no recorded first-receipt times for backfilled games, so receipt-time replay is a reconstruction (wallclock + lag) and is labelled as such. Non-D-I = a team with no D-I conference in the store; reported separately.

## 2026-27 — 1633 completed games with plays

| class | n | pregame | halftime (reliable) | media_2h observed | media inferred-only | OT | neutral |
|---|---|---|---|---|---|---|---|
| ALL | 1633 | 1633 | 1633 (100.0%) | 1626 (99.57%) | 4 | 68 | 269 |
| D1_VS_D1 | 1294 | 1294 | 1294 (100.0%) | 1291 (99.77%) | 3 | 68 | 267 |
| D1_VS_NONDI | 338 | 338 | 338 (100.0%) | 334 (98.82%) | 1 | 0 | 2 |
| NONDI_VS_NONDI | 1 | 1 | 1 (100.0%) | 1 (100.0%) | 0 | 0 | 0 |

Reconciliation (ALL games):

- final_replay_vs_games: {"n": 1633, "match": 1625, "pct": 99.51}
- last_play_score_vs_games: {"n": 1633, "match": 1625, "pct": 99.51}
- box_points_vs_games: {"n": 1633, "match": 1633, "pct": 100.0}
- scoring_play_sum_vs_games: {"n": 1633, "match": 1631, "pct": 99.88}
- halftime_consistent: {"n": 1633, "match": 1632, "pct": 99.94}
- possessions: {"n": 1630, "mean_replay_minus_box": -3.794279141104294, "mae": 5.571947852760736, "within_3": 32.27}
- possessions_box_convention_from_plays: {"n": 1630, "mean_minus_box": -0.014493865030674846, "mae": 0.08026073619631902, "within_1": 99.57, "note": "same formula on plays vs on box counts: differences are play/box count mismatches only"}
- fouls_personal_plus_technical_rows: {"n": 1630, "exact": 95.58, "mae": 0.06503067484662577}
- fouls: {"n": 1630, "exact": 79.57, "mae": 0.32085889570552145}
- minutes_box_200_rule: {"n": 1631, "both_teams_within_1_min": 1525, "pct": 93.5}

Event quality: games with duplicate plays 0, clock-order violations 0, score-order violations 633, games with plays lacking wallclock 0 (they cannot be receipt-replayed).

## 2025-26 — 6275 completed games with plays

| class | n | pregame | halftime (reliable) | media_2h observed | media inferred-only | OT | neutral |
|---|---|---|---|---|---|---|---|
| ALL | 6275 | 6275 | 6274 (99.98%) | 6249 (99.59%) | 25 | 326 | 703 |
| D1_VS_D1 | 5740 | 5740 | 5739 (99.98%) | 5714 (99.55%) | 25 | 324 | 696 |
| D1_VS_NONDI | 535 | 535 | 535 (100.0%) | 535 (100.0%) | 0 | 2 | 7 |
| NONDI_VS_NONDI | 0 | 0 | 0 (None%) | 0 (None%) | 0 | 0 | 0 |

Reconciliation (ALL games):

- final_replay_vs_games: {"n": 6275, "match": 6269, "pct": 99.9}
- last_play_score_vs_games: {"n": 6275, "match": 6269, "pct": 99.9}
- box_points_vs_games: {"n": 6275, "match": 6275, "pct": 100.0}
- scoring_play_sum_vs_games: {"n": 6275, "match": 6260, "pct": 99.76}
- halftime_consistent: {"n": 6275, "match": 6275, "pct": 100.0}
- possessions: {"n": 6274, "mean_replay_minus_box": -2.9738683455530768, "mae": 5.081590691743704, "within_3": 36.79}
- possessions_box_convention_from_plays: {"n": 6274, "mean_minus_box": 0.041640102008288174, "mae": 0.11279088300924452, "within_1": 99.22, "note": "same formula on plays vs on box counts: differences are play/box count mismatches only"}
- fouls_personal_plus_technical_rows: {"n": 6274, "exact": 96.78, "mae": 0.05148230793751992}
- fouls: {"n": 6274, "exact": 77.49, "mae": 0.3917755817660185}
- minutes_box_200_rule: {"n": 6275, "both_teams_within_1_min": 6265, "pct": 99.84}

Event quality: games with duplicate plays 0, clock-order violations 0, score-order violations 2358, games with plays lacking wallclock 0 (they cannot be receipt-replayed).

## 2024-25 — 6135 completed games with plays

| class | n | pregame | halftime (reliable) | media_2h observed | media inferred-only | OT | neutral |
|---|---|---|---|---|---|---|---|
| ALL | 6135 | 6135 | 6122 (99.79%) | 6114 (99.66%) | 13 | 320 | 721 |
| D1_VS_D1 | 5652 | 5652 | 5640 (99.79%) | 5633 (99.66%) | 13 | 320 | 714 |
| D1_VS_NONDI | 483 | 483 | 482 (99.79%) | 481 (99.59%) | 0 | 0 | 7 |
| NONDI_VS_NONDI | 0 | 0 | 0 (None%) | 0 (None%) | 0 | 0 | 0 |

Reconciliation (ALL games):

- final_replay_vs_games: {"n": 6135, "match": 6064, "pct": 98.84}
- last_play_score_vs_games: {"n": 6135, "match": 6064, "pct": 98.84}
- box_points_vs_games: {"n": 6135, "match": 6135, "pct": 100.0}
- scoring_play_sum_vs_games: {"n": 6135, "match": 5290, "pct": 86.23}
- halftime_consistent: {"n": 6122, "match": 6122, "pct": 100.0}
- possessions: {"n": 6132, "mean_replay_minus_box": -3.2400236464448793, "mae": 5.156608773646445, "within_3": 35.49}
- possessions_box_convention_from_plays: {"n": 6132, "mean_minus_box": -2.756033920417482, "mae": 2.7939334637964777, "within_1": 52.07, "note": "same formula on plays vs on box counts: differences are play/box count mismatches only"}
- fouls_personal_plus_technical_rows: {"n": 6132, "exact": 95.04, "mae": 0.08936725375081539}
- fouls: {"n": 6132, "exact": 80.12, "mae": 0.337573385518591}
- minutes_box_200_rule: {"n": 6133, "both_teams_within_1_min": 6117, "pct": 99.74}

Event quality: games with duplicate plays 0, clock-order violations 0, score-order violations 1032, games with plays lacking wallclock 2798 (they cannot be receipt-replayed).

