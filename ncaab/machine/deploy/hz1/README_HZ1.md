# NCAAB SM V1 on momento-hz-1: kit (prepared and tested locally; nothing here has been run on hz-1)

Layout on hz-1: code `/opt/momento/ncaab-machine/{releases/<sha12>,current,venv}` (NEW; `/opt/momento/ncaab-src` and `/opt/momento/ncaab-venv` are never touched), data
`/var/lib/momento/ncaab/machine/{runtime,stryke-snapshot,export,predictions_export}`, authoritative store `/var/lib/momento/ncaab/stryke/db/ncaab_stryke.duckdb` (written by the 14:40 UTC
build and the evening sweeps). The runtime reads ONLY the snapshot (`NCAAB_STRYKE_DATA=.../stryke-snapshot`), never the live store. Everything is research only; no order code.

## Exact order (one command at a time; each is idempotent)
0. Mac: `bash ncaab/machine/deploy/hz1/00_bundle_on_mac.sh` -> prints the tarball path, sha256 and the scp command (nothing is sent). On hz-1 `mkdir -p /root/ncaab-machine-bundles`, then run the printed scp.
1. hz-1: `bash /root/<unpack>/01_install_code.sh /root/ncaab-machine-bundles/ncaab-machine-<ts>.tar.gz` (first time you need the scripts: `tar -xzf <bundle> -C /root/kit ncaab/machine/deploy/hz1` then run from there). Creates the release dir, `current` symlink, venv (numpy pandas pyarrow scikit-learn duckdb pyyaml fastapi httpx uvicorn) and prints the registry (expect M1..M8, L1..L8, no load errors).
2. hz-1: `bash .../02_snapshot.sh` -> installs `momento-ncaab-snapshot.{service,timer}` (02:00 02:30 04:10 06:20 15:10 15:40 16:30 UTC, idempotent), runs the first snapshot, prints games count / max date.
3. hz-1: `bash .../03_runtime.sh` -> installs runtime, API and export units (nothing started).
4. **Handover (Mac -> hz-1)**: on the Mac `launchctl bootout gui/$(id -u)/com.momento.ncaab.machine.runtime` and `.../com.momento.ncaab.shadow.daily`, only after step 2-3 succeeded. One writer per data dir: the Mac runtime data (`~/MomentoArchive/ncaab/machine/runtime`) and the hz-1 data are separate trees; do not run both agents against forward records, or the forward record (shadow + prediction store) splits. To keep the Mac history, rsync `~/MomentoArchive/ncaab/machine/runtime/` once to `/var/lib/momento/ncaab/machine/runtime/` BEFORE step 5 (runtime unit stopped, files owned by momento).
5. hz-1: `bash .../04_start.sh` -> starts runtime, API (127.0.0.1:3111, read-only: `NCAAB_API_READONLY=1`), export timer (17:00 UTC), then runs the health check.
6. Verify: `bash .../health_check.sh` (exit 0 = healthy): units active, snapshot < 30 h, supervisor cycle < 10 min old, API health, memory, journal errors, single writer. Within the next slate: `curl -s 127.0.0.1:3111/api/supervisor/status` and a stored run: `curl -s '127.0.0.1:3111/api/runs?limit=3'`.
Rollback code: `bash .../90_rollback_code.sh` (back to the previous release). Uninstall: `bash .../99_uninstall.sh` (units only; `--purge` also deletes code and data).

## What is new in the code (tested locally: backend/tests/test_schedule_registry.py, 6 tests)
- `schedule_registry.RegistryScheduleProvider` (env `NCAAB_SCHEDULE_FROM_REGISTRY=1`): the supervisor slate = store games + archive `registry/games/<date>.json` NCAAB games (espn_game_id, start) not yet in the store, with team ids from the store, then `teams.abbreviation`, then the ESPN public scoreboard (by event id; also gives neutral and venue state); unresolved games are skipped and counted, never guessed. Locally the abbreviation route alone resolves 60 % of a day's registry games and every resolved id equals the store's; the scoreboard route covers the rest (76 events returned for 2026-11-28).
- `snapshot_store.py`: copies only when no writer holds the store's `.writer.lock`, size+mtime unchanged across the copy, copy opens read-only with sane contents, never replaces a newer snapshot with an older one; atomic `os.replace`; exit 2 = busy (timer retries). Tested: unchanged no-op, busy kept, partial file cleaned.
- API read-only switch on hz-1; sqlite timeout 60 s; shadow lock.

## Limits and decisions to know
- Unit limits: runtime MemoryHigh 2.2 G / Max 3 G, CPUQuota 200 %, nice 19, `momento-apps.slice`; API 0.7 / 1.0 G; snapshot 0.9 / 1.2 G; export 2.2 / 3 G (hz-1 has ~11 GB free; the 60-game M1..M8 slate peaked at 735 MB on the Mac).
- The site export on hz-1 replays the last 2 finished ET days from the snapshot; `comparison.json`, `matrix.json`, `component_status.json` are static copies from the release bundle (refresh with `tools/backfill_models.py` + `tools/model_compare_report.py`, heavy: run manually). Kalshi inside replay files needs `compare/kalshi_quotes.jsonl` (public candles, built on the Mac); on hz-1 new games get `market.available=false` until the shadow market log (archive topbook reader) is wired into the export: not done.
- The archive root default `/var/lib/momento/archive-scratch/2026-27` is the current scratch-cutover location; if the archive moves, change `NCAAB_ARCHIVE_ROOT` in the units.
- The live ESPN poller kit is `live/` (README_LIVE.md).
- Time source for the registry is hz-1's own archive agent; if the agent is down the supervisor falls back to the store schedule (same as the Mac).

## Addendum (2026-12-04): upcoming-forecast export
`momento-ncaab-upcoming-export.{service,timer}` (every 5 min, read-only on the runtime data) runs `backend/tools/export_upcoming.py`: for every game with a trigger whose tip is within the last 12 h or in the future it writes `export/site/v1/upcoming/<gid>.json` (schema `ncaab-site-upcoming/1.0`: M1..M8 each with the stored forecast + rerun history, or status/reason: blocked / unavailable / skipped / error / not_run) and `upcoming_index.json`. Install: `03_runtime.sh` copies the units; enable with `systemctl enable --now momento-ncaab-upcoming-export.timer` after the runtime is active. The daily `site_export` still writes the replay files of finished games.
