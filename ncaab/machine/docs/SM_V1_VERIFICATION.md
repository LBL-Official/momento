# SM V1 NCAAB: independent verification (spec §8), 2026-12-03

Verifier: session spawned from the supervisor, independent of the builders. Code under test: `ncaab_machine/{checkpoints,replay_cli,prediction_store}.py`, `lcommon/{events,ladder}.py`.
Nothing in the builders' code was changed. Tests: `ncaab/machine/backend/tests/verify_sm_v1/` (145 tests: 106 pass, 39 fail, 1 skipped; **the 39 failures are findings and were not weakened**).
Store: `~/MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb`, 2026-27 finished games with plays: **1 633** (1 645 completed; 12 have no plays). DuckDB memory_limit 2 GB, read-only.

```bash
cd ncaab/machine/backend && NCAAB_STRYKE_DATA=~/MomentoArchive/ncaab/machine/v1 \
 uv run --python 3.12 --with numpy --with pandas --with pyarrow --with scikit-learn --with duckdb --with fastapi --with httpx --with pyyaml --with pytest \
 python -m pytest tests/verify_sm_v1 -q -p no:cacheprovider          # ~55 s (replay CLI tests ~65 s of that when run alone)
python -m tests.verify_sm_v1.recon OUT.json                          # per-game reconciliation rows (7 s)
```

## 1. Failing invariants (owner to fix; exact game ids)

| # | Invariant | Result | Games / evidence | Likely owner |
|---|---|---|---|---|
| F1 | Checkpoint score = scoring plays by team | **6 games' halftime (and media) score is home/away SWAPPED or unmapped** vs the sum of scoring plays (the `plays.home_score/away_score` columns disagree with `games`): | 401911255, 401919014, 401920887, 401925889, 401928999 (swapped); 401924949 (scoring plays map to one team only: sum 54-0, box 89-46). Replayed *final* wrong in 8 games: those six + 401911334 (feed ends mid-game, 107-55 vs 107-58) + 401926838 (feed ends on a Substitution at 45-58 vs 52-70; its play counts are ~1.5x box, see F7) | supervisor (checkpoints / store ingest): decide per game which side the score columns belong to, or mark the checkpoint `unavailable` with a reason |
| F2 | Checkpoint score never below an earlier included play | **Media-timeout checkpoint score is one basket behind** when the timeout row carries a stale score | 401929001 (80-27 vs 81-27), 401919827 (38-27 vs 38-28), 401922030 (70-21 vs 71-21), 401919020 (38-47 vs 39-47). Cause: `Builder.feed` takes the score of the last row listed, rows (Substitution, timeout, rebound) sometimes lag. 633 of 1 633 games have a score column that falls in list order (1 084 Substitution rows, 273 MadeFreeThrow, 209 PersonalFoul, 148 Dead Ball Rebound, 40 OfficialTVTimeOut). Halftime End Period row: 0 of 1 633 stale | supervisor / `lcommon.events` (use running max, or recompute from scoring plays) |
| F3 | Snapshot hash depends only on pre-cutoff information | **FAILS in all 10 case games** (every real checkpoint): `decision.events_excluded_after` and `same_clock_after_excluded` are inside the hashed body, so a live process at the cutoff and a replay of the finished archive hash differently. The `snapshot_sha256` stored beside each prediction therefore cannot be reproduced live | `test_snapshot_hash_is_function_of_pre_cutoff_information_only[*]` | supervisor: keep those counts as diagnostics outside the hash |
| F4 | Receipt basis internally consistent | Plays excluded by the receipt rule still contribute to the checkpoint score because the trigger row's score columns are cumulative (synthetic fixture). Real data: 144 of 1 626 media checkpoints drop at least one play (596 plays in all; 313 of 1 633 halftimes drop at least one); **in all 144 the score is identical to the event-time score** | `test_receipt_basis_drops_plays_received_after_trigger_and_labels_it` | supervisor |
| F5 | Replay reproducible from the saved seed | **M1 pregame forecast is not reproducible**: same game, same inputs, same cutoff, `n_sims` 200: p_home 0.795 then 0.750 (401927398); n_sims 400: 0.7475 then 0.6725. `supervisor.simulate_m1` calls `releases.run_game(...)` without `seed=` (supervisor.py:254), so `inputs.seed` (`multi.seed_for`) is ignored and every run draws a fresh seed. A re-run cannot reproduce a stored prediction (the store keeps the original, so no corruption) | `test_replay_cli.py::test_replay_is_deterministic` | supervisor / M1 adapter |
| F6 | `checkpoints.reconcile()` runs | **Raises `TypeError: 'DuckDBPyConnection' object is not iterable`** on its first call (checkpoints.py ~266, `for r in cur` after `con.execute(...)`; DuckDB returns the connection). The migration map names it as the reconciliation tool (`tools/checkpoint_coverage.py` not found under `ncaab/machine/`) | `test_supervisor_reconcile_runs_on_a_small_slice`; my own `recon.py` replaces it for this report | supervisor |
| F7 | Unknown state preserved | A `PersonalFoul` whose team id is not one of the two teams leaves `team_fouls` at (0, 0) as if known (no unknown marker). Real data: 13 such rows, 35 fouls with no athlete | `test_foul_with_unmapped_team_is_not_silently_zero` | supervisor / `lcommon.state` |
| F8 | Ladder rejects illegal paths | `paths_from_arrays` accepts a path tied after regulation with 0-0 overtime points (a final tie, so P(home)+P(away) < 1). Float points, negative points, OT points on an untied path are rejected | `test_ladder_invariants.py::test_path_tied_after_overtime_is_rejected` | live session |

