# FASTPUCK Goal Shock V1 (NHL): Pinnacle-led maker NO entries on Kalshi

Everything runs locally on the Mac. SHADOW simulation is the default; Kalshi DEMO orders need an explicit switch; production is unreachable from the binary
(the demo host is a constant; there is no production order code). $10 maximum per position.

## Where things are
| Piece | Location |
|---|---|
| Rust engine (existing `nhl-h2`, reused and extended) | `divergence/nhl-h2/src/` : `fees.rs` (fee model, fee-aware cap), `policy.rs` (post-only enforcement, quote policies A/B/C, passive exit policies, net P&L), `rules.rs` (detector, mapping, divergence, entry, cancels, state), `main.rs` (feeds, demo client, shadow fills, ledger, reconcile, stages) |
| Pinnacle ingestion (existing) | `divergence/backend/divergence/ingest.py`, launchd `com.momento.divergence.nhl.ingest`; writes `board.json` right after each poll (live every 0.5 s) |
| Local terminal | `http://127.0.0.1:3902` (`divergence/nhl/`): games, Pinnacle shock, divergence, execution, latency, P&L, timeline + replay of any recorded game |
| Study / replay tables | `analyze.py` -> `out/*.csv`, `out/manifest.json` (ignored by git) |
| Protocol | `hypothesis_and_protocol.md`; findings `executive_report.md` |

## Launch
```bash
divergence/deploy/launchd/nhl.sh            # builds, installs ingestor + engine as launchd agents (engine starts with demo orders ON; edit the plist env to remove NHL_DEMO_ORDERS for pure shadow)
divergence/bin/divergence-nhl start         # terminal :3902
touch ~/MomentoArchive/divergence/nhl/DISARM  # kill switch: no new orders (rm to re-arm)
research/fastpuck_goal_shock_v1/run_all.sh  # all tests, then the study over what has been recorded
```
Frozen parameters per experiment are environment variables (see the header of `main.rs` and `deploy/launchd/nhl.sh`): `NHL_SHOCK_PP` (0.03/0.05/0.07), `NHL_MIN_DIV`,
`NHL_NET_EDGE_C`, `NHL_BUFFER_C`, `NHL_MAKER_FEE_RATE`, `NHL_QUOTE_POLICY` (A/B/C), `NHL_EXIT_POLICY`, `NHL_EXEC_LATENCY_MS`. Change them only by starting a new experiment.

> **V1.1 update:** engine now SHADOW-only by default (demo orders off), Pinnacle SSE moneyline drops feed the strategy, optional Kalshi WebSocket book (`NHL_WS_ENV`), tick-level `replay`, lifecycle state machine, candidates drill-down. See `engineering_readiness_v1_1.md` (tested vs untested) and run `run_all.sh`.

## State machine (per game, persisted in `bot/state.json`, journaled as STAGE rows)
WATCHING -> PINNACLE_SHOCK -> DIVERGENCE_CONFIRMED -> POST_ONLY_ENTRY -> WAITING_FOR_FILL -> POSITION_OPEN (PARTIAL) -> PASSIVE_EXIT -> SETTLED_CLOSED,
plus REJECTED, CANCELED, ACK_UNCERTAIN (no retry; `reconcile` adopts the order by client id within 30 s or gives up and logs). On start the engine reconciles resting demo
orders with its state and cancels (with a journal row) orphans carrying its `nhl-g` prefix.

## Safety and kill switches
Demo host hard-coded; shadow default; DISARM file; Pinnacle record older than 5 s blocks entries and older than 10 s cancels; production Kalshi book older than 10 s cancels;
fresh book re-fetched at decision time (fetch failure = no trade); one entry per game, persisted before sending; $10 cap (`NHL_BOT_USD` is clamped to 10); post-only +
strictly-below-the-NO-ask enforced in `policy::passive_ok` (never silently becomes a taker); keys read from `~/.kalshi/demo-nhl.*` (mode 600), never in the repo.
