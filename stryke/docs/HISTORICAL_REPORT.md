# STRYKE Phase II.c — historical intelligence, point-in-time reconstruction and zero-leakage replay: final report

Generated 2026-10-16T08:21+00:00 from the running API (`stryke/historical/report.py`). Companion documents: `docs/ARCHITECTURE.md` (design), `docs/ENGINEERING_REPORT.md` (Phase II.c addendum), `docs/ACCEPTANCE_REPORT.md` (model acceptance), methodology chapter *Historical & time travel* in the app.

## 1. Historical coverage (stored, reconstructed games)

| Season | Competition | Games | First | Last | Possessions | Shots | With XY | Event wallclock | Mean min diff | Pts mismatch | Non-5v5 segs | Source | Timestamp quality |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2015-16 | preseason | 100 | 2015-10-02 | 2015-10-23 | 19521 | 16303 | 1.000 | 0.992 | 1.084 | 65 | 0 | espn_site_api | ESPN event wallclock only; no correction times |
| 2015-16 | regular | 453 | 2015-10-27 | 2015-12-26 | 85521 | 74137 | 1.000 | 0.991 | 0.860 | 337 | 0 | espn_site_api | ESPN event wallclock only; no correction times |
| 2018-19 | playoffs | 82 | 2019-04-13 | 2019-06-13 | 16159 | 14258 | 1.000 | 0.992 | 2.583 | 1 | 23 | espn_site_api | ESPN event wallclock only; no correction times |
| 2018-19 | preseason | 64 | 2018-09-28 | 2018-10-12 | 13570 | 11313 | 1.000 | 0.993 | 2.168 | 3 | 7 | espn_site_api | ESPN event wallclock only; no correction times |
| 2018-19 | regular | 1230 | 2018-10-16 | 2019-04-10 | 247930 | 219462 | 1.000 | 0.992 | 2.516 | 37 | 334 | espn_site_api | ESPN event wallclock only; no correction times |
| 2020-21 | regular | 160 | 2020-12-22 | 2021-05-12 | 32626 | 28325 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2023-24 | regular | 654 | 2023-10-24 | 2024-04-02 | 131560 | 116624 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2024-25 | regular | 1230 | 2024-10-22 | 2025-04-13 | 246924 | 219529 | 1.000 | 1.000 | 0.012 | 0 | 2 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2025-26 | playoffs | 80 | 2026-04-18 | 2026-06-13 | 15608 | 13630 | 1.000 | 1.000 | 0.003 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2025-26 | preseason | 43 | 2025-10-10 | 2025-10-17 | 8975 | 7653 | 1.000 | 1.000 | 0.001 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2025-26 | regular | 1229 | 2025-10-21 | 2026-04-12 | 248460 | 218984 | 1.000 | 1.000 | 0.009 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2026-27 | preseason | 55 | 2026-10-03 | 2026-10-15 | 11475 | 9544 | 1.000 | 1.000 | 0.186 | 0 | 6 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |

Ingestion job at report time: phase `running`, season `2015-16`, done 1929, failed 0, errors 0. Supported seasons: 2015-16, 2016-17, 2017-18, 2018-19, 2019-20, 2020-21, 2021-22, 2022-23, 2023-24, 2024-25, 2025-26, 2026-27; liveData from 2019-20, ESPN before.

Checkpoint (per season: stored ids / absent / failed): 2015-16: 553/18/0; 2018-19: 1378/43/0; 2020-21: 160/0/0; 2023-24: 654/0/0

## 2. Walk-forward model comparison (each window scored by a bundle trained strictly before its cutoff)

**2025-26 regular** — 5 windows; shot-weighted: make log-loss 0.6384 vs league pre-cutoff 0.6916; zone log-loss 1.4697 vs league 1.5982; usage log-loss 1.5678 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2025-11-20 | 213 | 2024-25_regular | 2.0/0.5/2.0 | 184 | 32864 | 0.6410 | 0.6917 | 1.4768 | 1.6021 | 1.5681 | `1016-075129-cc0509a5` |
| 2025-12-20 | 401 | 2024-25_regular | 0.5/0.5/2.0 | 226 | 40466 | 0.6396 | 0.6912 | 1.4781 | 1.6076 | 1.5646 | `1016-075339-0c1c2026` |
| 2026-01-19 | 627 | 2024-25_regular | 2.0/0.5/2.0 | 186 | 32999 | 0.6368 | 0.6910 | 1.4748 | 1.6024 | 1.5662 | `1016-075702-c0a734d4` |
| 2026-02-18 | 818 | 2024-25_regular | 2.0/0.5/2.0 | 225 | 39896 | 0.6368 | 0.6913 | 1.4645 | 1.5935 | 1.5673 | `1016-080220-1a8bc75d` |
| 2026-03-20 | 1035 | 2024-25_regular | 0.0/0.5/2.0 | 186 | 33122 | 0.6380 | 0.6928 | 1.4538 | 1.5842 | 1.5736 | `1016-080857-380ff424` |

