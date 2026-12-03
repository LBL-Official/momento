# MACHINE-NCAAB V1 runtime (supervisor, shadow collector, market evaluation)

Status 2026-12-02: built and tested locally; **nothing installed, nothing enabled**. Research only, submits nothing, never touches
`machine/` / `stryke/` (NBA), `momento-nba-001`, `momento-live`. Recorded transposition of the NBA V1 runtime (supervisor
`machine/backend/machine/supervisor.py`, shadow idea `com.momento.machine.shadow`, `machine/docs/MACHINE_MARKET_EVALUATION.md`,
read on branch `machine-stryke-v1-impl`). The model (`estimation.py`, `pace.py`, `releases/`) and the public publisher are other sessions' files.

## Components (`backend/ncaab_machine/`)
| file | role |
|---|---|
| `supervisor.py` | `Supervisor` (sqlite `<data>/supervisor.sqlite`: triggers, runs, cycles), `StrykeDbProvider` (read-only DuckDB on STRYKE-NCAAB), `load_model`, CLI `python -m ncaab_machine.supervisor once\|run\|status` |
| `shadow.py` | `ShadowCollector`: market log, immutable per-game forecast freeze after tip, outcomes; `FileLinesSource` |
| `evaluation.py` | contract `ncaab-market-eval/1.0` (pure statistics + `evaluate(shadow)`) |
| `api.py` (additive) | `/api/supervisor/{status,triggers,cycle}`, `/api/forecast/{gid}`, `/api/evaluation/market`, `/api/games`, `/api/runs/{id}`; **`/api/runs` now returns run rows** (was file names) because the public publisher's contract needs them |
| `deploy/` | launchd plist + hz-1 systemd unit (files only) |

## Supervisor rules (NBA V1 semantics)
1. **discover**: games of the next `horizon_days` (default 1, + 6 h) from STRYKE-NCAAB `games` (not completed). One `initial` trigger per game due `tip − 720 min` (`pregame_offsets_min`).
2. **catch-up**: a trigger that came due while the Mac slept runs at the next cycle with `cutoff = min(now, tip)`. After tip it is `skipped`; a run that *finishes* after tip is discarded and never published.
3. **lineup watch**: every `lineup_poll_min` (5) until `lineup_freeze_min` (5) before tip, the availability fingerprint is recomputed; a change creates a `lineup_change` trigger due now. Fingerprint = hash of the latest status per player from `availability_signals` with **`receive_ts_ns <= cutoff`** (receipt time, never publish time), games' two teams only.
4. **publish**: the newest pre-tip run replaces older ones (`runs.superseded_by`); older runs stay readable; the first run is kept as `first_forecast`.
5. **dispatch**: sequential, at most `max_per_cycle` (2) runs per cycle (RAM rule, one heavy job at a time); failures retry with backoff 5/15/45 min up to 3, never after tip.
6. **classification**: `runner.classify` — live-time runs are `experimental` (no NCAAB live readiness). Never `original_forecast`.
7. Each run row stores `received_at` (receipt-time stamp), `cutoff`, availability fp, release id, coefficient fingerprint + `train_through`; the stored document has a `supervisor` block (trigger, market line known at cutoff, `availability_modelled: false`).
8. Settings: `<data>/supervisor_config.json` overrides `DEFAULT` (n_sims 10 000, epistemic sampling on).

### Model loading
`load_model()` tries `ncaab_machine.releases.load_active()` (hook for the release sibling: object with `.coefficients` (`EST.CoefficientSet`), `.release_id`, optional `.n_sims`), else the newest `<data>/coefficients/*.json` (what `api.load_coefficients` reads). **No fitted set → triggers wait as `blocked_model`; the supervisor never simulates PROVISIONAL placeholders.** A set that fails `check_eligible` (train_through must precede both the game's and the cutoff's ET date) is refused and the trigger stays `blocked_model` (attempts not consumed).

### Honest limits
- The v0 model is team-level and does **not read availability** (`not_modelled`); a `lineup_change` rerun is recorded and published but only differs from the previous run once a rotation-aware model exists. The fingerprint is stored so that effect can be measured later.
- Team keys: the supervisor passes STRYKE-NCAAB ESPN `team_id` strings to the coefficient set. The fitted set must be keyed identically (estimation input rows `team`/`opp` = ESPN team ids).
- `stype` (regular vs postseason) is not in STRYKE-NCAAB's `games` table; the publisher treats missing `stype` as regular.

