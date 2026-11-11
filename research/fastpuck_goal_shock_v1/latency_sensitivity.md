# Latency sensitivity (design, to be filled from the recordings)
Clocks: Pinnacle receipt `rt` (ingestor, local), ESPN first-seen poll (local), Kalshi tape row (local, 1 s), order send/ack (local, journaled as `signal_to_send_ms`, `ack_ms`).
Sensitivity runs (offline, same events): shadow fill latency 0.1/0.3/1/3 s via `NHL_EXEC_LATENCY_MS`; entry after the shock at +0/+1/+2/+5/+10 s using the tape; threshold 3/5/7 pp via `ge3/ge5/ge7`.
Reported per setting: share of candidates that pass the gate, median divergence at action time, simulated fill rate, net P&L per policy. Settings are fixed before the prospective sample, not tuned on it.
