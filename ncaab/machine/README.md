# MACHINE-NCAAB (`ncaab/machine/`) — college simulation framework, v0 scaffold

**Status 2026-11-03:** research/shadow scaffold. Arms nothing, submits nothing, never touches `machine/` (NBA),
`momento-nba-001` or `momento-live`. Owner directive 2026-11-02, Part IV; plan `docs/research_lab/NCAAB_EXPANSION_PLAN.md`
§2, §5. **Lineage:** this is a *recorded fork* of the audited NBA MACHINE — every component names its source file,
commit and transfer-matrix row (`docs/research_lab/MACHINE_TRANSFER_MATRIX.md`).

- API: FastAPI `127.0.0.1:3111` (`backend/ncaab_machine/api.py`; `bin/ncaab-machine` to start).
- Data: `~/MomentoArchive/ncaab/machine` (Mac) / `/var/lib/momento/ncaab/machine` (momento-hz-1); env `NCAAB_MACHINE_DATA`.
- Contract: `ncaab-machine-results/0.1` (league-tagged; win prob, score/margin/total distributions with quantiles,
  OT prob + distribution, cover probs vs arbitrary spread/total lines, per-half tables, separated uncertainty).
  Player-level stats are **not modelled** by the team-level v0 and are therefore **absent, declared in
  `not_modelled`** — never zero-filled.

## What runs today

- Possession-level Monte Carlo kernel (`engine.py`, ncaab-machine-kernel-0.1.0): 10 000 sims/game standard
  (configurable 100–200 000), deterministic same-seed replay, per-block exact path regeneration, pace shock,
  trajectory grid. All game mechanics flow through the **rules interface**.
- Clock calibration (`pace.py`): target possessions → pilot-fitted pinned `dur_scale`; pilot seed keyed on
  (game, cutoff) — kernel 0.4.0 MCS-010 adopted from day one. Constants PROVISIONAL until measured on college data.
- Estimation pipeline (`estimation.py`): hierarchical (empirical-Bayes) team effects, **2026-27 college data only**
  (standing rule enforced in code; earlier seasons → `NOT_FOR_FORECASTS`), point-in-time `train_through` guard
  (ET-date rule, matrix row 19), posterior sds for **epistemic sampling** (one coefficient draw per RNG block;
  the block-clustered SE then includes coefficient uncertainty). **No real college coefficients exist yet** —
  the pipeline is validated on synthetic data; high reported uncertainty early is correct behaviour.
- Tests (`backend/tests/`): rules values + **rules-swap test** (the kernel carries no NBA/NCAA literals of its own),
  determinism, block regeneration, terminal-distribution exactness, mechanics invariants (halves, one-and-one vs
  double bonus, foul reset at the half / carry into OT, OT jump ball, alternating arrow), measured MC convergence,
  synthetic estimation recovery, contract shape, PIT refusals.
- Benchmarks (`backend/bench/bench.py`): pregame latency, live-update latency, memory, slate concurrency 10/20/40/60
  vs the CLOUD_OPS 105 s deadline. Server runs ONLY via `systemd-run --slice=momento-apps.slice` in the
  14:30–17:00 UTC window (header of the file). **Measured 2026-11-03** (Mac M4 + momento-hz-1 CPX32 in-window):
  hz-1 10k pregame 1.24 s, 2k live update 0.11 s, 60-game live slate 1.76 s wall vs the 105 s deadline, 60-game
  pregame slate 22.3 s, unit peak 258.5 MB. Verdict + caveats: `docs/research_lab/MACHINE_TRANSFER_MATRIX.md` §4.
  Results: `/var/lib/momento/ncaab/machine/bench/` (hz-1), `~/MomentoArchive/ncaab/machine/bench/` (Mac).

## Rules interface (`backend/ncaab_machine/rules.py`)

The canonical season-versioned NCAA men's rules engine is **`ncaab/rules/`** (separate workstream). It landed on
2026-11-03 and `CanonicalRulesAdapter` now implements the `RulesEngine` protocol over it; `active_rules()` (used by
the API) prefers the adapter and falls back to the provisional config, and
`tests/test_rules_adapter.py` proves the kernel runs **bit-identically** under both (every kernel-facing value
agrees). The scaffold also keeps `ProvisionalRules2026_27` — **PROVISIONAL**, independently web-verified against the
official "2025-26 and 2026-27 Men's Basketball Rules Changes" PDF (no change to halves, bonus, shot clock, five
fouls or OT):
two 1200 s halves; 30 s shot clock (duration bound); bonus one-and-one at team fouls 7–9 per half, two shots from 10;
fouls reset at the half and carry into OT; five-foul DQ; 300 s OTs opened by a jump ball; alternating-possession
arrow (flips on every use). When `ncaab/rules/` lands, implement the `RulesEngine` protocol as an adapter over it and
delete the provisional class — `tests/test_rules.py::test_rules_swap` proves the kernel takes everything from the
interface.

## v0 simplifications (future controlled tests; matrix classes 4)

Team-level only (no players/rotations); all FT trips terminal (missed final FT not rebounded); non-shooting common
fouls feed only the bonus count; one base state class (no college state effects fitted yet); neutral court — **no
home-court term** until one is fitted from 2026-27 college data (NBA offsets are not borrowed); duration quantiles
PROVISIONAL until fitted from college possession timings.

## How to run

```
cd ncaab/machine/backend
python -m pytest tests -q                       # full suite
python bench/bench.py --out ~/MomentoArchive/ncaab/machine/bench
uvicorn ncaab_machine.api:app --host 127.0.0.1 --port 3111
```
