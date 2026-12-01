# NCAAB: end of the 1st half, pace gap >= 50%

- `pace_gap_1h.ipynb` — executed notebook (Plotly charts, tables, conclusions). `pace_gap_1h.html` — the same, self-contained export.
- `data/games_1h.parquet`, `data/entries_1h.parquet` — one row per game at the half, one row per ladder strike at the half (built by `code/build_dataset.py` from the frozen panel in `research/ncaab_2h_acceleration_v1` and the pace-gap window table in `research/ncaab_pace_gap_ladder_v2`; read-only on the archive).
- `code/build_gap_paths.py` — gap trajectories after the half (`data/gap_paths_1h.parquet`) and the NO-bid moves per entry (`data/entry_moves_1h.parquet`) from the study outputs; notebook sections 5d-5f.
- `code/make_notebook.py` regenerates the notebook; execute with `uv run --python 3.12 --with jupyter --with nbconvert --with ipykernel --with pandas --with pyarrow --with plotly --with scipy --with numpy jupyter nbconvert --to notebook --execute --inplace pace_gap_1h.ipynb`.
- `artifact/` — the interactive page (private Claude artifact) and its JSON data; `code/export_artifact_data.py` rebuilds the JSON.
Research only; no orders. Entries assume the NO bid fills. Data through 2026-11-27 (885 games, 26 with gap >= 50%).

## Late-game realism and the forward shadow (sections 5g-5l, added 2026-11-29)
- `code/build_late.py` (archive) and `code/build_late_rec.py` (ladder recorder): strike-level entries at 15/10/5/3 minutes left with bid, ask, mid, spread, forward paths and a print-based fill simulation for a resting NO bid (`data/late_entries/`, `data/late_entries_rec.parquet`).
- `code/fetch_depth.py` / `attach_depth.py`: S3 5-minute full-depth book checkpoints (L2) joined to the entries (`data/late_depth.parquet`; raw checkpoints in `data/depth/` are not committed, rebuild with `fetch_depth.py`). `code/validate_panel.py`: panel quotes vs the exchange book at checkpoint instants (`data/panel_validation.parquet`).
- `code/build_endgame.py`, `code/endgame_model.py`: play-by-play state as of each mark and the endgame forecast vs the ladder (`data/endgame_*.parquet`, `endgame_model_summary.json`).
- `shadow_endgame_v1/`: frozen forward test (SPEC.md, FREEZE.sha256, `score.py`, `forward_score.sh`, `forward/` ledger and running table). No orders.

## Deep-ITM NO rule, fill-calibrated (2026-11-30)
`deep_itm_normal_model.ipynb` / `.html` (generator `code/make_deep_notebook.py`), frozen spec `deep_itm_v1/SPEC.md` + `FREEZE.sha256`, tests `deep_itm_v1/tests/test_deep.py`. Builders: `code/deep_common.py`, `build_deep.py` (entries at 8 clock windows with print-based fills for bid / +1c / +2c), `deep_model.py` (Normal remaining-points model), `deep_score.py`, `deep_backtest.py`, `deep_orders.py` (your orders vs the fill model). Data in `data/deep*`.