## Shadow collector
Append-only JSONL under `<data>/shadow/`: `market.jsonl`, `forecasts.jsonl` (one frozen record per game after tip), `outcomes.jsonl`. Frozen record = published pre-tip forecast, first pre-tip forecast, run count, market snapshots per source (`sportsbook`, `kalshi`): **opening**, **at_forecast** (known at the cutoff), **closing** (last capture ≤ 30 min before tip, else `close_unavailable` + reason). A later recomputation that differs counts in `integrity.freeze_mismatch`; the record is never replaced. Market rows from the future (> now + 5 s), malformed, or from unknown sources are rejected and counted. A market row is *known* at `max(captured, ingested)` (a late ingest cannot masquerade as pre-cutoff information).

**Market inputs are pluggable.** Shipped: `FileLinesSource` reads JSONL from `NCAAB_MARKET_LINES` (default `<data>/market_in`):
`{"captured_at_ns", "gid" (ESPN game id), "source": "sportsbook"|"kalshi", "p_home" (no-vig), "spread_home", "total", "n_books"}`.
**No NCAAB sportsbook poller exists** (`research/nba_predictions` is NBA-only) **and the Kalshi ticker → ESPN game id mapping is still an open gap**, so today the market log is empty: evaluation shows the model's own scores and `markets_note: no market snapshot…`, never imputed values. Kalshi rows are tagged `private` and omitted from the evaluation unless `?include_private=true`.

## Evaluation `ncaab-market-eval/1.0` (`GET /api/evaluation/market`)
Population = frozen pre-tip forecasts with a final score (every forecast produced before tip by the deployed model of that day; no replay). Per benchmark (opening / at_forecast / closing, kept separate):
- win probability: Brier, log loss, accuracy with Wilson 95%, Brier skill vs 50%, 10 % calibration bins with `n` and `low_sample` (n<10), ECE/MCE, logistic slope/intercept (only n ≥ 30), paired MACHINE-vs-market difference with a **day-clustered bootstrap** CI (1000 resamples, fixed seed);
- margin and total: bias / MAE / RMSE vs actual and paired absolute-error difference vs the spread-implied margin / market total;
- cover: P(home covers) at the sportsbook line known at the run's cutoff vs the ATS result (pushes excluded).
Sample sizes are in every block. A verdict needs **≥ 30 paired games**, otherwise `insufficient_sample`; top-level `status` = `no_data` / `exploratory` (< 30 scored) / `evaluable`. `population.classification` and `release` count what was scored. Definitions otherwise follow `machine/docs/MACHINE_MARKET_EVALUATION.md` §3–4.

## Tests (`backend/tests/test_runtime.py`, 14 tests; full suite 35 pass)
T-12 h trigger waits then runs and is idempotent · sleep catch-up cutoff = min(now, tip) and skip after tip · lineup change → rerun, supersede, frozen in the last 5 min · **PIT**: availability asked only as of the cutoff, a signal received after the cutoff is invisible, a coefficient set with `train_through` on the game date is refused and the trigger blocked · no model → waits, never synthetic · run finishing after tip discarded · shadow freeze (opening / at_forecast / closing / outcome, frozen once, Kalshi private) · malformed/future market rows rejected · evaluation statistics against hand values, verdict needs sample and detects a real difference, honest empty states · API run index matches the publisher's field contract · `StrykeDbProvider` against a DuckDB with the real STRYKE-NCAAB columns (receipt-time filter, slate, games, finals).
Run: `cd ncaab/machine/backend && python -m pytest tests -q` (needs numpy, pytest, fastapi, httpx, duckdb, pyyaml).

