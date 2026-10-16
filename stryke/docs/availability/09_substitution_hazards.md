# 9. Substitution Hazard Modeling

Discrete-time (30 s) hazards estimated on Q2 segments of training games with beta-binomial shrinkage toward the pooled hazard:

- exit hazard `h_exit(stint age bin, fouls ≥ 3, |margin| ≥ 16)`;
- entry hazard `h_entry(rest bin, role rank ≤ 8)`.

Simulation: draw the opening five from the joint sampler; at each bin players exit with their hazard; the lineup is refilled to exactly five from available bench players (unavailable never enter; players who just exited are discouraged for one minute) with probability ∝ entry hazard; minutes, exits, lineup occupancy and halftime presence are accumulated over 400 paths. Substitutions therefore happen at bin boundaries (a proxy for eligible stoppages), never six or seven players share the floor, and minutes respect the clock by construction.
