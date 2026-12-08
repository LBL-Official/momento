# STRYKE-NCAAB player features — coverage on the college feed

Written 2026-12-04 from the 2026-27 derived store (`~/MomentoArchive/ncaab/stryke/features/derived.duckdb`, built by `ncaab/stryke/features/derive.py`
from the raw-first ESPN college play-by-play in the STRYKE-NCAAB store). Research only; nothing here trades. College priors are fit on 2026-27 only;
2024-25 / 2025-26 are never used for fitting.

## Data actually present (2026-27, games completed through 2026-12-02)

| Element | ESPN college feed | Coverage measured |
|---|---|---|
| Games / events | play-by-play + box, 2 x 20 min halves, 5-min OT | 1,769 completed games (2026-11-01 to 2026-12-02), 859,345 plays, 251,177 reconstructed possessions (142/game) |
| Shot location | `coordinate_x/y` on every shot play (feet, basket at (25, 0.4); fitted against the "N-foot" text, MAE 0.33 ft); ESPN sentinel -214748340 = no location | 211,388 of 211,388 shots located (100.0%); 3PA 86,705 |
| Shot type | parsed from play text (layup, dunk, jumper, pullup, step-back, floater, hook, tip, turnaround, fadeaway, driving) | all shots |
| Assists | `athlete_id_2` on made shots | all made shots |
| Steals / blocks | separate plays at the same clock, attached to the turnover / shot | steal on 26,017 of 45,585 turnovers (live-ball share) |
| Substitutions | "X subbing in/out for T" with athlete id | the only source of who is on the floor |
| On-court five | reconstructed from box starters (post-game flags) + substitutions; same-clock groups resolved (a sub logged before the actor's own action is handled) | 1,584 of 1,769 games pass every quality check (89.5%); failures: five-per-side 92, duplicate player 56, inactive on court 12, OREB double count 68, score mismatch 3 |
| Players | ESPN athlete id | 8,949 players with minutes; 1,792 with >= 8 games and >= 150 on-court minutes ("core rotation") |

Not in the college feed (so never fabricated): shot clock; touches, passes, time of possession; shot contest / catch-and-shoot vs off-the-dribble; who drew a
non-shooting foul; tracking; any official lineup (only substitutions); starters before tip. Left/right on the court map is the feed's own frame (not verified as
the shooter's perspective). College rules used: halves, 30 s clock (not observable), bonus at the 7th team foul per half (1-and-1) and 10th (double),
5 fouls disqualify, 40-minute games = 200 player-minutes.

## Per-feature table

`supported` = same definition as NBA on observed/reconstructed inputs; `partial` = computed with the stated limitation (the UI labels it);
`unavailable` = not computed, the UI shows "Unavailable for college: reason". Coverage is the exposure of a core-rotation player
(typically 9-12 games, ~450-700 possessions on court).

| Feature | Name | Status | What differs from NBA / why |
|---|---|---|---|
| `css` | Conditional Shot Share | supported | Possession frame from reconstructed lineups; share of team FGA while on court. Needs the game to pass five-per-side quality. |
| `ure` | Usage Redistribution Elasticity | partial | Raw and shrunk on/off only; the model-adjusted counterfactual (conditional-logit usage model) is not built for college. |
| `uef` | Usage–Efficiency Frontier | supported | Game-level (usage, xPTS/FGA) P-spline; xPTS from the NCAAB shot model fit on 2026-27 only; fewer games than NBA, so wider bands. |
| `oei` | Offensive Event Intensity | supported | Possession-ending FGA / FT trip / turnover credited via ESPN plays; priors fit on the scope's own players; ESPN team turnovers are team-attributed. |
| `rsi` | Role Stability Index | supported | Event mix, zone mix and usage windows; needs at least 4 games. |
| `uss` | Usage Surprise Score | partial | Expectation = shrunk pre-window share only (no usage model); 1/5 structural prior. |
| `xsv` | Expected Shot Value | partial | Shooter-agnostic quality = location surface + shot mechanics + game state; NO defender/contest/shot-clock/catch-and-shoot inputs; conversion is in-sample for the player. |
| `csmr` | Contextual Shot-Making Residual | partial | Residual against the NCAAB quality model (no defence terms), game-clustered seeded bootstrap. |
| `sdd` | Shot-Diet Distribution | partial | Zone/geometry from ESPN coordinates (~99% of 2026-27 shots; unlocated excluded and counted); left/right is the feed frame; no catch-and-shoot or contest split. |
| `sdd_drift` | Shot-Diet Drift | partial | As SDD; needs at least 4 games with located attempts. |
| `sgp` | Shot Geometry Preference | partial | Located attempts only; half-court grid in tenths of feet; left/right is the feed frame. |
| `sss` | Shot Selection Surplus | partial | Surplus vs league xPTS in (origin x half x margin band) strata of the same scope; same model limits as xSV. |
| `scev` | Second-Chance Expected Value | supported | Offensive-rebound continuations are observed (team rebounds included in the team view; player view = credited rebounds). Prior strength fitted from the 2026-27 between-rebounder variance. |
| `orrp` | Offensive Rebound Recovery Probability | supported | Missed FG / last FT and the live vs team rebound split are observed; league rate and prior strength fitted on 2026-27 team data. |
| `fgi` | Foul-Generation Intensity | partial | FT trips are observed and credited to the shooter (the only foul-drawing signal); who drew a non-shooting foul is not in the feed. Bonus (7th/10th team foul in the half) is reconstructed from foul events. |
| `tsm` | Turnover Severity Mix | supported | Turnovers are observed; type is parsed from the ESPN play text (no sub-type field); steals attach at the same clock; team turnovers are team-attributed. |
| `poe` | Possession-Origin Efficiency | supported | Origin is reconstructed from the previous possession's terminal event exactly as for the NBA; no shot clock, so no transition-by-clock refinement. |
| `tacr` | Tempo-Adjusted Creation Rate | partial | Needs the xSV shot-quality model (fork A); shots without coordinates are excluded from xPTS; free throws from fitted FT%. |
| `lie` | Lineup Interaction Effect | partial | Needs reconstructed five-man units; games failing quality 'possessions' (substitution reconstruction not five-a-side) are excluded; penalties and minimum pair possessions are rescaled to the sample. |
| `tsmi` | Teammate Shot-Mix Influence | partial | Teammate on/off from reconstructed fives; zones only for located shots; 20 located attempts per state (NBA 40). |
| `sce` | Stint-Conditioned Efficiency | supported | Stints reconstructed from substitutions; stint age restarts at the second-half tip (halftime is a 15-minute rest). |
| `psa` | Post-Substitution Adaptation | supported | Substitution events with player ids are observed (in/out); same-clock subs grouped. |
| `ore` | Offensive Role Entropy | partial | Per-lineup entropy over reconstructed fives; terminal credit from end_pid (team-attributed endings reported as coverage). |
| `cps` | Conditional Performance Surprise | supported | Player-window surprises against the pre-window expectation (rescaled prior strength 40); rim share on located shots only. |
| `decayed_rate` | Recency-weighted event intensity | supported | Exposure on the 40-minute game clock; per-period plain rates are h1 / h2 / ot (no quarters); prior exposure bounds 3-40 min. |
| `changepoint` | Role change-point detection | supported | Binary segmentation across games and BOCPD within a game on 1-minute bins (game minute 0-40+). |

## NBA feature families -> what the college data supports

| NBA family | College result |
|---|---|
| Possessions / ends of possession, origin | supported (reconstructed; OREB continues a possession; team rebounds / team turnovers are team-attributed) |
| Usage (CSS, OEI, RSI, USS, UEF) | supported / partial (no touches: shot-share and possession-ending usage only) |
| FGA / FTA / TOV / OREB credit | supported (box reconciles: possession FGA = box FGA) |
| TS / eFG | supported (box-derived, shown in the Advanced Stats tab) |
| Foul drawing | partial: only shooting fouls (FT trips credited to the shooter) |
| Shot location, zones, hot zones, xSV, make residual, selection surplus | partial: ~100% located in 2026-27; model has no defender / contest / clock terms |
| Role stability, usage surprise, shot-diet drift | supported / partial (min 4 games) |
| Teammate interaction, lineups, on/off | partial: reconstructed fives; only games passing the lineup check |
| Stints / stint age | supported (restart at the second-half tip) |
| Consistency / trends, changepoints, multi-horizon | supported |
| Game log | supported |
| Transition (fast break flag), second-chance flag | proxy only (origin + time into possession; after-OREB) |