## Run / install (nothing below has been done)
- Once, manually: `NCAAB_STRYKE_DATA=… python -m ncaab_machine.supervisor once --data /tmp/x` (errors cleanly when the STRYKE store is absent).
- Mac: `deploy/com.momento.ncaab.machine.runtime.plist` (code must be copied to `~/MomentoArchive/apps/ncaab-machine/current`; launchd cannot read `~/Desktop`). 
- hz-1: `deploy/momento-ncaab-machine-runtime.service` (`momento-apps.slice`, Nice 19, MemoryMax 1280M; code under `/opt/momento/ncaab-src`; venv needs `duckdb`, `numpy`). Unit measured budget: 10k-sim pregame 1.24 s, 60-game slate 22 s (`MACHINE_TRANSFER_MATRIX.md` §4).
- Both read STRYKE-NCAAB read-only, so exactly one runtime may exist per data dir (sqlite WAL is not set; do not run Mac and hz-1 instances on shared data).

## Needs owner approval before it does anything
1. Installing/loading the launchd agent or enabling the hz-1 unit (and which host is authoritative; the standing "one writer" rule applies to the sqlite/JSONL state).
2. A fitted 2026-27 coefficient set / active release (model sibling) — until then every trigger waits `blocked_model`.
3. A market source: an NCAAB sportsbook line poller and the Kalshi→ESPN mapping (both outside this task); whether any NCAAB market comparison may be public (AGENTS.md: nothing Kalshi-derived is public).

---
## Addendum 2026-12-03: multi-model registry, per-pairing storage, live, Kalshi evaluation
Owner direction: public launch strykemachine.com/ncaab on Dec 15 with M1–M8 and L1–L8; Kalshi-derived data is no longer private; data from Hetzner (not AWS/S3); every deploy step needs owner approval one at a time.

