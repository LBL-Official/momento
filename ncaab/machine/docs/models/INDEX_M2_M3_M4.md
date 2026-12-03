# NCAAB M2 / M3 / M4 (2026-12-03)
| model | version | registry status | verdict (dev walk-forward 2026-11-18..30, not OOS) |
|---|---|---|---|
| [M2](M2.md) | `m2-ncaab-0.1.0` | development | beats flat; loses to ridge, M1, market |
| [M3](M3.md) | `m3-ncaab-0.1.0-reduced` | development | beats flat on 187 eligible games; loses to M1, market |
| [M4](M4.md) | `m4-ncaab-0.2.0` | development | with the home term: beats flat and ridge on win, margin unbiased; total still 4.4 low, no better than flat; loses to M1 on margin/total and to the market |
Shared PIT layer `backend/ncaab_machine/m234_common.py`; tests `backend/tests/test_m234.py` (22); eval `backend/tools/m234/` (results `~/MomentoArchive/ncaab/machine/m234/eval/`). Extra runtime deps: scikit-learn, scipy.
Store: `NCAAB_STRYKE_DATA=<root>` (`<root>/db/ncaab_stryke.duckdb`) or the supervisor provider's db.
