# NCAAB: end of the 1st half, pace gap >= 50%

- `pace_gap_1h.ipynb` — executed notebook (Plotly charts, tables, conclusions). `pace_gap_1h.html` — the same, self-contained export.
- `data/games_1h.parquet`, `data/entries_1h.parquet` — one row per game at the half, one row per ladder strike at the half (built by `code/build_dataset.py` from the frozen panel in `research/ncaab_2h_acceleration_v1` and the pace-gap window table in `research/ncaab_pace_gap_ladder_v2`; read-only on the archive).
- `code/build_gap_paths.py` — gap trajectories after the half (`data/gap_paths_1h.parquet`) and the NO-bid moves per entry (`data/entry_moves_1h.parquet`) from the study outputs; notebook sections 5d-5f.
- `code/make_notebook.py` regenerates the notebook; execute with `uv run --python 3.12 --with jupyter --with nbconvert --with ipykernel --with pandas --with pyarrow --with plotly --with scipy --with numpy jupyter nbconvert --to notebook --execute --inplace pace_gap_1h.ipynb`.
- `artifact/` — the interactive page (private Claude artifact) and its JSON data; `code/export_artifact_data.py` rebuilds the JSON.
Research only; no orders. Entries assume the NO bid fills. Data through 2026-11-27 (885 games, 26 with gap >= 50%).