Passing, worth recording: halftime snapshot excludes every period-2 play (mutation test on all 10 case games); media checkpoint state is unchanged when every later play is scrambled
or deleted; the same-clock convention counts match an independent count (78 % of media timeouts, 1 276 of 1 626, have at least one same-clock play listed after the trigger and 87 %,
1 417, one before: the convention matters); an inferred timeout never becomes a decision state (`status: unavailable`, `inferred_candidate.kind: inferred`); event-time and
reconstructed-receipt snapshots are labelled and `pit_basis` correct; snapshots are deterministic and independent of row arrival order; duplicates are dropped and counted (0
duplicate play ids in 2026-27); the prediction store is append-only, keeps the original first, detects edits and deletions (hash chain); a replayed pregame record equals the saved
one; pregame cutoff = tip - 12 h and the coefficient `train_through` precedes the game date; ladder: totals/spread/winner probabilities sum to 1 and are monotone, OT contribution from
the same paths, spread +0.5 equals P(home), 31-29 fixture (85 points, 4.25 vs 3.00, +41.7 %) and a mid-game required-rate fixture; the live session's own `live_tests/test_ladder.py` passes (4/4).

## 2. Case games (real 2026-27 games, run through checkpoints + replay CLI)

| Case | Game id | Why | Result |
|---|---|---|---|
| overtime x3 | 401921098 | periods 5, 118-115 | OT handled: period count, one End Period per period, elapsed 2 550 s, team fouls carry; **2OT 401919001** and **1OT 401927398** likewise (1 OT game: foul carry asserted exactly) |
| low-scoring half | 401920949 | 37 points at the half (lowest in 2026-27) | halftime state correct |
| foul-heavy | 401928388 | 66 personal fouls (most in the season) | team and player foul counts equal the independent count at halftime and at the media timeout |
| neutral site | 401920982 | `neutral_site` (269 of 1 633 games are neutral) | flag propagates to all three snapshots. Side note: its media score is 46-40 against 46-38 from scoring plays (score column 2 above the scoring rows, section 3) |
| missing lineup | 401920765 | box lists 5 starters, 35 DNP rows with null minutes, one team's minutes sum 160 | on-court sets come from the feed only, never box starters; box starters are not filled in. 5 other games have < 10 starters: 401927373, 401924949, 401925888, 401911334, 401917915 |
| no identifiable 2H media timeout | 401928796 | no `OfficialTVTimeOut` in period 2; first charged timeout at 7:53 | `unavailable`, candidate labelled `inferred`. The other 6: 401920772, 401921418, 401922264, 401925892, 401929400, 401931195 (7 of 1 633 = 0.4 %) |
| same-clock ordering | 401920124 (subs, foul after timeout), 401929282 (FTs before and after) | | included/excluded exactly per the documented convention. Consequence (documented, not a bug): substitutions listed after the timeout at the same clock are excluded, so the on-court five at the checkpoint is as of the timeout's list position |
| duplicates / corrections | synthetic | the store keeps only the FINAL revision of each play | corrections are invisible in this archive; dedup by play_id tested with synthetic duplicates |
| not covered by history | | recorded first-receipt times (the store has none; live-forward capture needed), live second-half media timeout timing, corrected plays | receipt basis is a reconstruction (wallclock + 60 s lag); labelled |

## 3. Reconciliation across all 1 633 finished 2026-27 games

Replayed state / play-derived counts against `games`, `team_game`, `player_game`. Denominator 1 633 unless stated.

