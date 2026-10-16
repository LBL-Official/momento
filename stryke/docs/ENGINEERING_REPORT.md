# STRYKE — engineering report (2026-10-15)

## Implemented

- One-command launch (`stryke/bin/stryke`), API on 127.0.0.1:3001, web on http://strike.localhost:3000 (Vite dev
  with HMR; `stryke build` produces a bundle the API serves itself).
- 30-team navigation by conference and division with official logos; team roster board with five large starter
  cards (PG/SG/SF/PF/C), bench cards in rotation order, team-tinted official headshots, PTS/MIN (or per 75 / 100
  possessions), USG%, TS%, TOV%, on-court ORtg and a shot-mix bar on every starter card; xMIN on bench cards.
- Lineup Intelligence Engine: OFFICIAL (stored games), CONFIRMED (NBA.com lineups via the local news feed,
  attributed), EXPECTED (RotoWire, attributed), PROJECTED (explicit-weight model with evidence, prior blend and
  confidence), SEASON (most starts) — never labelling a projection as confirmed; constrained slot assignment from
  NBA-listed positions, non-traditional lineups flagged.
- Reconstruction engine: events, 5v5 segments, possessions (feed possession team), shot taxonomy (6 primary zones
  + 11 display regions + feed-labelled mechanics), free-throw trips (shooting / and-one / technical / flagrant /
  clear path / one-shot), reconciliation checks against the boxscore.
- Metrics engine with the documented formulas: per-minute / per-75 / per-100 rates, USG% (event estimate) and
  possession-ending usage (attribution), AST%, TOV%, AST/TOV, FGA share, TS%, eFG%, PTS/FGA, PTS/TSA, FTr, 3PAr, 2P% /
  3P% / FT%, OREB% / DREB%, on-court ORtg / DRtg / net / pace, off-court and on/off, five-man lineup splits, usage
  with / without each teammate, zone shares and points shares (free throws as their own component), per-zone
  observed vs empirical-Bayes adjusted FG% with 90% credible intervals and data weight, consistency (SD, MAD, CV,
  P10/P90, SE, rolling 3/5/10, threshold rates), game log with possession / shot / event drill-down, two-player
  comparison.
- Player view: Overview, Shot Profile (interactive hot-zone court with COLD / NEUTRAL / HOT / LETHAL / insufficient,
  seven display modes, shot overlay with per-shot inspection, zone detail with volume / accuracy / scoring /
  conditional usage / consistency, context filters: period, score, clock, home/away, mechanics, distance, teammates
  on/off), Usage & Creation (two usage estimates, conditional usage model scenarios, with/without teammates),
  Lineups & Matchups, Consistency & Trends, Game Log.
- Conditional models (section 19): usage conditional logit, shot-selection multinomial with shrinkage, make-probability
  surface + player offsets + context; hot-zone rating from adjusted PPA vs league with posterior sd; chronological
  holdout calibration with baselines; simulation feature service with batch endpoint; versioned JSON artifacts.
- Pregame mode (both teams, `as_of = tip`), live mode (scoreboard, on-court fives, current-game USG% / TS% / PTS/MIN /
  zones / fouls, current stint, event timeline, SSE with staleness display), Games slate with live scores.
- Settings (season / competition with calendar default, preferred team, normalization, live interval, tooltips),
  data-source probes, store coverage and sync with progress, model fitting with calibration table; searchable
  Statistical Methodology page (68 entries) linked from every abbreviation tooltip.

## Data sources and endpoints actually used

- `https://nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com/NBA/liveData/{scoreboard,boxscore,playbyplay}/…` and
  `staticData/scheduleLeagueV2.json`. These are the origin files behind cdn.nba.com liveData.
- `https://cdn.nba.com/headshots/nba/latest/1040x760/{personId}.png`, `https://cdn.nba.com/logos/nba/{teamId}/global/L/logo.svg`.
- `~/MomentoArchive/news/data/latest.json` (research/nba_news) for reported lineups / availability.
- **stats.nba.com is unreachable from this machine** (hangs to timeout with the nba.com headers), so none of the
  `nba_api` stats endpoints named in the brief are used. The products they would have provided are reconstructed:
  GameRotation → stints from substitutions (minutes match the box to 0.01–0.04 min); BoxScoreAdvancedV3 /
  LeagueDash* → counts summed from the play-by-play; ShotChartDetail → the feed's own shot coordinates and labels;
  CommonTeamRoster → boxscore rosters. The Settings page reports this status live; nothing is substituted with
  fictional data.

