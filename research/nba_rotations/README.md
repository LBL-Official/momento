# NBA rotations + Monte Carlo game simulator

For each NBA game on tonight's slate, the Momento Desk **Rotations** page (`deploy/web/rotations.js`) shows each team's
roster minutes and its usual rotation. During a game it shows who is on court, minutes compared with each
player's usual minutes by this point, foul trouble and rotation alerts. A transparent Monte Carlo simulator (MCS) sits
next to the Kalshi price and the Predictions consensus.

This is research context. It submits nothing, links no order code, and does not touch `momento-nba-001`,
`momento-live` or the bots. Stdlib only, apart from `tools/backtest.py kalshi`, which needs pandas (ROLLER venv).

## Data sources (probed 2026-10-12 from this Mac)

| source | status | used for |
|---|---|---|
| `cdn.nba.com` liveData / staticData | **403** (Akamai "Access Denied"), with or without browser headers | fallback only |
| S3 origin `nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com/NBA/liveData/...` | **works**, no special headers, every game back to at least 2024-25 | scoreboard, boxscore, play-by-play, schedule |
| `stats.nba.com` (gamerotation, boxscoreadvancedv3, commonteamroster, leaguedash*) | **hangs to timeout**, even with the Referer / Origin / x-nba-stats-* header set | not used. A probe runs once a day (>= 4 s between calls, 6 h back-off after a failure); its status shows on the page |
| Kalshi public REST | works | live home YES bid / ask (GET only) |
| Predictions `latest.json` | read | Kalshi at tip, Polymarket, books, model average, DraftKings spread / total |
| `research/nba_news` output | read if present (`~/MomentoArchive/news/data/latest.json`) | outs / questionable |

None of the stats.nba.com endpoints is needed. The play-by-play gives everything they would have given:

- **Stints, which replace gamerotation:** rebuilt from the substitution events. Who starts each period is inferred
  from first appearances. The rebuilt minutes match boxscore minutes to 0.01 min (41 of 41 games checked).
- **Possessions, ratings and pace, which replace boxscoreadvanced and leaguedash:** possessions are
  FGA + 0.44 FTA - OREB + TOV.
- **Rosters, which replace commonteamroster:** each team's latest boxscore lists every rostered player, DNP included.

## Data layer (persistent, queryable)

```
raw/<season>/<gid>_{box,pbp}.json.gz   the liveData responses as fetched (raw-first)
games/<season>/<gid>.json              normalized record (parse.py, schema 2), one per game
nba.sqlite                             games, teams, players, team_game, player_game, lineup_game, ingest_log (db.py)
views/{index,player/<pid>,team/<tri>}.json   what the desk player / team pages read (views.py)
```

- **Stable keys:** NBA gameId, personId and team tricode (the teamId is kept too).
- **Upserts:** `db.upsert_game` replaces a game's rows in one transaction when its record hash changes. A stat
  correction therefore re-ingests cleanly, and an unchanged game is a no-op. `ingest_log` records every write.
- **Counting stats only:** SQLite stores counting stats. Every rate (TS%, eFG%, USG%, AST%, REB%, STL% / BLK%,
  per-36, per-100, ORtg / DRtg, on/off, lineup net) is computed from the summed rows. Because of that, any filter
  gives consistent numbers. The `player_game_adv` SQL view has per-game rates for ad-hoc queries.
- **NULL vs 0:** NULL means not available, and the page shows it as —. That covers a game with no play-by-play
  (no on-court stats) and a box-only line. 0 means an observed zero.
- **Source per row:** `src` is `box` (official boxscore line), `pbp` (counted from the play-by-play) or `box-lite`.
- **Timestamps:** every row carries `fetched_at` / `ingested_at`.
- **Coverage:** `db.coverage()` gives games with pbp / box per season and type, plus first and last date. It is
  shown on the page.
- **Backfill:** `store.backfill` is idempotent and re-ingests any record below the current schema.
- **Incremental:** the daily job stores new finals and rewrites all views. When a game goes final, the live poller
  stores it and rewrites the views of its players and teams.
- **Verified:** `tools/verify_sources.py` compares stored lines with ESPN's boxscores, an independent source. On
  25 random 2025-26 games:
  - 538 player lines × 11 fields.
  - 4 single-stat differences, all in one game (likely a stat correction lagging in one feed).
  - 0 team-points differences.

  Play-by-play counts equal the official boxscore on every stat of the games checked. Rebuilt minutes match to
  0.01 min.

## Desk pages

- **`#/rotations`:** tonight's slate (see below).
- **`#/rotations/player/<personId>`:**
  - Traditional stats as totals / per game / per 36 / per 100 on-court possessions.
  - Advanced: TS%, eFG%, USG%, AST%, OREB%, DREB%, TOV%, STL%, BLK%, 3PAr, FTr.
  - On / off (ORtg, DRtg, net, possessions) and clutch.
  - Recent form (L5 / L10) and the by-season history.
  - Rotation pattern: heat strip, minutes by quarter, stints, first sub-out time, Q3 start rate.
  - Lineups he played in.
  - Game log with a per-game on-court strip.
  - His inputs in tonight's MCS.
