# NCAAB injuries on momento-hz-1: kit (prepared and tested locally; nothing here has been run on hz-1)

Files only, no edit to anyone else's code: the runtime and API are started through two new entry modules in `ncaab/injuries/` (systemd drop-ins), so rolling back = removing the drop-ins.
Store: `/var/lib/momento/ncaab/injuries/injuries.sqlite` (ONE writer: the collector; runtime/API open it read-only). Everything is research only, GET-only, public pages only.

## Order (one command at a time; each idempotent; needs ../01_install_code.sh done with a bundle built AFTER this kit: `00_bundle_on_mac.sh`)
1. `bash 10_install_collector.sh` : store dir, collector + weekly-refit units, seeds the ESPN roster cache (about 3 min), starts the collector (Covers page every 300 s with ETag, RotoWire-CBB/Bluesky every 60 s, rosters daily). Limits: nice 19, CPU 25%, MemoryHigh 200M / Max 300M, `momento-apps.slice`.
2. `bash 11_backfill.sh` (optional) : Bluesky history back to 2026-11-01 (publish-time receipt proxy, flagged backfill).
3. Wait ~10 minutes, then `bash health_check_injuries.sh` (collector part must be OK: fetch ages, listings parsed, roster cache, errors). **Risk to check first**: hz-1 is a datacenter IP; if covers.com or public.api.bsky.app refuse it the collector logs errors and the health check FAILs (then run the collector on the Mac instead; the code is identical).
4. `bash 12_enable_overlay.sh` : verifies the overlay installs on the deployed code, installs the two drop-ins (runtime -> `python -m ncaab.injuries.runtime_main run`, API -> `ncaab.injuries.api_app:app`, both with `NCAAB_INJURY_DB`), restarts runtime and API, runs the health check.
5. Weekly candidate refit (optional): `systemctl enable --now momento-ncaab-injuries-refit.timer` writes `/var/lib/momento/ncaab/injuries/calibration/candidate-<date>.json`; a person reviews it and replaces `ncaab/injuries/status_table.json` in the next bundle. Never auto-applied.
Rollback: `98_disable_overlay.sh` (drop-ins removed, participation-only again; collector keeps running). Uninstall: `99_uninstall_injuries.sh [--purge]`.

## What the overlay does
- **Listing source**: Covers.com NCAAB injuries page + RotoWire CBB headlines (Bluesky). Every fetch and every changed revision is stored with its receipt time; events expire after 72 h, Covers state stands until the player is removed (`CLEARED`).
- **Probabilistic p_plays**: calibrated 2026-27 table P(plays | status): OUT 0.024, QUESTIONABLE 0.365, PROBABLE/confirmed available 0.93; DOUBTFUL (n=3) and UNKNOWN are shown and fingerprinted but do not override.
- **Point in time**: a listing counts only if `receive_ts_ns < cutoff` (supervisor cutoff = min(now, tip)); the API default as-of is the same convention.
- **Registry models**: the supervisor's availability fingerprint now includes the listings known at the cutoff; a status change creates a `lineup_change` trigger, which re-runs exactly the models with `reads_availability=True` (M2, M5, M6, M7; M1/M3/M4/M8 are skipped as before). M5/M6/M7 read `mm.avail` candidates: a listed player's `p_play` is replaced by the calibrated value (participation p kept as `p_play_participation`), then the existing lost-value, recency weight and scenario draws apply unchanged (a player already missing from most recent games stays priced into ratings: the recency weight). M2 uses the participation proxy plus the fingerprint (its features are unchanged). Games without any listing keep the old fingerprint and values exactly.
- **Out-of-simulation**: no player is removed from a simulation; an OUT listing acts through p_play (0.024) in the scenario draws, as in the NBA stack's probabilistic output.
- **Safety**: if any seam is missing in the deployed code the overlay is NOT installed (loud log, `injury_overlay.json` says why, health FAILs) and the runtime starts normally; if the store is missing every seam is a pass-through.

## API (site)
`GET /api/injuries/{gid}[?asof=ISO]` -> per team the listed players (player, athlete_id, status, body_part [Covers], p_plays, source, link, received_at, note), `as_of`, `tip`, and `coverage`: the honest line (only about 4% of rotation absences were ever listed before tip, 95% CI 3-6%; no listing is NOT evidence of availability) with the numbers. `GET /api/injuries/health` -> the same checks as `health_check_injuries.sh`.

## Tests
`PYTHONPATH=.:ncaab/machine/backend:ncaab/machine uv run --python 3.12 --with numpy --with pandas --with pyarrow --with duckdb --with fastapi --with httpx --with scikit-learn --with pyyaml --with scipy python -m unittest ncaab.injuries.tests.test_overlay ncaab.injuries.tests.test_injuries` (13 tests: PIT strictly-before, fingerprint unchanged/changed, overlay on candidates, install on the real classes, per-cutoff cache, missing-seam and missing-store behaviour, API route, health).