## Coverage and validation

| season / competition | games | notes |
|---|---|---|
| 2024-25 regular | 1,230 | prior season |
| 2025-26 preseason / regular / playoffs | 43 / 1,229 / 80 | full |
| 2026-27 preseason | 54 | through 2026-10-15, auto-stored when games go final |

Store: 1.5M events, 469k shots, 531k possessions, 83k lineup segments; full reconstruction of 2,635 games takes
≈62 s (≈42 games/s); DuckDB file ≈390 MB.

Reconciliation across all games: player minutes vs boxscore max 0.04 min except 4 games flagged by the feed
itself (shown per game); player points and FGA vs boxscore: 0 differences; team points pbp vs box: 1 preseason
game differs (flagged); shots == FGA and shot points == FG points in every game; 4 games with a non-5v5 segment
(feed gaps, flagged); 15 inferred period-opening fills in 2,635 games. Feed possessions vs
FGA + 0.44 FTA − OREB + TOV agree within ≈2 possessions per team-game.

Lineup projection back-test (2025-26 regular season, `as_of = tip`, inactive list known, 200 team-games per
window): starters matched 90.8% / 86.7% / 87.0%, all five 58.5% / 50.5% / 49.5% (Nov–Dec / Jan–Feb / Mar–Apr).
Confidence output is calibrated against these numbers and reported on the board.

Conditional models, chronological holdout (train ≤ 2026-03-09, score 2026-03-10 onward; 47,508 shots / 52,634
possessions), log loss lower is better:

| model | full | player-only | league / uniform |
|---|---|---|---|
| make probability (Brier 0.2244) | 0.6382 | 0.6384 | 0.6402 |
| zone selection (6 classes) | 1.467 | 1.469 | 1.587 |
| usage (which of the five ends it) | 1.571 | 1.575 | 1.609 |

Reliability of the make model is tight across bins (e.g. predicted 0.36 → observed 0.36 on 21k shots; 0.86 →
0.87). Honest reading: player identity carries most of the signal; lineup / game-state context adds a small but
consistent improvement on the full season and nothing measurable on a 54-game preseason (reported as such).

Tests: 31 backend tests (formulas, shrinkage, fixture cases, real-game reconciliation, idempotent upsert, season
switch changes every query, pregame cutoff, on-court usage denominator, official bench order, registry ↔ code,
API smoke incl. "no models fitted → 404 not fabrication", model mechanics on synthetic data) — all passing.

## Performance (MacBook Air M4)

Board 0.05–0.13 s, player overview 0.03 s, shot profile 0.04 s, lineups/on-off 0.02–0.05 s, consistency 0.05 s,
full re-reconstruction 62 s, model fit 24 s for a full season (1.4 s preseason). Images cached on first use and
pre-warmed for players seen in the last 45 days. Cached statistics browse offline; source probes show what is
unreachable.

## Remaining limitations

- Public play-by-play has no shot clock, defender distance, contestedness or matchup assignments; STRYKE marks
  these unavailable rather than inferring them.
- stats.nba.com products (tracking, matchups, official rotations) are not reachable here.
- The conditional models use two defensive-lineup indices (rim / three suppression) rather than defender identities;
  exact 5v5 lineup interactions are learned only through teammate-usage features.
- Confirmed / expected lineups depend on the local news feed being up (it was during this build); otherwise the
  board falls back to PROJECTED and says so.
- Headshots are official head-and-shoulder PNGs, not full-body cutouts (no permissible source offers those).
- Screenshots in `docs/screenshots/` were captured from the in-app browser at 1440×900 (scaled).

## Commands

```bash
stryke/bin/stryke          # start + open
stryke/bin/stryke stop
stryke/bin/stryke test
stryke/bin/stryke sync
```
