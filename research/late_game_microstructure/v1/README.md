# Late-game NBA order-book microstructure — v1

Research only. Submits nothing. Reads the archive's tapes from S3, read-only. No bot, collector, host or live rule is
touched. `LIVE EXECUTION = FALSE`. Findings: `REPORT.md`.

## Layout

```
config/      split_rule_v1.md (+ amendments), split_v1.json, primary_hypothesis_v1.json, frozen_specs_v1.json, *.sha256
lgm/         the study package (see REPORT.md §7)
artifacts/   machine-readable results (CSV / JSON) and figures/
```

Data lives outside `~/Desktop` (launchd/TCC rule): `$LGM_DATA`, default `~/MomentoArchive/lgm/`:

```
tape/{kalshi,nba,espn}/<UTC day>/seg_*.mkt   copies of the archive's raw tapes (≈28 GB for 2026-10-20..24)
extract/kalshi/<day>/seg_*.{parquet,json}    winner-market frames + per-segment sequence checks
derived/                                     top / comp (composite book) / trades / gens / ctl / nba_actions / game_state
grid/<game>.parquet, <game>.raw.parquet      100 ms grids and exact book events per game
triggers/<definition>.parquet                shock triggers with outcomes (development games)
```

`extract/`, `derived/`, `grid/` and `triggers/` regenerate from `tape/`. `tape/` re-downloads from S3. All of
`~/MomentoArchive/lgm/` can be deleted when no longer needed.

## Reproduce

```bash
cd research/late_game_microstructure/v1
UV=/Users/user/Projects/kalshi-desk/.tools/uv/uv
$UV venv --python 3.14 ~/MomentoArchive/lgm/.venv
$UV pip install --python ~/MomentoArchive/lgm/.venv/bin/python numpy pandas pyarrow duckdb scipy matplotlib scikit-learn statsmodels
B=s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27
for s in kalshi nba; do for d in 2026-10-20 2026-10-21 2026-10-22 2026-10-23 2026-10-24; do
  aws s3 sync --only-show-errors "$B/tape/$s/$d/" ~/MomentoArchive/lgm/tape/$s/$d/ --exclude "*.open"; done; done
mkdir -p ~/MomentoArchive/lgm/registry && for d in 2026-10-20 2026-10-21 2026-10-22 2026-10-23 2026-10-24; do
  aws s3 cp --quiet "$B/registry/games/$d.json" ~/MomentoArchive/lgm/registry/; done
~/MomentoArchive/lgm/.venv/bin/python -m lgm.run_all      # development study + dev check of the frozen pipeline
~/MomentoArchive/lgm/.venv/bin/python -m lgm.build_grids oos
~/MomentoArchive/lgm/.venv/bin/python -m lgm.oos          # frozen OOS evaluation (needs config/frozen_specs_v1.json)
```

* The split is locked and never rewritten: `lgm.split --write` refuses if `config/split_v1.json` exists.
* `lgm.data` refuses to load an OOS game for any purpose other than `oos`, and only once the frozen specs exist.
* Runtime on an M-series Mac with 8 workers: extraction ≈ 4 min, book replay ≈ 9 min, everything else ≈ 15 min.

## Results files (`artifacts/`)

| File | Content |
|---|---|
| `coverage_audit.csv` | Per game: split, final margin, deltas, trades, generations, receive lag, play-by-play lag |
| `dataset_manifest.json` | Every tape segment used (bytes, record range, wall range, kept frames, sequence anomalies) and the SHA-256 of each derived table |
| `fam_a_grid.csv` | Hypothesis A/D: 81 shock definitions × 56 regime cells × 14 outcomes, cluster-bootstrap CIs, BH q-values, early/late split |
| `momentum_slopes.csv` | Unconditional momentum / reversal slopes by regime |
| `matched_controls.csv` | Shock triggers vs matched no-shock controls |
| `fam_b_regressions.csv` | Hypothesis B: forward change on book pressure, with and without past changes |
| `fam_ce_splits.csv` | Hypotheses C/E: joint conditions and event attribution |
| `repricing_profile.csv` | Hypothesis E: share of the move completed around made baskets |
| `cross_book_leadlag.csv` | Stale-book check between the two winner books |
| `fam5_classifier_logo.csv` | Family 5 follow / fade / ignore, leave-one-game-out |
| `fam6_twin_book.csv` | Family 6 crossed composite book vs latency |
| `p1_dev.csv` | Pre-registered P1 on development |
| `selection_last60.csv` | Chronological selection (Oct 20-21 → Oct 22-23) for the late-game candidates |
| `c3_sensitivity_dev.csv` | S2 latency, size, exit, maker and observable-clock sensitivity (development) |
| `devcheck_*.csv` | Frozen pipeline run on development (must equal the development numbers) |
| `oos_trades.csv`, `oos_summary.csv`, `oos_claims.csv`, `oos_meta.json` | The OOS evaluation, every trade |
| `late_game_book_state.csv` | Contested-book share and touch depth by clock segment |
| `figures/fig1..fig10_*.png` | Report figures |
