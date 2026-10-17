# Continuous Q2 State Updating

`stryke/q2/state.py` builds the point-in-time state at any legitimate Q2 cutoff — not only Q2 12:00 — from events of periods 1–2 whose feed wallclock + latency ≤ the decision time (`GET /api/q2/state/{gid}?clock_s=480&latency_s=45`).

- **Game-clock cutoff** (e.g. Q2 8:00): the decision time is when the clock passed that point, inferred from the first later event's wallclock minus the game time since the crossing (bounded by the previous event's wallclock). At zero latency the first post-cutoff event is never admitted.
- **Latency**: events not yet visible are withheld and counted (`n_withheld_before_cutoff`, `stale_by_s`); the state never back-dates them.
- **State**: score, clock, possession, both fives, player fouls, Q2 team fouls and bonus, player minutes so far.

Event time ≠ receipt time: historically only the feed wallclock exists, so the 45 s latency is an assumption. `readiness/inq2.py` reports, for latencies 0–90 s, how often the score or lineups differ from the zero-latency state, and evaluates remaining-quarter forecasts at Q2 10:00, 8:00, 6:00, 4:00, 2:00 and 0:30 (scaled frozen M5 + observed so far vs observed so far + league rate), asserting that no state admits a post-cutoff event. Models are never trained on the rest of the same game.
