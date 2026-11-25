# Paper-only cancellation experiment: frozen protocol (registered 2026-11-25T08:53:04Z)

Paper only: nothing is sent to an exchange. Existing forward tests (`PROTOCOL_PRIMARY16.md`, `PROTOCOL_MTO.md`) are
unchanged. Code: `cancel_exp.py`; parameters: `cancel_config.json` (`registered_ns` = 1795596784527405000).

## Population

Games whose first-2H-media-timeout decision receipt is **after registration** (`t_dec > registered_ns`). They must
also be:
- mid-major: neither team ACC, Big East, Big Ten, Big 12, SEC (ESPN conference ids 2, 4, 7, 8, 23);
- `status OK` in the media-timeout panel (`mto_panel.py`, anchor TVTO);
- complete in plays;
- carrying a pregame total.

## Signal (identical in both arms)

- **Strike:** frozen BASELINE model (`frozen_models.json` baseline) P(under). Among strikes with NO bid in
  [0.25, 0.60], the max of P − NO bid − maker fee; trade if ≥ 0.03. One per game.
- **Order:** 100 contracts, NO buy at the NO bid at the decision instant. Expiry 300 s. Size fixed.
- **Fills:** strict trade-through prints. YES-taker prints with YES price > (1 − NO bid), in receipt order, each
  filling min(remaining, print size).

## Arms

- **CONTROL:** rest until filled or expired.
- **CANCEL (primary):** cancel the unfilled quantity once the neighbour measure has moved ≥ 2¢ toward the over since
  posting.
- **Secondary diagnostic:** the same with 1¢.

## Neighbour measure (exact FILLSTUDY definition)

- **Neighbours:** the next lower and the next higher strike among strikes validly quoted at the decision instant
  (both sides, spread ≤ 10¢, age ≤ 60 s).
- **Value at time T:** the latest ticker update ≤ T with both sides present for each neighbour, with **no staleness
  limit**. A neighbour with no update is dropped. With no neighbour, the measure never triggers; such signals are
  counted.
- **Measure** = mean of the available neighbours' (yes bid + yes ask)/2.
- **Move** = 100 × (measure now − measure at posting); positive means toward the over.
- **Detection (primary):** on every neighbour quote receipt. FILLSTUDY's 15-s grid is reported as a reproduction
  diagnostic.

## Race (no avoided-fill credit when ordering is unresolved)

- **Crossing:** receipt time (archive `wall_ns`) and exchange `ts_ms` of the neighbour quote that completes the move.
- **Cancel send** = crossing + 50 ms. **Effective cancel** = send + L.
- **Latency:** no production cancel latency is measured in our logs. Primary **L = 1.0 s**; sensitivity 0.1, 0.25,
  0.5, 2, 5 s.
- **Avoided fill:** a control fill counts as avoided only if it is later than the effective cancel on **both** the
  receipt clock and the exchange clock. Earlier on either clock, or a missing timestamp, means the fill stands.
  Unresolved contracts are reported.
- **Flags per crossing:**
  - both sides of at least one neighbour book repriced toward the over (bid and ask up);
  - spread-widening only (ask up, no bid up).

## Scoring

- **Primary:** paired difference CANCEL − CONTROL in net $ per eligible game. Zero-signal and zero-fill games count
  as 0. Includes maker fees, partial fills, losses avoided and profitable fills forfeited. Game bootstrap 95% CI over
  eligible games.
- **Also reported:**
  - absolute CANCEL-arm $ total, $ per eligible game and ¢ per filled contract;
  - unique games;
  - signals with a crossing, and actionable pre-fill crossings (crossing before at least one control fill);
  - the CANCEL arm excluding its largest winning game;
  - latency sensitivity, optimistic fills, the 1¢ diagnostic and the 15-s grid reproduction.
- **800 contracts:** capacity reported separately, control arm only. It is not a decision input.
- **Displayed depth:** captured prospectively each day for the selected strike and both neighbours. It is the
  top-of-book YES bid and ask size from the archive's raw ticker messages
  (`~/MomentoArchive/ncaab/h2pace/mto/cancel_depth.parquet`). Descriptive only, not a decision input. Full-book depth
  would need the deltas table and is not captured.

## Trigger (scored once; writes `CANCEL_SCORED.lock`)

The first daily run where post-registration baseline signals ≥ **120**, or on/after **2027-01-15** with ≥ **60**.
The daily job only counts signals and captures depth before that; it reads no outcome column.

## Decision rule (set now)

- **Paired P&L improves, but the CANCEL arm is still negative:** keep cancel-on-neighbour-move as an execution
  improvement only.
- **The CANCEL arm itself earns positive net $ per eligible game, with a CI lower bound > 0 over ≥ 120 signals:**
  advance this exact 100-contract policy to the next stage.
- **Otherwise:** no change.
- **800-contract capacity** is judged separately.

**Dev dry-run (mechanics check on Nov 11–23, frozen full-fit baseline, not evidence):** `CANCEL_DEV_DRYRUN.md`.