- **Interface**: `backend/ncaab_machine/registry.py` (v1.0; read its docstring). Plug-ins live in `ncaab/machine/{m1..m8,l1..l8}/register.py` with `register(reg)`; `registry.get().discover()` loads them by path (failures in `load_errors`). `PregameModel.predict(GameInputs) -> Forecast`; `LiveAdapter.start/update` with `Observation`/`LiveForecast`. Pairings are active only when the adapter declares `pairs_with` AND the pair is in the pairing table (defaults M1xL1..M4xL4; `allow_pairing`). M1 is built in (`m1_adapter.py`).
- **multi.py**: every pregame forecast stored per (gid, model) with cutoff + receipt time (`forecasts` table + gzip Forecast); newest pre-tip supersedes. `initial` triggers run all models; an availability change reruns only models with `reads_availability=True` (others recorded `skipped`). `NotEligible` → `blocked` and retried every cycle until tip; `Unavailable` → recorded, never imputed; errors isolated per model; sequential (RAM). `LiveRunner`: after tip, per active pairing, replays receipt-ordered observations (state rebuilt deterministically), appends `live/<gid>.<M>x<L>.jsonl`; an adapter cannot restamp a forecast or look ahead.
- **Shadow**: `model_forecasts.jsonl` = one frozen record per (game, model) with opening / at-forecast / closing snapshots for sportsbook AND Kalshi. `market_at()` supplies market only to models declaring `uses_market`.
- **Evaluation** (`GET /api/evaluation/market`): top level = M1 (unchanged); `models.<Mi>` = full report per model incl. Kalshi benchmarks; `model_vs_model` (paired Brier, clustered CI, not an independence test); `live.<MxL>.checkpoints` (25/50/75/90 % of regulation) with Brier and paired comparison vs the Kalshi snapshot captured ≤120 s before each forecast. Same ≥30-game rule for verdicts.
- **Routes**: `/api/registry`, `/api/forecasts/{gid}` (all models + live).
- **Tests**: `tests/test_multi.py` (registry validation, discover, multi-model/lineup/blocked retry, junk forecast rejected, live replay/idempotence/no-restamp, freeze + Kalshi eval, live report). Suite: 59 pass (ignoring the availability sibling's `test_availability.py`, which cannot import `availability`).

### Blockers
1. No team-game row builder (poss, ft_trips, oreb_cont) from STRYKE-NCAAB `team_game` → no fitted set → M1 waits (`AWAITING_DATA`). `releases` has no `load_active()`; supervisor falls back to `<data>/coefficients/*.json` until the model session provides one or says which hook to use.
2. Live: STRYKE-NCAAB polls ESPN once a day. `StrykeDbProvider.observations` reconstructs from stored plays (coarse wallclock, flagged `stryke_plays_reconstructed`); a real 1–3 s live poller (own receipt times) is required before live forecasts mean anything, and needs a unit on hz-1 (owner approval).
3. Kalshi NCAAB data: no path/format from Hetzner / Storage Box has been given; `FileLinesSource` expects `{captured_at_ns, gid(ESPN), source:"kalshi", p_home, ...}` JSONL, and the Kalshi ticker→ESPN gid mapping is unresolved.
4. M2–M8 / L1–L8 implementations belong to other sessions; none registered yet.
5. Deploy files must also ship `ncaab/machine/m*/ l*/` to `/opt/momento/ncaab-src`; nothing is installed.

---
## Addendum 2 (2026-12-03): release path, Kalshi archive reader, routes, real-slate run
- **M1 via release** (`supervisor.simulate_m1`): `cfg["release"]` (default `ncaab-machine-mcs1/1.1.0`) + a STRYKE-NCAAB store → `releases.fit_from_store(spec, db, min(game ET date, cutoff ET date))`, `context.game_context` for the real venue, `releases.run_game(..., neutral=<real>, context=ctx)`. Store layout `<NCAAB_STRYKE_DATA>/db/ncaab_stryke.duckdb`. Local copy: `NCAAB_STRYKE_DATA=~/MomentoArchive/ncaab/machine/v1`.
- **Real slate run (local, 2026-12-01, first 12 games, 1 000 sims, `tools/e2e_slate.py`)**: 12/12 triggers done, 12 runs, release 1.1.0 train_through 2026-11-30, all `experimental`. Full 66-game date not run (sims kept small). The store copy is stale: its 2026-12-01 games are still `completed=false`, so they serve as the slate.
- **Kalshi NCAAB data (verified read-only on hz-1)**: `/var/lib/momento/archive-scratch/2026-27` (scratch cutover run: `momento-tape-scratch`, `momento-archive-agent-scratch`, `momento-ingest-normalizer-scratch`; 4 781 markets subscribed, NCAAB included). `registry/games/<date>.json` carries `kalshi_event`, `tickers`, `home_code/away_code`, **`espn_game_id`**, `mapping_authority/confidence` — so the Kalshi → ESPN mapping exists (113 NCAAB games listed for 2026-12-05); `normalized/topbook/date=D/hour=H/*.parquet` has top of book per change for those tickers (`trust` values are `TRUSTED` / `UNCERTAIN`; e4 prices). Hourly files appear after the hour closes (≈1 h lag) and are ~60 MB for all markets. Winner markets only (no NCAAB spread/total in the universe yet).
- **Reader**: `kalshi_archive.py` (`load_mapping`, `ArchiveQuoteSource`, a `shadow.MarketSource`: ≤1 sample/min/game, TRUSTED rows only, p_home = home mid normalised with the away mid when both quoted, never from the future, idempotent state file). `NCAAB_ARCHIVE_ROOT` (auto-detects `/var/lib/momento/archive-scratch/2026-27`); with a root present, `ShadowCollector` adds it by default. Intended to run ON hz-1.
- **Routes**: `/api/games` (+`neutral`, + published forecast block, + models list), `/api/kalshi/{gid}` (mapping, opening/at-forecast/closing vs the published forecast, downsampled series), `/api/runs`, `/api/runs/{id}`, `/api/registry`, `/api/forecasts/{gid}`.
- **Registry now holds M1–M8; L1–L8 not yet** (their `register.py` missing). In the real run: M2–M4 error because `m234_common.py` builds `<root>/stryke.duckdb` (should use `inputs.provider.db` / `supervisor.stryke_db_path()` = `<root>/db/ncaab_stryke.duckdb`); M5/M7/M8 need `artifacts/spec.json` (their fit step); M6 needs scikit-learn and is `unavailable` in cold start (<3 prior games). Per-model statuses: `model_status` table / `/api/registry`.
- **Requirements**: numpy, duckdb, pyyaml, **pandas** (rowbuilder / duckdb→Python), pyarrow, scikit-learn (M6), fastapi, httpx (tests).
- `tests/conftest.py` now puts `ncaab/machine` on sys.path (fixes `test_availability.py`).
