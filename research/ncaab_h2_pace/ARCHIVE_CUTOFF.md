# Archive cutoff and reproduction (committed 2026-11-25)

**Data source:** our archive only, `s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/`.
- `normalized/ticker_updates`, `normalized/trades`: quotes and prints (projected by `extract.py`).
- `normalized/espn_plays`, `normalized/game_state`: ESPN feed with receipt times (`first_seen_ns`).
- `catalog/markets/<date>.json`: strikes, results, ESPN links.
- `tape/espn`, `tape/kalshi`: raw responses and frames (`meta.py`, `motivating_tape.py`, `mto/motivating_replay.py`).
- Team priors: STRYKE-NCAAB export `~/MomentoArchive/ncaab-public-dev/dev-export/team_game.parquet` (2025-26).

**Cutoff:**
- Development used the normalized tables through `ticker_updates/date=2026-11-24/hour=19`.
- Schedule dates are 2026-11-02 … 2026-11-23. Nov 24 is used only for the motivating App State–Yale replay
  (raw tape).
- Holdout: games scheduled 2026-11-25 onward, scored once (see `mto/PROTOCOL_PRIMARY16.md`).

**Studies in this folder:**

| Study | Status | Entry points |
|---|---|---|
| Pace study (frozen 2026-11-24, EVAL Nov 18–23 spent) | Done | `PROTOCOL.md`, `REPORT.md`, `results/` |
| Historical scoring 2024-26 | Done | `HIST_SCORING.md` |
| Feature lab (exploratory) | Done | `features/` (UI `features/serve.py`, port 3920) |
| Pace audit, persistence, anchor check (exploratory) | Done | `persistence/AUDIT.md` |
| Media-timeout test (frozen, secondary) | Holdout pending | `mto/PROTOCOL_MTO.md`, `mto/RESULTS_MTO.md` |
| **16:00 primary test (frozen)** | Holdout pending | `mto/PROTOCOL_PRIMARY16.md`, `mto/frozen_primary16.json`, `mto/FREEZE_PRIMARY16.sha256` |

**Rebuild, memory-capped, one step at a time** (local data under `~/MomentoArchive/ncaab/h2pace/`):

```bash
cd research/ncaab_h2_pace
nice -n 10 uv run --with duckdb python extract.py --from 2026-11-02 --to 2026-11-24
nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with scipy python panel.py
nice -n 10 uv run --with pandas --with numpy --with pyarrow --with scipy --with scikit-learn --with duckdb --with tabulate python analysis.py
nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with scipy python mto/mto_panel.py --tag c16_dev --anchor C16
nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with tabulate python persistence/audit.py
```

Holdout: `mto/daily_forward.sh` (daily scheduled task; coverage only until the one-time trigger).
