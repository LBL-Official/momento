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

## Phase II: the mathematical engine

Observed statistics stay observed. Everything estimated is a fitted, versioned model with a chronological holdout:

- **Defensive personnel** (`models/defense.py`): per-defender and per-team PREVENT (attempt share allowed) and LOWER
  (accuracy allowed) indices by zone, turnover pressure, foul generation, defensive rebounding; shrunk, with sd.
  Training rows use expanding-window values so no game sees its own outcomes.
- **Usage** (`models/usage.py`): conditional logit over the offensive five with teammate-composition, defensive-personnel,
  game-state and role-interaction features; per-player intercepts with sd; cross-season prior at a validated strength.
- **Shot selection** (`models/selection.py`): Dirichlet-shrunk player zone shares + context slopes; within-zone distance quantiles.
- **Shot make** (`models/make.py`): league surface (distance / angle / zone / mechanics) + player ability offsets (empirical
  Bayes, Beta posterior) + context (defence, lineup, fatigue, state); difficulty index; decomposition of FG% into selection /
  ability / context / residual; credible and predictive intervals.
- **Possession outcomes** (`models/possession.py`): P(FGA / FT trip / turnover), OREB continuation, duration quantiles,
  empirical points per terminal outcome → **xPPP** for any state (`service.infer_state`).
- **Serve levels**: for each model the level that validated best out of sample (context / player-only / league) is what the
  app serves and reports; a richer model is never shown as better when it isn't.
- **Dependency intelligence** (`models/dependency.py`): scenario deltas with epistemic intervals and observed support,
  within-player correlations, distance → accuracy curve.
- **Machine interface** (`models/machine.py`): `POST /api/machine/v1/infer` — typed, versioned, cached conditional
  distributions for the external possession-level simulator. STRYKE does not run the simulation.
- **Validation** (`models/calibration.py`, `models/validation.py`): log loss / Brier vs baselines, unseen-lineup subset,
  80% predictive-interval coverage, and a pregame acceptance test on real games using only pre-tip information.

Audit and gap analysis: `docs/STATISTICAL_AUDIT.md`. Results: `docs/ENGINEERING_REPORT.md`.

## Autonomous learning (Phase II.b)

`stryke/learning/`: immutable versioned bundles + champion registry (`registry.py`), the 12-step lifecycle
supervisor with a daily window and persisted state (`supervisor.py`), hyperparameter search with chronological
validation (`optimize.py`), drift detection (`drift.py`), unsupervised archetypes (`unsupervised.py`), rotation
learning (joint starting-five probability, minutes reconciled to 240, substitution stats, postgame evaluation;
`rotation.py`), and the acceptance-report generator (`report.py`). Learning, validation and deployment are three
separate steps: a challenger is promoted only when a forward (never-trained-on) test shows it is not worse than the
champion with a game-clustered bootstrap, and calibration is within bounds. Machine pins a `bundle_id` per run
(`/api/machine/v1/bundles`). Page: **Learning** in the navigation. Methodology: Settings → Statistical Methodology →
Autonomous learning.

## Historical archive and point-in-time replay (Phase II.c)

- **Sources**: NBA liveData mirror for 2019-20 → current (play-in, playoffs and the 2020 bubble included); ESPN site API for
  2015-16 → 2018-19, normalized to the same event schema (`sources/espn.py`); per-season coverage, source and
  timestamp quality under History → Data Coverage (`/api/historical/coverage`). Resumable ingestion with checkpoints
  (`ingest/historical.py`).
- **Point-in-time rules** (`metrics/pit.py`): `completed_game` (last event wallclock before the cutoff), `strict` (finalization wallclock + 30 min), 
  `reconstructed_intragame` (event wallclock + 45 s), `retrospective` (diagnostic). No mode is certified zero-leakage:
  historical feeds carry event wallclocks, not publication logs, and every answer says so.
- **Cutoff-eligible bundles**: `Scope(as_of=T)` fits are keyed by cutoff; the Machine interface rejects any bundle
  trained past the cutoff (409) and otherwise resolves the newest eligible one (`service.eligible_bundle`).
- **Replay** (`historical/replay.py`): state at any elapsed second of a stored game (score, clock, fives, fouls, bonus,
  stats so far) with inference at that state; **walk-forward** (`historical/walkforward.py`) and **backtests**
  (`historical/backtest.py`) persist audited predictions; **leakage tests** in `tests/test_leakage.py`.
- **UI**: History → Historical Replay / Data Coverage / Model Comparison / Backtesting; every statistical page accepts
  `as_of` + `mode` (toolbar "set point-in-time cutoff").
