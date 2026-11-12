# First-slate exploratory measurements (2026-11-11 evening, 6 NHL games, 17 single-goal events)

Scripts here are read-only over `~/MomentoArchive/divergence/nhl` and were run ONCE after the slate; nothing was tuned on the outputs. Kalshi is the 1 Hz public REST book (the production
WebSocket was enabled only after the games), Pinnacle is the 0.5 s REST board plus SSE drops, all on our local receipt clock. **There were no underdog 1->2 goals (the target event) and no trades.**
These are non-target goals used only to measure who reacts first; they are exploratory, n is small, and they do not test profitability.

| Measurement (non-target goals) | Result |
|---|---|
| Kalshi vs ESPN (`goals_leadlag.py`) | Kalshi's price moved a median **32 s before ESPN** showed the goal (n=14; range -47..+85 s): ESPN cannot be a trigger |
| Pinnacle's live **score** vs ESPN / Kalshi | appears in every live SSE frame but only when a drop fires; first frame with the new score came ~9 s after ESPN on median (upper bound), ~39 s after the Kalshi move: not a fast game-state source |
| Pinnacle **price** vs Kalshi (`unbiased.py`) | of 12 goals with a clear Kalshi jump (>= 5c), Pinnacle's repriced line (>= 3pp) came a median **34 s AFTER** Kalshi (7 of 11 responses 32-57 s after; the 4 negative values are 42-59 s early and look like unrelated Pinnacle moves in the search window; none was within seconds before Kalshi). Three printed examples (`shape.py`) show Kalshi stepping +12c while Pinnacle's fair stays unchanged for ~30 s. **No support for "Pinnacle's price moves first"** |
| Pinnacle market **suspension** vs Kalshi (`suspend2.py`) | Pinnacle's full-game moneyline closed / disappeared before **11 of 13** Kalshi >= 5c repricings, the latest onset leading by a median **18.9 s** (range 5.5-34.2 s). But there were 30 suspension onsets for 17 goals: only **37% (11/30)** were followed by a >= 5c Kalshi move within 60 s (penalties, reviews, stoppages also suspend). The suspension carries no direction (which team scored) |
| Feed freshness | SSE frame receipt vs the provider's `alerted_ms`: median 193 ms, p90 421 ms; `FEED_COMPARE` (n=5): the SSE moneyline drop showed a move a median 7.4 s AFTER the 0.5 s REST board did: SSE is not faster than REST here |
| Target event coverage | 0 underdog 1->2 goals, 142 Pinnacle shocks >= 3pp (61 on the underdog side), 0 passed the window/state gates -> 0 candidates, 0 shadow orders, empty ledger |

Interpretation (not a result): the original premise (a price-discovery lead in Pinnacle's *quoted price*) is not visible in these 12 goals; Kalshi reprices first and Pinnacle re-quotes ~30 s later. The only early signal found is Pinnacle's *suspension*, which is early but non-directional and only 37% precise,
so it cannot by itself justify a one-sided NO bid. The engine now records `SUSPEND_ONSET / SUSPEND_REOPEN / SUSPEND_RESOLVED` (Kalshi follow-through on both teams, 5c, 120 s window) so the next slates measure this properly, together with the production WebSocket book (no longer limited to 1 Hz).
Caveats: 17 goals from 6 games; Kalshi timing is 1 s granular for this slate; the 5c / 3pp thresholds and +-60..180 s windows were chosen before looking but are arbitrary; a single evening cannot separate luck from a stable effect.
