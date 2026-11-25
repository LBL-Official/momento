# NCAAB under feature lab

Trade definition: `TRADE_FRAME.md`. Data: our S3 archive only (normalized quotes + ESPN feed + catalog), via the
parent folder's `extract.py`.

Rebuild (memory-capped, one date at a time; re-run after new games are normalized):

```bash
cd research/ncaab_h2_pace
nice -n 10 uv run --with duckdb python extract.py --from 2026-11-24
nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with scipy python features/build_features.py --from 2026-11-02 --to 2026-11-30
nice -n 10 uv run --with pandas --with numpy --with pyarrow python features/finalize.py
```

View: `python3 features/serve.py` → http://127.0.0.1:3920 (localhost only; launch config `ncaab-feature-lab`).
Outputs: `~/MomentoArchive/ncaab/h2pace/features/{signals.parquet,data.json}`.

Caveats:
* `pace_ratio_1h` uses the sample's 1H points per possession (~1.03) to turn the pregame total into possessions.
  Second-half efficiency is higher, so the ratio sits below 1 (~0.93) in every state. Read it relatively.
* League constants (1H PPP, 3P%) come from the whole sample.
* Correlations are exploratory. Nov 18–23 was the pace study's held-out block. New rules need games from Nov 25
  onward as their holdout.
