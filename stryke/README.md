# STRYKE — local NBA player intelligence terminal

STRYKE turns NBA play-by-play into reconstructed possessions, lineup stints, shot taxonomies and advanced player
statistics, shown as a team roster board (five starters, bench in rotation order), a deep player view with an
NBA 2K-style hot-zone court, pregame and live-game modes, and documented conditional models (usage, shot
selection, shot make) that feed a possession-level simulation service.

Everything runs on this Mac, bound to loopback. Nothing is submitted anywhere. It is independent of the trading
bots: it only *reads* the raw liveData archive that `research/nba_rotations` already collects.

## Run

```bash
stryke/bin/stryke            # starts API (:3001) + web (:3000), opens http://strike.localhost:3000
stryke/bin/stryke stop       # stops both
stryke/bin/stryke status     # ports, coverage, sources
stryke/bin/stryke test       # backend tests (temp store; never touches the real one)
stryke/bin/stryke sync       # fetch + reconstruct new final games
stryke/bin/stryke build      # production bundle, served by the API at http://127.0.0.1:3001
```

Fallback URL: `http://localhost:3000`. First run creates `backend/.venv` and installs frontend dependencies.
Data lives in `~/MomentoArchive/stryke/` (DuckDB store, raw feed copies, image cache, model artifacts).

## Data sources (probed from this Mac, shown live under Settings → Data sources)

| source | status | used for |
|---|---|---|
| NBA liveData, S3 origin mirror | works | schedule, scoreboard, boxscores, play-by-play (shot x/y, shot type, descriptor, qualifiers, substitutions, team in possession) |
| cdn.nba.com liveData | 403 | fallback only |
| stats.nba.com (`nba_api` stats endpoints: PlayByPlayV3, GameRotation, BoxScore*V3, ShotChartDetail, LeagueDash*, CommonTeamRoster) | hangs to timeout | **not used** — every product is reconstructed from liveData |
| cdn.nba.com headshots / logos | works | player imagery (official transparent PNG headshots), team SVG logos, cached locally |
| `research/nba_news` feed (local file) | works | confirmed / expected starters (NBA.com lineups, RotoWire) and injury status, attributed |

Not in public play-by-play and therefore **never shown as observed**: defender matchups, shot clock at release,
defender distance / contestedness, catch-and-shoot vs off-the-dribble (assisted makes are a labelled proxy only).

## Layout

```
stryke/
  bin/stryke                     one-command launcher
  backend/stryke/
    sources/      liveData adapter, HTTP, image cache, integration status
    ingest/       raw-first store + backfill with persisted progress
    reconstruct/  actions -> events, segments (5v5 stints), possessions, shots (zone + mechanics), FT trips, checks
    store/        DuckDB schema; idempotent per-game upsert
    metrics/      formulas, empirical-Bayes shrinkage, scope (season/competition/cutoff), player / shot / lineup metrics,
                  registry.py = methodology single source of truth
    lineup/       starting-five verification / projection + bench order; news feed adapter
    models/       conditional usage, selection, make; hot-zone rating; chronological calibration; simulation service
    live/         scoreboard + partial-game reconstruction, SSE
    api/          FastAPI (loopback)
  backend/tests/  formulas, shrinkage, reconstruction fixtures (and-one, technical FT, OREB, same-clock subs, OT,
                  missing subs, corrected events), store/scope/cutoff, lineup, API, models
  frontend/       Vite + React + TypeScript, hand-written CSS (Inter, tabular numerals)
  docs/           ARCHITECTURE.md, ENGINEERING_REPORT.md, screenshots/
```

## Season / competition logic

The default competition comes from the official NBA schedule file: 2026-27 preseason until the first
regular-season date (2026-10-20), regular season from then on. Season, competition, analysed game and analysis
cutoff (`as_of`) are separate query parameters everywhere; pregame views use `as_of = scheduled tip`. Preseason,
regular season and prior seasons are never pooled; when a prior is used (early-season lineup projection, zone
shrinkage) the prior, its weight and the posterior are returned.
