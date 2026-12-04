# Default pairing table (declared to the registry by each `lN/register.py` via `reg.allow_pairing`)

Source of truth: `lcommon.matrix.PAIRS_WITH` (declared) + `lcommon.matrix.default_pairing_table()` (status, from `replay_results.json`). Mechanics evidence only, all EXPERIMENTAL.

| cell | status | basis |
|---|---|---|
| M1xL1, L2, L3, L4, L5, L7, L8 | VALIDATED_MECHANICS | 400/400 decisions served on 40 real EVAL games, all within the 105 s deadline, PIT test passes |
| M1xL6 | DEGRADED | served 342/400 (58 lineup-unknown), lineup coefficient unfitted |
| M2xL2, M3xL3, M4xL4 | CONTRACT_COMPATIBLE | declared (NBA default diagonal); the M's forecast carries margin/total, but no replay with that M yet |
| every other M1-M4 x L cell | not declared (CONTRACT_COMPATIBLE) | compatible contract, no evidence: not active in the registry |
| M2-M4 x L1 | NOT_RUNNABLE | L1 needs the M1 kernel inputs |
| M5-M8 x any L | NOT_RUNNABLE | no registered model |

`registry.discover()` loads l1..l8 with no load_errors (checked 2026-12-03: live = L1..L8, active pairings M1xL1..L8, M2xL2, M3xL3, M4xL4).
Decision point: activating more cells costs compute per game per trigger (L1/L2/L7 simulate 0.1-0.9 s), not correctness; the held-back cells need a replay with that M first.
