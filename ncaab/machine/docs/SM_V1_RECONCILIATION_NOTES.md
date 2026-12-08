# Possession and foul reconciliation: causes and conventions (2026-12-04)

Measured on 2026-27 completed games with plays (1 630 with box counts), `tools/checkpoint_coverage.py`.

## Possessions
| quantity | vs box formula `FGA - OREB + TOV + 0.475 FTA` | result |
|---|---|---|
| replay `Builder.poss_n` (lcommon.events, closed possessions by side change) | mean -3.8, MAE 5.6, within 3 only 32 % | **different quantity**, not a data error |
| same formula on the PLAY rows (`checkpoints.box_possessions`) | mean -0.01, MAE 0.08, within 1 = 99.6 % | reconciles |
Cause: the play feed agrees with the box on every component (per team-game equal: FGA 99.8 %, FTA 99.9 %, OREB 99.9 %, TOV 99.6 % in 3 259 team-games; `Dead Ball Rebound` is NOT an offensive rebound, counting it breaks OREB 5 % -> 95 % off). The shortfall is the Builder's convention: it counts a possession only when the ball changes sides, so an offensive rebound, a dead-ball sequence or consecutive trips by one team (one-and-one, and-one, held-ball arrow) merge into one "possession", while the box formula counts every FGA/TOV/FT trip. Neither is wrong; they are different definitions.
Resolution: every checkpoint state now carries `possessions_box_convention {home, away, total, components, formula}` (play-based, comparable to every historical box number and to team pace priors); `poss_n` stays as the live methods' closed-possession count and is documented as biased about -3.8 per game against the box convention. The 0.475 FT weight is a convention, so the quantity is an estimate. 2024-25 does not reconcile (box-convention within 1 = 52 %: that season's feed labels differ), so it is not used for pace calibration.

## Fouls
Box PF = PersonalFoul + Technical Foul rows: exact per team-game 97.7 % (3 184 of 3 259), residual -1 in 70 team-games (one extra foul row), others 5. Per game (both teams) exact 95.6 % (2026-27), 96.8 % (2025-26), 95.0 % (2024-25). The earlier 79.6 % compared the Builder's per-athlete personal-foul sum, which omits technical fouls and fouls without an athlete id (35 rows) or with a team id that is neither team (13 rows, now counted in `state.team_fouls_unknown`). Use the row-count definition for reconciliation; `player_fouls` stays athlete-keyed for foul-trouble state.

## Open (not explained)
- 75 team-game foul mismatches (-1 mostly): a duplicate/corrected foul row suspected; not separable without revision history (the store keeps the final revision only).
- Final replay score vs games table differs in 8 of 1 633 games, box minutes miss the 200 (+25 per OT) rule in 6.5 % of 2026-27 games (0.2 % in 2025-26): box/ESPN data defects, listed per game by `tests/verify_sm_v1/test_reconciliation_all.py`.