- **`#/rotations/team/<TRI>`:**
  - Ratings and pace, four factors, recent form (net by game), by season.
  - The team's tonight MCS inputs (shrunk ratings vs the raw ones above them).
  - Player contributions with on/off and heat.
  - Starting fives, points by quarter, lineups (with a minimum-possessions filter; under 100 possessions shows faint),
    opponents.
- **Filters on both:** season, game type, date range, opponent, home / away, result, and started / bench for a
  player.
- **Links:** every player and team name links to its page. The search box finds any player or team.

## What it computes

- **Per player, over the team games he was on the roster for:**
  - Last season MPG and GP (across all of his teams).
  - Preseason minutes per roster game.
  - L5 / L10 minutes.
  - Start rate, PPG, points per minute.
  - On-off (shrunk).
  - A **heat strip**: the share of games he was on court in each of the 48 regulation minutes.
- **Basis:** the current preseason for a preseason game. The current regular season for a regular-season game, which
  falls back to last season until he has 5 games, blended as n / (n + 5).
- **Expected minutes tonight:** from the basis. Outs are set to 0 and the team is rescaled to 240 minutes, with a cap
  of 42 per player.
- **Per team:**
  - ORtg / DRtg / pace, shrunk toward last season regressed by one third, with K = 1000 possessions.
  - Depth: the number of players expected to play 10+ and 20+ minutes.
- **Live, every 30 s:**
  - The on-court five.
  - Minutes vs usual by now.
  - PF / PTS.
  - Alerts (thresholds in `live.py`): foul trouble, under / over usual minutes, early hook, deep bench on court,
    unused rotation player, out.
  - Minutes and early-hook alerts need a heat strip from at least 3 games. They are muted in garbage time.

## The simulator (`mcs.py`)

Possession-level. The model:

- **Points per possession:** league ppp x ORtg / league x opponent DRtg / league, plus half the home edge each way,
  plus an availability shift (beta x the change in minutes share x player on-off).
- **Possessions:** both teams get the same count, Normal(game pace, pace_sd).
- **Game effect:** a per-team strength effect ~ Normal(0, tau). Live, this is the normal-normal posterior given the
  points scored so far.
- **Possession outcomes:** 0 / 1 / 2 / 3 from a fixed league shape.
- **Mean reversion:** the margin's deviation from its expected path reverts by kappa per possession. Without it,
  independent possessions overstate the spread of margins: SD 17, against about 12-13 observed.
- **Overtime:** 5-minute periods until the game is not tied.
- **Players:** minutes come from the heat strip for the minutes left, with lognormal noise and a blowout cut for
  starters. Points are the team's simulated points shared by minutes x points per minute.

Outputs: win probability, margin and total quantiles and histogram, P(cover) / P(over) at the book line, and player
minutes / points quantiles.

## Validation

`tools/backtest.py` runs walk-forward on the 2025-26 regular season. Each date only sees earlier games, with 2024-25
as the prior. Availability comes from the boxscore INACTIVE list, which is known before tip.

- **Fit on games before 2026-01-01:**
  - The home edge and beta, by log loss with the normal approximation.
  - pace_sd from possession residuals.
  - tau from the total-residual SD, then kappa from the margin-residual SD (a simulator grid).
- **Holdout from 2026-01-01:** the full MCS, compared against:
  - The Kalshi home YES mid at the last 1-minute candle before tip (local warehouse candles).
  - The ESPN pickcenter / core-odds book line: DraftKings in the newer games, ESPN BET in the older ones.
  - The Kalshi mid at the wall-clock end of Q1, Q2 and Q3.

Results go to `~/MomentoArchive/rotations/data/backtest/summary.json`. They also go to `calibration.json`, which the
live simulator loads; the page shows its headline. Until that file exists the page says **UNCALIBRATED**.

## Run

```bash
cd research/nba_rotations
python3 -m nba_rotations.run daily              # schedule, finished games, stats.nba.com probe, pregame MCS -> latest.json
python3 -m nba_rotations.run live --once        # one live poll
python3 -m nba_rotations.run replay 0012600044  # a finished game through the live pipeline (verification)
python3 -m nba_rotations.run backfill 2024-25 --box-only
tools/install_launchd.sh                        # com.momento.rotations.live (every 30 s, active only around games) + .daily
ROLLER/.venv/bin/python tools/backtest.py closes|kalshi|features|run
```

Data lives in `$NBA_ROTATIONS_DATA`, default `~/MomentoArchive/rotations/data`: `games/<season>/<gid>.json`,
`raw/`, `schedule.json`, `live/<date>/<gid>.jsonl` (one line per poll), `replay/`, `backtest/`, `calibration.json`,
`latest.json`.

Tests: `ROLLER/.venv/bin/python -m pytest research/nba_rotations/tests`.
