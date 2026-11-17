# Feature dictionary (decision-time = the strategy trigger instant, NOT the fill)

| feature | meaning | units | source | lookback / definition | availability timestamp | missing treatment | fixed discovery bins |
|---|---|---|---|---|---|---|---|
| `F1_open_price` | tip-off price of the team (c) | c | Kalshi trade tape / 1-min candle | last taker print before the ESPN tip within 30 min, else 1-min candle close | at the tip (before any decision) | missing -> own bucket | [50, 65, 75] |
| `F2_move_from_open` | trigger price - tip-off price (c) | c | trigger print - F1 | tip to trigger | trigger print | missing if F1 missing | [15, 30] |
| `F3_margin` | lead of the signalled team at the trigger (pts) | pts | ESPN play-by-play (plays known at t) | all plays with availability time <= t | play availability = running max of wallclock | missing if clock unreliable | [0, 5, 9] |
| `F4_secs_left` | regulation seconds left at the trigger | s | ESPN play-by-play | regulation seconds left | same | missing if clock unreliable | [1080, 1440, 1800] |
| `F5_lead_vs_time` | margin / sqrt(min left + 1) | pts/sqrt(min) | derived F3,F4 | F3 / sqrt(F4/60 + 1) | same | missing if F3 missing | [0.5, 1.5, 2.5] |
| `F7_total_pts` | total points scored so far | pts | ESPN PBP | home + away score at t | same | missing if unreliable | [90, 110, 130] |
| `F8_pace` | possessions per 48 so far | poss/48 | ESPN PBP | (FGA + 0.44 FTA - OREB + TOV) / 2 * 2880 / elapsed s; points/min fallback flagged by F8_method | same | never imputed | [96, 102] |
| `F9_spread_dev` | margin minus pregame-spread expectation (pts) | pts | ESPN summary pickcenter spread | margin - (-pregame spread) * elapsed fraction; pregame line only | pregame | missing without a line (2 live trades) | [-4, 4] |
| `F10_total_dev` | total pts minus pregame-total pace (pts) | pts | ESPN summary pickcenter total | total points - pregame total * elapsed fraction | pregame | missing without a line | [-5, 5] |
| `F11a_3pm_diff` | team 3PM - opp 3PM | count | ESPN PBP | team 3PM - opponent 3PM | same | missing if unreliable | [-1, 1] |
| `F12_reb_diff` | team REB - opp REB | count | ESPN PBP | team REB - opponent REB (team rebounds excluded) | same | missing if unreliable | [-3, 3] |
| `F13_min_since_le70` | min since the team's last print <= 70 | min | Kalshi tape | minutes from the team's last print <= 70 to the trigger (speed of the move) | trigger print | missing if never <= 70 | [2, 6] |
| `F14_vol_1m_std` | std of 1-min price changes, 10 min (c) | c | Kalshi tape | std of 1-min price changes over the 10 min before t | trigger print | missing with < 2 minutes of prints | [2, 4] |
| `F15_swing_15m` | max-min price, 15 min (c) | c | Kalshi tape | max - min of the team's prints over 15 min before t | trigger print | missing with no prints | [10, 20] |
| `F16_lead_changes` | lead changes so far | count | ESPN PBP | sign flips of the lead between non-zero leads | same | missing if unreliable | [2, 6] |
| `G1_run5` | team margin change, last 5 game-min | pts | ESPN PBP | team margin change over the last 5 game-minutes (regulation); NaN if the game is younger than 5 min | same | NaN | [-3, 3] |
| `G2_run10` | team margin change, last 10 game-min | pts | ESPN PBP | same over 10 game-minutes | same | NaN | [-4, 4] |
| `G3_max_lead` | largest lead before the trigger (pts) | pts | ESPN PBP | largest margin the team held at any play before t | same | NaN | [5, 10, 15] |
| `G4_drawdown` | lead given back from the peak (pts) | pts | ESPN PBP | G3_max_lead - current margin | same | NaN | [0, 4] |
| `G5_min_margin` |  | pts | ESPN PBP | worst margin before t | same | NaN | - |
| `G6_tov_diff` | opp TOV - team TOV | count | ESPN PBP | opponent TOV - team TOV | same | NaN | [-2, 2] |
| `G7_oreb_diff` |  | count | ESPN PBP | team OREB - opponent OREB | same | NaN | - |
| `G8_fta_diff` |  | count | ESPN PBP | team FTA - opponent FTA | same | NaN | - |
| `G9_ts_diff_shrunk` | shrunk TS% diff (pts of TS%) | TS% pts | ESPN PBP | team TS% - opp TS%, each shrunk toward 57% with 20 TS attempts of prior weight (3/4 3PT != 12/16) | same | NaN | [-3, 3] |
| `G10_poss_n` |  | poss | ESPN PBP | possession count (denominator of every rate) | same | NaN | - |
| `F6_home` | home team | bool | ticker vs ESPN home team | signalled team is home | pregame | - | - |

## Not evaluable (no point-in-time source in this pipeline; reported as such, no proxy used)

- Possession / who has the ball; team fouls, bonus state, player foul trouble; timeouts and intermission timestamps (ESPN plays carry them but the engine does not model them point-in-time).
- Lineups / player availability, rest and schedule context (no pregame feed joined).
- Quote age, spread and book depth at the decision (the replay uses trade prints; the live bot's own book is only in the bot WAL for part of the sample).
- Pregame *closing moneyline probability*: F1 (last Kalshi print before tip) is the pregame close proxy; sportsbook no-vig closes were not joined (de-vig not applied).

## Timestamps

- decision_ts = replay trigger_ts (first taker BUY print >= 80 after a print < 80). Order submission and first fill are later: fill - decision median ~9.6 s, p95 ~226 s, 7 of 103 fills precede the replay trigger (the bot saw the book before the print). Features can therefore differ by seconds from the bot's true decision state.
- ESPN play availability uses a running-max wallclock so no later play is used; ESPN sits seconds behind the arena.
- Pregame lines: ESPN pickcenter, never a live line.