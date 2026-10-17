# Multiscale Prediction Evaluation

## Targets (labels 1.1, `multiscale`)

For elapsed-game-clock windows of 15, 30, 60, 120 and 180 seconds: points, field-goal attempts, turnovers and personal fouls per team, possession starts per team, and the cumulative home margin change at each window end; plus cumulative points at every minute mark. Exact event times are the source; the windows are evaluation targets, not the basketball mechanism.

## Pointwise vs simultaneous

- **Pointwise interval**: covers the value at one time point with the stated probability.
- **Simultaneous band**: covers the whole future path.

`readiness/inq2.py` evaluates the frozen Q2 12:00 M5 forecast scaled to each minute (`N(μ·t, σ·√t)`): per-minute 80% coverage, the share of games whose whole 12-minute path stays inside those pointwise bands (necessarily below 80%), and a single multiplier `k` calibrated on earlier seasons so the whole-path coverage is 80%, scored on the test seasons. A collection of pointwise 80% intervals is never presented as an 80% path guarantee.
