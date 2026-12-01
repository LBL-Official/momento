# momento-gap — halftime pace gap on STRYKE / MACHINE (research)

Interactive explorer for the NCAAB halftime pace-gap study (`research/ncaab_1h_pace_gap_notebook/`), rebuilt as a static
browser app in the spirit of `momento-replay/` and extended with **MACHINE-NCAAB** run from each archived halftime state.
Research only. Submits nothing. Not deployed anywhere.

## Run

```bash
cd momento-gap
uv run --python 3.12 --with numpy --with pandas --with pyarrow --with pyyaml python build.py private   # needs ~/MomentoArchive/gap/private/pack_private.json
python3 serve.py private            # http://127.0.0.1:3791  (company-only, red banner)
python3 build.py public && python3 serve.py public --port 3792   # http://127.0.0.1:3792  (model + ESPN only)
```

Tests: `uv run --python 3.12 --with pytest --with numpy --with pandas --with pyarrow --with pyyaml python -m pytest tests -q`

## The two data layers (hard constraint)

Until Kalshi authorises it in writing, nothing Kalshi-derived is published (AGENTS.md; `docs/operations/KALSHI_PERMISSIONS_REQUEST.md`;
MARKET REPLAY stays private).

| Layer | Contents | Where it lives |
| --- | --- | --- |
| PUBLIC | ESPN first-half box, PPA / xPA / luck, the NCAA rules context, MACHINE-NCAAB distribution of the final total, the model's own pace gap, MACHINE vs a public statistical baseline | `export/pack_public.json` (committed), `dist/public/` |
| PRIVATE | Kalshi ladder, market-implied total and gap, NO bid / ask, spreads, tickers, fills, market-vs-MACHINE scores | `~/MomentoArchive/gap/private/pack_private.json` (outside the repo), `dist/private/` (git-ignored) |

`python build.py public` emits no market code, no market fields and no market text; `tests/test_gap.py` greps the output for the
forbidden tokens and for every private ticker. `build.py private` refuses to run without the private pack.

## Pipeline

1. `run_machine.py grid` — DEV-only config grid for the MACHINE halftime run (ratio of 2H to 1H possessions, weight on observed 1H pace, shrink of 1H shooting). Chosen by mean CRPS of the 2H-points forecast on DEV; EVAL is never used.
2. `run_machine.py final` — chosen config + a pace shock measured on DEV, 4,000 paths per game, every game with an ESPN box (`~/MomentoArchive/gap/runs.pkl`).
3. `build_packs.py` — scoring (CRPS, calibration, strike-level Brier / log loss, game-clustered bootstrap) and the two packs.
4. `build.py public|private` — static app in `dist/`.

## What MACHINE is here (maturity)

`ncaab/machine` (kernel `ncaab-machine-kernel-0.1.0`, contract `ncaab-machine-results/0.1`) is a v0 scaffold: team-level, one base state class,
PROVISIONAL college coefficients (never fitted on college data), no home-court term, no players. Rules come from the canonical `ncaab/rules`
2026-27 engine (two 20-minute halves, 1-and-1 at 7 team fouls, double bonus at 10, fouls reset at the half, 30 s shot clock). This app starts
the kernel at period 2, 20:00, with the observed halftime score; both offences use the game's own first-half rates (shrunk toward earlier-date league
rates, point-in-time) because per-team inputs do not exist yet. Runs are classified `retrospective_research`. It is a model, not a signal.
