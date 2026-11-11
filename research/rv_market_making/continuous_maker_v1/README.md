# Continuous residual-conditioned market making on Kalshi NBA team totals (research, v1)

Historical replay and simulation only. Every simulated order is post-only; there is no taker order in the code.
Submits nothing, touches no bot, collector or host. Reads the local extract of the cloud archive.

Start with `MAKER_POLICY_REPORT.md` (the answer), then `MICROSTRUCTURE_REPORT.md`, `FAILURE_DECOMPOSITION.md`,
`JOINT_VALUE_REPORT.md`, `INVENTORY_RISK_REPORT.md`, `RESEARCH_GAPS.md`, `FORWARD_PROTOCOL.md`.
Every policy and split: `ALPHA_LEADERBOARD.csv`. Replay terminal: `viewer/index.html`
(launch entry `cm-maker-terminal`, http://localhost:3812).

```
env   ~/MomentoArchive/rv_mm/venv ; data ~/MomentoArchive/rv_mm/data ; intermediates ~/MomentoArchive/rv_mm/cm1
needs ../joint_distribution_v1 (15 s distribution panels, loaders) and ../v1/rvmm (archive loaders)

scripts/s01_audit.py              execution audit: clocks, tape order, what removes displayed size       -> out/audit.json
scripts/s02_prep.py [--fine]      per-game panel: 5 s (signals, controls) and 1 s (books, prints)        -> cm1/prep, cm1/prep1
scripts/s03_signal.py             does the residual predict the team-total mid? estimators, placebos      -> out/signal.json
scripts/s04_backtest.py           36 quoting policies x fill rules (--share, --probe, --coarse variants) -> cm1/bt*
scripts/s05_report.py             policy table, paired tests, power, freeze                               -> out/results.json, ALPHA_LEADERBOARD.csv
scripts/s06_micro.py              real maker fills by state; simulated fill-hazard maps; calibration      -> out/micro.json
scripts/s06b_real_fill_checks.py  attempts to break the real-fill finding                                 -> out/real_fill_checks.json
scripts/s06c_wings.py             width / tail hypothesis on real fills                                   -> out/wings.json
scripts/s07_cases.py              replay cases + comparison for the terminal                              -> viewer/data.js
scripts/s08_freeze.py             sha256 manifest of the frozen specification and code                    -> out/frozen_manifest.json
tests/                            python -m pytest tests   (10 tests, synthetic books)
JD_FORWARD=1 <script>             the same pipeline on a separate root for games outside the development set
```

`cm/flex.py`: distribution-free ladders and the convolution reference for team totals.
`cm/mm.py`: the quoting engine (decision clock, 0.5 s order latency, post-only rejection, fill rules CONS / BASE /
OPT / SHARE, inventory caps, run-off, maker hedges, order and decision logs). Deterministic.