- **Report**: `docs/HISTORICAL_REPORT.md` (regenerate with `backend/.venv/bin/python -m stryke.historical.report`).

## Advanced statistical intelligence (feature engine)

- **Player → Advanced Stats**: nine research tabs (overview, usage lab, shot lab, efficiency lab, lineup & teammates,
  temporal & stints, distributions & archetypes, research & diagnostics, data provenance) over 24 registered feature
  families plus multiscale decayed rates, change-point detection and interaction discovery. Filters (opponent, home/away,
  period, margin, origin, teammate on/off, stint age, last-n) drive backend recomputation; a point-in-time cutoff
  restricts every feature and model to information before it.
- **Package**: `backend/stryke/features/` (registry, frames, stats, usage, shots, possession, lineups, temporal,
  discovery, validation, store, service, contract); API `/api/features/*`; MACHINE contract `/api/machine/v2/*`.
- **Docs**: `docs/intelligence/` (16 chapters + implementation report); the feature dictionary is generated from the
  registry so code, UI tooltips and docs share one definition.

## Availability, injury & predictive rotation intelligence (Phase IV)

- **Sources (NBA-native only)**: official NBA injury-report PDFs (archived from 2019-11 with publication slot times),
  the liveData play-by-play / box-score archive with receipt times (live games), STRYKE's reconstructed store and prior
  completed games. No paid aggregators; stats.nba.com is unreachable from this machine.
- **KnowledgeSnapshot** (`backend/stryke/availability/`): at a pregame or Q2 12:00 cutoff, players are grouped into
  confirmed Q1 participants / confirmed eligible / plausible unconfirmed (with a prior) / confirmed unavailable /
  unknown, with replay tier A (recorded receipt), B (verified publication), C (reconstructed) or oracle (diagnostic).
- **Rotation engine** (`backend/stryke/rotation/`): P(enter Q2), joint Q2-opening fives, minutes reconciled to 60,
  substitution hazards and Monte-Carlo trajectories, Last10 and Q1-rule baselines, walk-forward backtest per tier,
  live/replay parity harness, `Q2PredictionContext` for MACHINE (`/api/machine/v2/q2context/{gid}`).
- **UI**: Player → Availability & Rotation; game `#/q2/<gid>` readiness view (known at cutoff · predicted · actual
  revealed only on request). Docs: `docs/availability/`. Tests: `tests/test_rotation_leakage.py` (A–K).

## STRYKE → MACHINE readiness (Q2 12:00 boundary)

- **Readiness** page in the navigation (`#/readiness`): evidence-computed READY / READY WITH DOCUMENTED LIMITATIONS / NOT
  READY / BLOCKED per subsystem and gate, data / model / live diagnostics, historical testing (pick a season and game,
  inspect the Q2PredictionContext, reveal the realised Q2 only in evaluation mode), and the docs.
- **Packages**: `backend/stryke/q2/` (trajectory dataset + section-11 labels behind an `EvaluationAccess` token, cutoff-eligible
  Q2 feature frame, Q1→Q2 assimilation, typed event-transition set, seven joint-Gaussian benchmark models with
  walk-forward scoring, `Q2PredictionContext` q2-context/1.1.0) and `backend/stryke/readiness/` (coverage, reconstruction
  invariants + quarantine, 24-feature audit, baselines A–E, rotation evaluation, dependence checks, live audit, parity
  attacks, acceptance experiment, entry criteria, status, manifest, report). API `/api/readiness/*`, `/api/q2/*`.
- **Player → Q2 12:00** tab: pregame expected usage, Q1 observed, surprise, posterior Q2 share, rotation / lineup context,
  conditional shooter probability and shot selection, versions; actual Q2 only in evaluation mode.
- **Docs**: `docs/machine_readiness/` (20 pages, also rendered in the app) and `docs/MACHINE_READINESS_REPORT.md`;
  machine-readable manifest `GET /api/readiness/manifest`. MACHINE itself (path simulation, first-passage, orders) is not
  implemented here.

## Season / competition logic

The default competition comes from the official NBA schedule file: 2026-27 preseason until the first
regular-season date (2026-10-20), regular season from then on. Season, competition, analysed game and analysis
cutoff (`as_of`) are separate query parameters everywhere; pregame views use `as_of = scheduled tip`. Preseason,
regular season and prior seasons are never pooled; when a prior is used (early-season lineup projection, zone
shrinkage) the prior, its weight and the posterior are returned.
