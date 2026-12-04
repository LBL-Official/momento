# SM V1 §3 B: scoring and defensive matchup features (`ncaab-matchup/1.0`) — 2026-12-03

Code `backend/ncaab_machine/matchup.py`; tools `backend/tools/m234/matchup_eval.py`; results `~/MomentoArchive/ncaab/machine/m234/eval/matchup_eval.json`; tests `tests/test_m234.py` (4 matchup tests).
Prior games only (ET date strictly before the target, PIT-known at the cutoff), 2026-27 only, one snapshot saved in every M2/M3/M4 Forecast: `extras["matchup"]`.

## Features (each kept as numerator / denominator)
| stat | definition | denominator | family |
|---|---|---|---|
| `tov` | turnovers / possessions (offence); the team's DEFENCE entry = turnovers it forces | possessions | attempt generation |
| `orb` | offensive rebounds / (OREB + opponent DREB); defence entry = allowed ORB% (1 - own DRB%) | rebound chances | attempt generation |
| `fg3_rate` | 3PA / FGA (2P/3P attempt mix; the 2P share is 1 - this) | FGA | attempt generation |
| `rim_share` | rim attempts (2-pointers within 6 ft of the basket, ESPN coordinates) / 2PA | 2PA | attempt generation (shot location) |
| `fta_rate` | FTA / FGA (foul drawing); defence entry = FTA allowed (foul propensity); `pf_rate` = fouls committed / possession is saved beside | FGA | attempt generation |
| `fg2_pct`, `fg3_pct`, `rim_pct` | makes / attempts | attempts | conversion |
| `ft_pct` | FTM / FTA | FTA | conversion |
Box scores carry no FT trips; FTA rate and FT% stand in (trip-level data would need the plays). Per team there are `off` and `allowed` blocks, each with `num, den, raw, shrunk, k, weight_data`; plus `n_games` and `conversion_luck_pts_per_game`.
**Valuable attempts vs conversion luck:** every rate is shrunk to the league rate, `(num + k*lg)/(den + k)`, with k per stat and per date from the between-team variance (method of moments, beta-binomial). At 2026-11-30, 622 teams, league rates and k: tov .181 / 190, orb .319 / 65, fg3_rate .411 / 73, fg2_pct .519 / 69, **fg3_pct .328 / 306**, fta_rate .348 / 34, **ft_pct .705 / 131**, rim_share .696 / 28, rim_pct .576 / 69: three-point and free-throw conversion are shrunk hardest (k 306 and 131 against 28-73 for attempt mix, with the usual caveat that turnover rate also needs k 190). Example 12-01, SMU: 84-of-199 on threes (42.2%) shrinks to 36.6%, with 40% weight on its own data. `conversion_luck_pts_per_game` = points per game the raw 2P/3P/FT conversion exceeds the shrunk conversion (SMU +5.1); across the 366 teams with 6+ games its sd is 2.4 points (5%-95%: -3.6 to +4.5): small-sample conversion luck is a few points per game, comparable to a team-strength gap.
**Matchup:** home offence vs away defence `e = off_shrunk(home) + allowed_shrunk(away) - league` per stat, and the reverse; saved as `expected_home_offence_vs_away_defence` / `expected_away_offence_vs_home_defence`. Modelling form: `mu_d_<stat>` (home e - away e), `mu_s_<stat>` (sum), `mu_d_luck`.
Field names for the strength/tempo layer (smv1-ncaab-model): matchup fields are all prefixed `mu_` / live under `extras["matchup"]`; they do not collide with `d_*`, `s_*`, `anet*` of M2.

## Does it add information? (`matchup_eval.py`, walk-forward 2026-11-20..11-30, 498 games, linear models, fixed alphas)
| inputs | win Brier | margin MAE | total MAE |
|---|---|---|---|
| A: M2 inputs (adjusted form, rest, neutral, availability proxy) | 0.1924 | 10.52 | 14.42 |
| B: A + 19 matchup inputs, shrunk | 0.1991 | 10.61 | 14.56 |
| R: A + the same inputs, raw (no shrinkage) | 0.1982 | 10.58 | 14.53 |
B - A: Brier +0.0067 [0.000, +0.013], margin MAE +0.10 [-0.10, +0.30], total MAE +0.14 [-0.08, +0.36]. **No gain: adding the matchup inputs does not improve and slightly worsens the linear model** at 300-800 training games (19 extra inputs, noisy). Shrunk vs raw: B - R Brier +0.0009 [0.000, +0.0018], margin +0.04 [-0.01, +0.09]: not separable (shrinkage cannot help when the features carry no usable signal at this sample). Decision: the matchup layer is saved with every prediction and available as an input (for the live simulator's per-team rates), but it is NOT added to M2 / M3 / M4 inputs.

## Coverage of the optional families (2026-27, store snapshot 2026-12-01)
| family | coverage | status |
|---|---|---|
| shot location | 191,222 of 195,296 shot attempts have court coordinates (97.9%), all 1,633 games; shooter id on 99.9% | **built** (`rim_share`, `rim_pct`; M3 zone shares) |
| transition / fast break | 0 plays flagged (no text or type) | **not buildable** from the college feed |
| scheme (zone / press) | none | not buildable |
| defender on shot | blocks and steals name the actor only (`athlete_id_2` empty on all 35,108); no defender-on-shot | not buildable (block / steal counts per player possible, not a matchup) |
Assists: 45,786 of 82,584 made field goals mention an assist (55%): usable for shot-creation research, not built here.

## Not done
Trip-level FT features (from the plays), a joint possession-level outcome model that consumes these rates (belongs to the simulator, §4.3), previous-season carry-forward of the rates (owner rule: 2026-27 only unless a dev partition is set).
