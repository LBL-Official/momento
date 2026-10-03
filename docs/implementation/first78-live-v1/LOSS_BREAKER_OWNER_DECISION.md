# Portfolio loss circuit breaker — owner decision packet

Status: mechanism implemented and tested; **no threshold values are set**. With all three limits
unset the breaker is inert and the Control Room reports `THRESHOLDS_UNRESOLVED`.
`FULL_CAPITAL_READY` stays FAIL until the owner supplies values.

## What it does
- Affects NEW ENTRIES ONLY. Open positions, hedges, exits and the emergency ladder are always managed.
- Latched: an improving mark never re-arms it. Survives restart (state is WAL-replayed / serde-stable).
- Session limits clear automatically when the next 04:00 America/Los_Angeles session starts (DST-aware).
  They cannot be reset mid-session. A deposit (higher equity/cash) does not erase a session loss.
- Epoch drawdown (peak-to-trough of realized P&L inside the frozen sizing epoch) latches until the owner
  issues `BreakerReset{scope:"EPOCH"}` (which rebases the peak) or a new epoch starts.
- Open positions are marked conservatively: pairs at 100c, residual at fresh depth net of fees, else 0
  (never a midpoint). Positions with no fresh depth are counted as `unmarked_positions`.

## Decision needed (basis points of frozen epoch equity)
| Limit | Policy field | Meaning |
|---|---|---|
| Session realized loss | `loss.max_session_realized_loss_bps` | stop new entries once realized session loss reaches this |
| Session total loss (realized + conservative open) | `loss.max_session_total_loss_bps` | same, including open marks |
| Epoch drawdown | `loss.max_epoch_drawdown_bps` | peak-to-trough realized drawdown in the epoch |

Setting any of them changes the policy hash and therefore requires a re-authorization of the new binary.
No values have been invented here.
