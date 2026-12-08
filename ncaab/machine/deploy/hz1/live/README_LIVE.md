# Live ESPN poller + live loop on hz-1 (kit; prepared and tested locally, NOTHING here has been run on hz-1)

Chain: ESPN college summary -> `momento-ncaab-live-poller` (append-only, receipt-stamped) -> `/var/lib/momento/ncaab/machine/live_obs/<gid>.jsonl` -> runtime `LiveRunner`
(every `NCAAB_LIVE_EVERY_S`=10 s, a game whose feed file did not change is skipped) -> `<runtime>/live/<gid>.<M>x<L>.jsonl` (stamped with the observation's receipt time) -> API
`GET /api/live` (feed health) and `GET /api/live/<gid>` (feed state + every M x L series) and the existing `GET /api/forecasts/<gid>` (`live` key). Research only; read-only public GETs.

## What changed in code (all in the next bundle; additive, tested)
* `live_poller/poller.py`: gzip, per-poll ledger, raw plays, `lineup` rows, `LiveObsProvider` (live store for games that have a file, else the reconstructed daily plays; delegates everything else to the wrapped provider), env knobs (`NCAAB_ESPN_BASE`, `NCAAB_*_POLL_S`, `NCAAB_MIN_GAP_S`; defaults = production values 4 s / 6 s / 0.45 s).
* `supervisor.build()`: when `NCAAB_LIVE_OBS` is set the provider is wrapped in `LiveObsProvider`; `run` loop: full cycle every `interval_s` (60 s) as before, plus a live-only cycle every `NCAAB_LIVE_EVERY_S` (default 10 s).
* `multi.LiveRunner.cycle`: skips a game whose feed `signature` (size, mtime) is unchanged since the last pass.
* `api.py`: new `/api/live`, `/api/live/{gid}`. Nothing existing was changed.
Unit: nice 19, idle IO, CPU 30 %, MemoryHigh 150 M / Max 250 M, no swap, `NoNewPrivileges`, writes only `live_obs`; process-wide ceiling 0.45 s between requests (~2.2 req/s), 4 s per live game (6 s on a stoppage, 20 s in the 10 min before tip), stretching to `n x 0.45 s` on a big slate.

## Order on hz-1 (root; one command at a time; each idempotent)
1. Mac: `bash ncaab/machine/deploy/hz1/00_bundle_on_mac.sh` -> run the printed scp.  hz-1: `bash <kit>/01_install_code.sh <bundle>` (new release dir; the runtime keeps running the OLD code until step 4).
2. `bash <kit>/live/05_live_install.sh` -> checks the release has the live code, creates `live_obs` (owner momento), installs the poller unit + the runtime/API drop-ins (`live.conf`). Starts nothing.
3. (optional dry look) `sudo -u momento env NCAAB_LIVE_OBS=/tmp/lo PYTHONPATH=... /opt/momento/ncaab-machine/venv/bin/python -m live_poller.run --stop-after-s 60 --max-games 2` while games are live (writes `/tmp/lo`, delete afterwards).
4. `bash <kit>/live/06_live_start.sh` -> enables+starts the poller, restarts runtime and API once (new code + env), then runs `07_live_verify.sh`.
5. Verify any time: `bash <kit>/live/07_live_verify.sh` (exit 0 healthy). During games: `curl -s 127.0.0.1:3111/api/live` (games with `age_s` < 15 and `game_state: in`), then
   `curl -s 127.0.0.1:3111/api/live/<espn gid> | python3 -m json.tool | head -80` (`feed.n_observations` and each `pairings.<M>x<L>.n` must grow, `last_observation.received_ns` within ~10 s of now).
   Raw: `tail -2 /var/lib/momento/ncaab/machine/live_obs/<gid>.polls.jsonl` (`http_status` 200, `changed`), `journalctl -u momento-ncaab-live-poller -n 30`.
## Rollback
`bash <kit>/live/91_live_rollback.sh` = stop+disable+remove the poller unit, remove both drop-ins, restart runtime + API (back to the reconstructed daily plays; pregame data untouched; `live_obs` kept, `--purge` deletes it).
To also revert the code: `bash <kit>/90_rollback_code.sh`. A stored live forecast is never rewritten; a rollback just stops new ones.

## Local end-to-end test (done 2026-12-04, scratch dir, no network except a local replay server)
`uv run --python 3.12 --with numpy --with pandas --with duckdb --with pyyaml --with scikit-learn --with pyarrow --with fastapi --with httpx --with pytest python deploy/hz1/live/e2e_local.py <scratch> <game.json>`:
a finished real ESPN game (401917377, 473 plays, team ids mapped to synthetic rated teams) is replayed through a local ESPN-shaped server at 25 plays/s -> real poller subprocess -> real registry (M1..M8 x L1..L8) in a scratch Supervisor -> API.
Result: 473/473 plays stamped (23 polls, all changed), 308 live forecasts in 28 pairings (M2..M5 x L2..L8; every stored forecast's `received_ns` equals a play's receipt, `obs_source=live_poller`, series in receipt order), `/api/live` and `/api/live/<gid>` return them (feed state, latest observation with `prev_poll_ns`).
Not served in the test, and why: M1 (blocked in the synthetic harness), M6..M8 (no player data in the scratch store: `NO_PREGAME`/unavailable), **L1 is SILENT for every model (it emitted no forecast on this game: unexplained, ask the L1 owner)**. On hz-1 the served set depends on which models have a published pregame forecast.
Tests: `live_tests/test_poller_matrix.py`, `live_tests/test_poller_stamps.py`, `backend/tests/test_{multi,runtime,schedule_registry}.py`: 42 pass.

## Known limits
* ESPN publishes ~35-46 s after the play's wallclock; a live forecast is therefore ~40 s behind the court (see ../../../docs/LIVE_FEED.md). The Kalshi quote shown beside it is real-time: do not present the forecast as faster than the feed.
* A game first seen mid-way (poller started late) stamps its backlog with the first poll's receipt (`prev_poll_ns` = 0 on those rows): honest, but the adapters see a burst.
* Live cycle cost grows with pairings x observations (state is rebuilt by replay each pass); the test ran 18 live cycles at a 1 s cadence over 28 cells x 473 observations without falling behind, but per-cell timing was not measured; watch `journalctl -u momento-ncaab-machine-runtime` on a 60-game night and lower `NCAAB_LIVE_EVERY_S` pressure by raising it to 20 if the cycle exceeds ~15 s.
* One poller writer per `live_obs`; the Mac plist must not run at the same time.
