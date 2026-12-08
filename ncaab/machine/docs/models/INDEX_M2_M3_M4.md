# NCAAB M2 / M3 / M4 (2026-12-03)
| model | version | registry status | verdict (dev walk-forward, not OOS) |
|---|---|---|---|
| [M2](M2.md) | `m2-ncaab-0.2.0` | development | beats flat; opponent-adjusted form helps slightly; loses to ridge, M1, market; total +2.6 high |
| [M3](M3.md) | `m3-ncaab-0.1.0-reduced` | development | beats flat on 187 eligible games; under-confident (slope 1.29); loses to M1, market |
| [M4](M4.md) | `m4-ncaab-0.4.0` | development | home term + pace calibration + team-foul bonus state: beats flat and ridge on win, margin and total bias small; total no better than flat and its interval too narrow |
Cold-start rules, the partial-history fallback decision (no) and the calibration checks: [COLDSTART_AND_CALIBRATION.md](COLDSTART_AND_CALIBRATION.md).
Shared PIT layer `backend/ncaab_machine/m234_common.py`; tests `backend/tests/test_m234.py` (26); tools `backend/tools/m234/` (results `~/MomentoArchive/ncaab/machine/m234/{eval,calibration}/`). Extra runtime deps: scikit-learn, scipy.