## 3. Backtests

### Pregame (cutoff = tip, projected starters, bundle trained before the cutoff)

| Run | Window | Mode | Games | Predicted | Team PPP RMSE model | RMSE league pre-cutoff | mean xPPP | mean observed | Starters matched (of 5) |
|---|---|---|---|---|---|---|---|---|---|
| `pregame-2025-26-2026-01-05-5210ee` | 2026-01-05 → 2026-01-12 | completed_game | 40 | 40 | 0.1269 | 0.1236 | 1.1681 | 1.1176 | 4.58 |

### In-game (reconstructed intragame states, cutoff = event wallclock + 45 s)

`ingame-0022500502-172519` game 0022500502 (reconstructed_intragame): 

## 4. Mandatory demonstration (one game per era; pregame cutoff = tip; eligible bundle; determinism)

| Game | Season | Date | Cutoff | Mode | Source | Bundle | Trained through | Knowledge cutoff | Max eligible obs | Deterministic | Status | Projected = eventual (home / away) | home xPPP | away xPPP |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E152400827933 | 2015-16 regular | 2015-11-02 | 2015-11-02T16:00:00-08:00 | completed_game | espn_site_api:summary:400827933 | `20261016-082114-d82f2dc3` | 2015-11-01 | 2015-11-02T16:00:00-08:00 | 2015-11-01 20:54:08-08:00 | True | validated | 3/5 / 5/5 | 1.076 | 1.085 |
| E182401070733 | 2018-19 regular | 2018-10-24 | 2018-10-24T16:00:00-07:00 | completed_game | espn_site_api:summary:401070733 | `20261016-081928-b0fb373b` | 2018-10-23 | 2018-10-24T16:00:00-07:00 | 2018-10-23 20:14:29-07:00 | True | validated | 5/5 / 5/5 | 1.048 | 0.985 |
| 0022000141 | 2020-21 regular | 2021-01-10 | 2021-01-10T12:00:00-08:00 | completed_game | nba_livedata_s3:playbyplay_0022000141 | `20261016-081312-99f8bf69` | 2021-01-09 | 2021-01-10T12:00:00-08:00 | 2021-01-09 21:27:46.100000-08:00 | True | validated | 5/5 / 5/5 | 1.152 | 1.022 |
| 0022300120 | 2023-24 regular | 2023-11-01 | 2023-11-01T16:30:00-07:00 | completed_game | nba_livedata_s3:playbyplay_0022300120 | `20261016-081112-608db976` | 2023-10-31 | 2023-11-01T16:30:00-07:00 | 2023-10-31 21:59:39.600000-07:00 | True | validated | 5/5 / 4/5 | 1.086 | 1.124 |
| 0022500502 | 2025-26 regular | 2026-01-05 | 2026-01-05T16:00:00-08:00 | completed_game | /Users/user/MomentoArchive/rotations/data/raw/2025-26/0022500502_pbp.json.gz | `20261016-081518-99ce5767` | 2026-01-04 | 2026-01-05T00:00:00+00:00 | 2026-01-04 14:59:06.900000-08:00 | True | validated | 5/5 / 4/5 | 1.161 | 1.165 |

Each record (`STATE/demo/<gid>.json`) stores the permitted feature snapshot per team (games eligible, last eligible observation, per-player gp / USG / TS / pts-per-min as of the cutoff), the projected five with evidence, the eventual starters as an evaluation target only, the full inference, the exclusions list, the prediction hash from two identical calls and the pointer to the future-game mutation test.

### Possession-by-possession replay — game 0022500502 (reconstructed_intragame)

| Elapsed | Period | Clock | Score (home–away) | Ball | Information cutoff | Events seen | Bundle trained through | xPPP | Note |
|---|---|---|---|---|---|---|---|---|---|
| 496.0 | 1 | 224.0 | 24–22 | NYK | 2026-01-06T00:29:10.500000+00:00 | 85 | 2026-01-04 | 1.130 |  |
| 956.0 | 2 | 484.0 | 43–36 | DET | 2026-01-06T00:48:22.800000+00:00 | 167 | 2026-01-04 | 1.073 |  |
| 1439.0 | 2 | 1.0 | 64–54 | DET | 2026-01-06T01:07:23.500000+00:00 | 245 | 2026-01-04 | 1.108 |  |
| 1983.0 | 3 | 177.0 | 83–65 | DET | 2026-01-06T01:50:01+00:00 | 357 | 2026-01-04 | 1.158 |  |
| 2363.0 | 4 | 517.0 | 101–73 | DET | 2026-01-06T02:14:02.700000+00:00 | 452 | 2026-01-04 | 1.107 |  |
| 2865.8 | 4 | 14.2 | 121–90 | NYK | 2026-01-06T02:26:06+00:00 | 523 | 2026-01-04 | 1.137 |  |

