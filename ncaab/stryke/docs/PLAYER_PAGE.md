# STRYKE-NCAAB player Advanced Stats page (2026-12-04)

Same page as the NBA STRYKE Advanced Stats (tabs, filter bar, sub-tabs, Research Summary cards, uncertainty/quality chips, exports),
built on the college feed. Research only; submits nothing; touches no bot, collector, NBA STRYKE code or host.
Coverage per feature: `PLAYER_FEATURES_COVERAGE.md`. Frontend API contract: `FRONTEND_API_REQUESTS.md`. Screenshots: `docs/screens/`.

## Pieces
| Piece | Where |
|---|---|
| Derived layer (lineups from substitutions, possessions, shots with geometry, FT trips, stints, quality) | `ncaab/stryke/features/derive.py` -> `~/MomentoArchive/ncaab/stryke/features/derived.duckdb` (copy-on-write + atomic rename) |
| Feature modules (forks of the NBA ones, college rules, priors fit on 2026-27 only) | `features/{frames,usage,shots,model,possession,lineups,temporal,discovery,fam_common,stats,shrink,registry}.py` |
| Service + data-version cache + precompute | `features/{service,cache}.py` -> `features/cache.duckdb` |
| API (same paths as NBA `/api/features/*`, plus players/teams) | `ncaab/stryke/api/{app,features}.py`, :3011 |
| Frontend NCAAB mode (league switch, college court, "Unavailable for college" states) | `stryke/frontend/src/{league.ts,NcaabApp.tsx,components/CourtCollege.tsx,styles/ncaab.css}` + small edits |
| hz-1 kit (files only, not installed) | `ncaab/deploy/hetzner-advanced/` |

## Run locally
```bash
cd /Users/user/Desktop/Momento
PYTHONPATH=$PWD NCAAB_STRYKE_DATA=~/MomentoArchive/ncaab/stryke ncaab/.venv/bin/python -m ncaab.stryke.cli features-build   # new games only (~1 min per 100 games)
bash ncaab/bin/ncaab-stryke api                                                                                     # :3011; startup warm begins after 20 s
cd stryke/frontend && npx vite                                                                                      # then open http://strike.localhost:3000/#/ncaab
```
`features-build --full` re-derives everything (~25 min for 1,770 games). Only one process may own `cache.duckdb`: when the API runs, use
`POST /api/features/precompute` (not the `features-warm` CLI). Filters: opponent, home/away, period (1, 2, 3+ = OT), margin, origin,
teammate on/off, stint age, games in scope, `as_of` (point-in-time).

## Warm by design
Payloads are stored compressed in `cache.duckdb`, keyed (player, scope, filters, FEATURE_VERSION) and stamped with the derived store's
data version. Fresh -> served as is; data moved -> served stale (<= 48 h) while one background worker recomputes; true miss -> computed once
(single-flight). Startup precompute: tier 1 = default view of every player with games (3,792), tier 2 = five common filter combos
(home, away, 1st half, 2nd half, close games) for the core rotation (1,293 players with >= 8 games and >= 150 min): 10,257 payloads.
Measured: cold compute 1.0-1.4 s (3.8 s when it also fits the shot model), served from cache 16 ms; payload ~175-250 KB JSON, ~48 KB
compressed -> ~0.5 GB for all 10,257 payloads (165 payloads measured: 7.7 MB compressed). Rate ~1 payload/s when idle, so a full warm
takes ~3 h and runs at low priority in one thread (RAM capped: DuckDB 900 MB). Order is minutes-descending, so rotation players are warm first.
After a data build, restart the API (the kit does) so in-process league priors are rebuilt; stale payloads stay servable meanwhile.

## Verification
* Real UI on real 2026-27 players (e.g. Dayjaun Anderson 5177218), desktop and 375 px phone: all tabs render; college half court with the located shots.
* Tests (`ncaab/tests`, 20 pass): derivation (clock, geometry, zones, same-clock substitution ordering, possession engine), cache fresh/stale/miss,
  payload key parity with the NBA payload, determinism (float-rounded), point-in-time `as_of`, unsupported paths, possession totals vs box.
* Reconstruction quality: 1,584 of 1,769 games (89.5%) pass every check; the rest are excluded from lineup/possession features, not repaired.

## What is not available (and shown as such)
Shot clock, touches/passes, contest, catch-and-shoot, who drew non-shooting fouls, tracking, official lineups, pre-tip starters, model-adjusted
usage counterfactual (URE adjusted), defender terms in xSV. Left/right court side is the feed's frame. Details and per-feature status: coverage doc.

## Known gaps
* NBA regression of the shared components was only partly checked in the browser (the NBA API reachable during the session returned 500); NBA code paths are unchanged by construction (league adapter).
* Reason strings of `partial` blocks are shown as chips; no block currently returns `unsupported` on a rotation player, so the "Unavailable for college" state is exercised only on small samples.
* Full warm not finished at the time of writing (running in the dev API); hz-1 deployment requires the owner's approval (`deploy/hetzner-advanced/README.md`).
