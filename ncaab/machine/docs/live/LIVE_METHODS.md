# NCAAB live (in-game update) methods L1-L8

Status 2026-12-03: **EXPERIMENTAL / research only**. Submits nothing, touches no bot, no NBA package, nothing is deployed (hz-1 untouched, no service
installed). Code: `ncaab/machine/{lcommon,l1..l8,ldirect}/`, tests `ncaab/machine/live_tests/` (64 pass), evidence in this folder.

## What exists

| piece | where | role |
|---|---|---|
| shared core | `lcommon/` | `LiveState`, ESPN-college PBP -> state (`events.py`), frozen PIT snapshots (`snapshot.py`), deadline logic (`deadline.py`), Bayesian latent updating (`latent.py`), availability / DQ (`avail.py`, `playertable.py`), providers (`providers.py`), registry adapter (`adapter.py`), pairing matrix (`matrix.py`), replay + analysis |
| L1 | `l1/` | MACHINE live baseline continuation: the M1 kernel (`ncaab_machine.engine.simulate`, NCAA rules) continued from the live state, with Bayesian efficiency / pace tilt |
| L2 | `l2/` | continuous-time competing-risks: renewal clock + competing possession outcomes, latent drawn per path |
| L3 | `l3/` | Bayesian latent efficiency / pace filter: Kalman over the possession sequence, Gaussian continuation |
| L4 | `l4/` | absorbing chain with exact terminal-value DP (FFT convolution), latent marginalised on a Gauss-Hermite grid |
| L5 | `l5/` | market-observation filter: precision-weighted fusion of a supporting method's margin and timestamped Kalshi quotes |
| L6 | `l6/` | lineup-aware: on-court five, expected rotation, DQ / foul trouble (unfitted beta: always DEGRADED) |
| L7 | `l7/` | particle filter (256 particles, two latent regimes) + 8 continuation paths each |
| L8 | `l8/` | learned score-state win probability (logistic, DEV-fitted) + separately registered Platt overlay; analytic prior variant |

The numbering follows the NBA V1 spec (MACHINE_V1_Reconciled sections 11-18): L1 stoppage-based possession simulation + Bayesian updating, L2
continuous-time competing risks, L3 latent efficiency / pace filter, L4 absorbing semi-Markov + DP, L5 market-observation filter, L6 player- and
lineup-aware, L7 particle filter with regimes, L8 learned state value + calibration overlays. These are NEW implementations for college rules
(numpy only, no NBA module imported); the NBA code was read as the definition, not copied.

## College adaptations (not NBA literals)

* **Halves**: period 1 and 2 are 1200 s halves, 3+ are 300 s overtimes (`state.py`); no quarter marks anywhere. L1 takes its rules from
  `ncaab_machine.rules` (two halves, one-and-one at team fouls 7-9 / two shots from 10, fouls reset at the half and carry into OT, the alternating
  possession arrow, five-foul DQ). The state carries the **arrow** (tip loser holds it, flipped by each later held ball) and passes it to the kernel.
* **Media timeouts are the decision triggers**: every `OfficialTVTimeOut` of the ESPN college PBP (the 16 / 12 / 8 / 4 minute marks of each half), plus the
  tip and halftime. Each trigger freezes a snapshot at the trigger event's receipt time and must produce a forecast inside the compute deadline
  (105 s, CLOUD_OPS) -- a TV timeout lasts about 2 minutes, a halftime far longer. `deadline.Budget` caps simulation size by time left and reports
  `on_time` / `usable_in_stoppage`; the adapter drops a late forecast (it is recorded as `late`, never published after play resumed).
* **Overtime**: 5-minute periods; a regulation tie enters the OT chain (L1 natively, L2/L4/L7 by the same renewal clock, L3 and L6 Gaussian, L8 declares overtime in
  progress unsupported and a regulation tie 0.5 flagged OT_ENTRY).
* **Fouls / DQ / ejections as live state**: team fouls per half and bonus state (L1 kernel, L8 feature), personal fouls per athlete, `dq` = athletes with five
  fouls (cannot return), foul trouble (4+ on court) reported by L6. A DQ'd player with a known value removes his value for the rest of the game
  (`avail.margin_shift`); without a value the forecast says `DQ_UNVALUED` and does not guess.