each inference uses events up to the state's wallclock + 45 s and a bundle trained before the game date; later possessions never enter

### Possession-by-possession replay — game E182401070733 (reconstructed_intragame)

| Elapsed | Period | Clock | Score (home–away) | Ball | Information cutoff | Events seen | Bundle trained through | xPPP | Note |
|---|---|---|---|---|---|---|---|---|---|
| 749.0 | 2 | 691.0 | 22–42 | DAL | 2018-10-24T23:49:40+00:00 | 146 | 2018-10-23 | 1.148 |  |
| 1440.0 | 3 | 720.0 | 48–58 | None | 2018-10-25T00:36:15+00:00 | 307 | 2018-10-23 | 1.090 |  |
| 2160.0 | 4 | 720.0 | 80–87 | None | 2018-10-25T01:08:41+00:00 | 450 | 2018-10-23 | 1.131 |  |
| 2880.0 | 4 | 0.0 | 111–104 | DAL | 2018-10-25T01:50:35+00:00 | 619 | 2018-10-23 | 1.023 |  |

each inference uses events up to the state's wallclock + 45 s and a bundle trained before the game date; later possessions never enter

## 5. Validation summary

- `tests/test_leakage.py` (temp store, 70 games of 2025-26): future-game mutation (flipped shot results and tripled points in a later game change neither the pinned prediction nor a refit through the same cutoff), future-lineup mutation, future-model rejection (409) with labelled retrospective override, season-average contamination, strict-mode exclusion of games without a finalization wallclock, cross-season prior older than the cutoff, lineup hindsight kept as evaluation target only, same-day timestamp precision — 8 passed.
- Every historical answer carries `prediction_timestamp`, `feature_data_cutoff`, `training_data_cutoff`, `max_eligible_observation`, the replay-integrity block and the exclusions list (machine-readable audit record).
- Replay integrity: **no mode is certified zero-leakage**. The archived feeds carry event wallclocks, not publication logs; `reconstructed_intragame` is the best available level and is labelled as reconstructed.

## 6. Missing datasets and limitations (never fabricated)

- 2015-16 → 2018-19 come from ESPN: no `possession` field (inferred from the acting team), no NBA area labels (zones from coordinates only), integer minutes in the box (minutes reconciliation tolerance), players outside the NBA personId cross-reference get synthetic ids.
- ESPN feeds omit some made field goals (box FGM − play-by-play made FG per game): 2015-16 preseason 0.92; 2015-16 regular 2.09. Team scores stay exact (running score); player shot counts are therefore slightly low in those seasons and the gap is reported, never filled in.
- Games whose source play feed is empty are recorded as `pbp_unavailable` and never stored as reconstructed games: 2018-19 playoffs: 2; 2018-19 preseason: 2; 2018-19 regular: 2.
- No historical injury reports, lineup announcements, shot-clock readings, defender locations or tracking data; the lineup engine's historical status is therefore `PROJECTED` from eligible games and the inactive list recorded in the box score of the target game (that list is the only target-game field used, documented as availability ambiguity).
- Correction time is unavailable (single archived snapshots); revision-time tests therefore cover only first-observed vs ingestion time.
- Cross-season priors require the previous season's bundle; the first ingested season of each era is a labelled cold start.
- Performance: liveData ingestion ≈ 60 games/min on this machine; ESPN ≈ 20 games/min (rate-limited); cutoff bundle fit 20–60 s per season-to-date; replay state ≈ 50–150 ms; inference ≈ 30–80 ms per state.

## 7. Classification (never promoted automatically)

- **Walk-forward make / zone / usage models (2025-26, 5 windows)**: VALIDATED — every window's cutoff bundle beats the pre-cutoff league baseline on data it never saw (yes); consistent with the game-clustered holdout audit in `docs/ACCEPTANCE_REPORT.md`.
- **Pregame team-PPP backtest `pregame-2025-26-2026-01-05-5210ee`** (40 games): DESCRIPTIVE ONLY — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE 0.1269 vs league constant 0.1236; mean xPPP 1.168 vs observed 1.118 (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched 4.58 of 5.
- **ESPN-era inference (2015-16 → 2018-19)**: EXPERIMENTAL — early-season cutoffs train on a handful of eligible games with a cold-start prior, most players carry synthetic ids, and the feeds have the source gaps listed above; records are reproducible and cutoff-clean but not performance-validated.
- **Replay integrity**: no mode is certified zero-leakage; `reconstructed_intragame` is the best supportable level (event wallclock + 45 s) and is labelled as such on every answer.
