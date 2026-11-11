# Joint-distribution relative-value market making (research, v1)

Research simulation on the cloud ingestor's Kalshi NBA archive. Submits nothing, touches no bot, collector or host.
S3 is read only. Result: `REPORT.md`. Mathematics: `docs/MATH.md`.

Data: the v1 extract `~/MomentoArchive/rv_mm/data` (normalized top-of-book, trades, status, game state of the
full-game winner / spread / total / team-total contracts). Intermediates: `~/MomentoArchive/rv_mm/jd1/`.
Environment: `~/MomentoArchive/rv_mm/venv` (duckdb, numpy, scipy, pytest). The v1 loaders are imported, not copied.

```
scripts/s02_arb_scan.py        exact-arbitrage LP on a 10 s grid, every game; replication bounds; all-maker LP
scripts/s03_fit.py             15 s panel per game: quotes, state, fits A / B / C
scripts/s04_calibrate.py       live model D (training games only); how A, B, C, D disagree  -> out/calibration.json
scripts/s05_backtest.py        rubber-band baskets: 44 strategies x 3 fill scenarios on the same episodes + controls
scripts/s06_arb_examples.py    every arbitrage window as a trade ticket with proof and executability -> out/arb_examples.json
scripts/s07_report.py          leaderboard (game-clustered CIs), freeze on train+validation, test, controls
scripts/s08_export_viewer.py   replay data for viewer/index.html (open the file in a browser)
scripts/s09_forward_extract.py unseen games into a separate root; then  JD_FORWARD=1  s03, s02, s05, s07 --forward
tests/                         python -m pytest tests
```

Package `jd/`: `payoff.py` (score lattice, atoms), `arb.py` (LPs, exact by row generation), `dist.py` (fits, live
model), `basket.py` (builders, optimiser, exposures, terminal payoff), `sim.py` (post-only maker fills under
CONS / BASE / OPT, taker fills), `engine.py` (episodes, entry / completion / exit policies, settlement).

Split (chronological, by game, the v1 split): train to 2026-10-29, validation to 2026-11-02, test from 2026-11-04.
Every one of those games was already used by the v1 study for other hypotheses, so all of it is exploratory. The six
games of 2026-11-10 (tip 2026-11-11 00:30Z onward) were not settled in the development catalog and are evaluated
only by the frozen specification (`out/frozen_spec.json`, `out/forward_results.json`).