* **Injuries built in**: `AvailItem` rows (status, p_out, value) enter every margin-based method as a shift of the remaining margin; **absence of a report is not
  availability** (`AVAILABILITY_UNREPORTED`). Value per player = `BETA_BOX x (game score / 40 above replacement) x minutes share` from prior 2026-27 games
  (`playertable.py`, PIT): **PROVISIONAL, UNFITTED** (flag `INJURY_VALUE_PROVISIONAL`). The team-level M1 kernel has no players, so for L1 injuries act only
  through the efficiency tilt.

## Contract with the M models and the registry

`lcommon.interface`: a method sees only a `FrozenSnapshot` (state, `PregameContract`, availability items, market quotes, constants id, sha256). The contract needs
`margin_mu` + `total_mu` (+ optional sds, pace); L1 additionally needs the M1 kernel inputs (`contract.engine`); L8 state-only needs nothing. `lcommon.adapter.WrappedAdapter`
implements `ncaab_machine.registry.LiveAdapter` (`start` from the paired model's last pre-tip Forecast, `update` per Observation, forecast stamped with the
observation's receipt time, only at triggers); `lN/register.py` is discovered by `registry.discover()`.
Declared pairings (`lcommon.matrix.PAIRS_WITH`): M1xL1..L8 and the NBA-default diagonal M2xL2, M3xL3, M4xL4. Every other cell is derived from facts (`matrix.build`).

## Point in time

* The state at a decision is a function of the events with `receipt_ns <= decision` only (mutation test: later events deleted / rewritten / appended change
  nothing, on synthetic AND on a real game at every trigger, state and forecast bit-identical).
* `freeze()` refuses any state, quote or availability item received after the decision, and a pregame contract whose cutoff is later.
* **Receipt time is reconstructed** in the archive (ESPN's own wallclock + 60 s, `pit_basis=reconstructed`); a recorded `receipt_ns` on a row wins. A live poller
  with real receipt stamps is a supervisor blocker (see below). Kalshi quotes carry the collector's own wall clock.
* Fit partitions (declared before any result): **DEV = 2026-27 games <= 2026-11-17** (league constants, drift, L8 model; L8 overlay on DEV after 2026-11-10),
  **EVAL = >= 2026-11-18** (replay only, never fitted on). The same cut the model sibling fixed for V1. No 2025-26 or earlier data is used anywhere.


## Status update (2026-12-03, end of session)
* **All 64 M x L cells** are declared to the registry (`matrix.PAIRS_WITH`) and replayed: 64/64 VALIDATED_MECHANICS on 40 real games per model, 28,888/28,888 decisions, 0 exceptions, 0 late, slowest decision 2.3 s. Mechanics only, not skill: `REPLAY_MATRIX.md` / `.json` (caveats per cell: L6 29-34 % self-declared degraded, L7 17 % prior-only, L5 market-informed 17 %, derived total/pace for M2-M8).
* **Any M feeds any L**: `adapter.contract_from_forecast` (margin / total / pace from the Forecast, `extras.pace`, `extras.live_prior`), gaps derived from team form (`derive.py`, recorded). **L1 for M2-M8** runs on a league-average kernel moment-matched to the M's moments (`kernel.py`).
* **L6**: on-court five from the feed prefix (96 % of non-tip decisions complete), lineup coefficient fitted on DEV (beta 0.23, CI 0.10-0.36); labelled fallbacks for unknown slots and for teams without a player table.
* **NCAAB-only** audit and parameter provenance: `../NCAAB_VS_NBA.md`; test `live_tests/test_no_nba.py`; every forecast carries `training_data`.
* **Direct remaining-score model, settlement ladder, first-2H-timeout forecast**: `DIRECT_AND_LADDER.md`. The ladder accepts any simulator's paths (`ladder.paths_from_arrays`, `paths_from_sim`; a path tied after the last overtime is rejected).
* **Decision chain** (hash-chained, insert-only, 90 s / play-resume deadline, missed-opportunity rows): `lcommon/chain.py`.
* Poller design: `LIVE_POLLER_SPEC.md` (code superseded by the exec-live session, which owns the poller).
* Open: persistence priors into the direct model, latent posterior into the simulator's Tilt, chain run on replay games (workers launched; results will land as `DIRECT_PERSISTENCE.md`, `SIM_LADDER_COMPARISON.md`, `CHAIN_REPLAY_2026-12-03.md`).