| Check | Mismatches | Explanation |
|---|---|---|
| `team_game.points` = `games` score | 0 | |
| Last play's score = `games` | 8 | the F1 six + 401911334, 401926838 (truncated feeds) |
| Replayed final (Builder) = `games` | 8 | same 8 games |
| Sum of scoring plays = `games` | 3 | 401911334, 401924949, 401926838 |
| Feed ends with `End Game` | 12 | 401911334, 401926838 truncated; 401916125, 401920806 end on a Defensive Rebound; 8 end on `End Period` (401917914, 401921698, 401925685, 401925897, 401926141, 401926143, 401926825, 401927867): game over without the closing row. Scores are right in all but the two truncated |
| Replayed final period = `games.periods` | 0 | OT counts reconcile (68 OT games among those with plays; the store's 70 completed OT games are 58 x 1, 11 x 2, 1 x 3 OT) |
| Duplicate play ids / clock rising inside a period | 0 / 0 | |
| Score column falls in list order | 633 games | stale scores on non-scoring rows (F2); counted, never re-sorted |
| FGA from plays = box FGA | 7 games | 401909730, 401911197, 401920769, 401924949, 401925049, 401926214, 401926838; 1-2 off except 401924949 (team ids unmapped), 401926838 (duplicated play set) |
| FTA from plays = box FTA | 2 | 401924949, 401926838 |
| OREB / TOV from plays = box | 4 / 11 | off by 1 in all but 401924949, 401926838, 401911197; net play-minus-box over the season: FGA -20 of 194 922, FTA +5 of 67 713, OREB +3 of 37 561, TOV -3 of 42 016 |
| PersonalFoul rows = box `pf` | 318 games (2 845 of 3 270 team-games match) | ESPN's team pf includes **Technical Foul** rows: PersonalFoul + Technical matches in 3 184 of 3 270; **72 games remain** (28 team-games, box pf null in 3 games: 401909492, 401909564, 401928998). Builder bonus counts exclude technicals, which is the NCAA rule |
| sum(player_fouls) = foul rows | 19 | fouls whose team is not in the game (13 rows) or no athlete (35 rows): F7 |
| Team minutes = 200 + 25 x OT | exact in 1 342 games, within +-3 in all but 15 | the 291 inexact are whole-minute rounding: bulk -2..+3. Outside the band: 401906865, 401909492 (null), 401909564 (null), 401911391, 401917977 (210), 401919827 (208), 401920765 (160), 401921085, 401921107 (175), 401925049, 401926067, 401926838 (100/102), 401928834, 401928998 (57/67), 401929409 |
| Player rows with null minutes and not DNP | 51 games (76 rows) | missing in the box; those games' minute sums are low |
| Replay possessions vs box estimate | median ratio **0.972**, 5th-95th pct 0.912-1.042; within 5 %: 1 145 of 1 630, within 10 %: 1 593 | replay undercounts ~3 % (closes possessions only at specified events); the box formula is itself an estimate, so this is a bias, not an error rate. 37 games outside 10 %: worst 401924949 (34 vs 138), 401926838 (109 vs 69), 401921084 (138 vs 158). 3 games have no box stats |
| Halftime state | 0 of 1 633 unavailable | 6 swapped (F1) |
| Media checkpoint | 7 of 1 633 unavailable | no observed 2H TV timeout; 27 disagreements with the scoring-play sums: 4 stale-row (F2), 5 swapped + 401924949 (F1), and 17 where the score column is 1-2 points above the scoring-play sum (scoring rows missing from the list, e.g. 401909720, 401911000, 401920982, 401929282) |
| Half splits vs box | not reconcilable | the store has no half splits; halftime score is checked only against the scoring plays |

## 4. Verified on history / forward evidence / unavailable

- **Verified on historical data**: checkpoint cutoff mechanics, no post-cutoff leakage in state, same-clock convention, OT handling, final-score and box reconciliation (with the exceptions above), prediction-store immutability, ladder arithmetic and legality.
- **No forward evidence yet**: live receipt times (store has none; `pit_basis: recorded` untested on real rows), live media timeout timing, corrections after the fact.
- **Depends on unavailable inputs**: recorded first-receipt times, half-by-half box splits, pre-tip starters (thin on 6 games), a ground-truth possession count.
- Not done: the chronological evaluation / holdout figures vs saved predictions (spec §8 "displayed figures match saved predictions") belong to the m5678 and site sessions; I verified the replay-to-store path for pregame only. Simulator-sourced ladder paths were not re-derived here: ladder invariants were checked on independently generated paths, plus the live session's own test.

## 5. Re-run on the latest code (2026-12-04)

`tests/verify_sm_v1`: **132 pass, 13 fail, 1 skipped** (was 106/39/1). The code-level defects F1-F8 now pass, including swapped/stale checkpoint scores, snapshot hash, receipt basis, M1 seed, `reconcile()`, unmapped fouls, and the ladder tie check. The 13 remaining failures are all in `test_reconciliation_all.py` and are **data findings in the ESPN feed or box score**, not code defects. Same game ids as section 3:
- final / last-play score != games: 401911255, 401911334, 401919014, 401920887, 401924949, 401925889, 401926838, 401928999 (8); scoring-play sum != games: 401911334, 401924949, 401926838 (3); no closing `End Game`: 12 games (list in section 3).
- play counts vs box: FGA 7, FTA 2, OREB 4, TOV 11 games.
- PersonalFoul + Technical vs box pf: 72 games; sum(player_fouls) vs foul rows: 19 games (unattributed fouls, section 3).
- minutes outside +-3: 15 games; null minutes: 51 games.
- replay possessions outside 10 % of the box formula: 37 games. Per `SM_V1_RECONCILIATION_NOTES.md` the Builder's `poss_n` is a different definition (about -3.8 per game); the box-convention count on the play rows reconciles (within 1 in 99.6 %). My test still compares `poss_n`, so it will keep failing by definition until it is repointed at `possessions_box_convention`.

**Not yet done (usage limit reached):** invariants for the new pieces: possession simulator paths (`ncaab/machine/sim`, `sim/api.py::ladder_inputs`), timeout-state forecast (live), strength snapshots PIT (`strength.py`: sealed sha256 per as-of date must not include games on or after the date), ensemble held-out dates. The tests are not written.
