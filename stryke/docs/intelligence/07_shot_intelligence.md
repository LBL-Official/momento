# 7. Shot Intelligence

## Expected Shot Value (xSV)
Two specifications, both evaluated from a bundle trained before the Scope cutoff:

- **Shot quality** — the league zone/geometry/mechanics surface (the make model's shooter-agnostic β surface: distance splines, angle, zone-11, shot family, two/three) plus a small logistic layer on **defence and game state only** (defensive lineup indices from the bundle's expanding-window defence model; period/clock/margin features). Fitted by ridge-IRLS on the bundle's training shots and cached per bundle (`quality.json`). No shooter identity, no shooter-talent proxies, no teammate usage.
- **Player conversion** — the bundle's full make model (league surface + empirical-Bayes player offsets + 27 context slopes).

`xPTS_j = v_j · P(make_j)`. Excluded inputs: `shotResult`, made-only assist labels, anything after the attempt. Evaluation: log loss, Brier, calibration on chronological holdouts (`docs/ACCEPTANCE_REPORT.md`; the quality layer reports its training log loss against the bare surface).

## Contextual Shot-Making Residual (CSMR)
`Σ (PTS_j − xPTS_j^quality) / FGA_i`, total and per attempt, normal–normal shrinkage toward 0 (κ = 150 attempts), game-bootstrap interval, by zone. Expectations never come from the same shots' outcomes.

## Shot-Diet Distribution (SDD)
Dirichlet-smoothed shares over six zones and eleven display zones, nine shot families (dunk, putback, layup, floater, hook, step-back, pull-up, turnaround, jump), two/three, 1-ft distance and 10° angle histograms, assisted share of **makes** (labelled made-only; never a quality input), putback / post-OREB / transition-proxy shares, possession-origin mix. Raw coordinates are preserved on every shot.

## Shot-Diet Drift
`JSD(P, Q)` with `M = (P+Q)/2` on smoothed distributions for zones, families, 2/3, distance bands and (optionally) lineup-conditioned selection; permutation p-value by shuffling game labels; the largest shifting category is named.

## Shot Geometry Preference (SGP)
Gaussian-kernel densities over distance (bw 1.5 ft) and angle (bw 10°), left/right index, corner-vs-wing share, rim and perimeter shares, and a smoothed 1-ft 2-D court density with makes. Geometry only: no contest or defender information.

## Shot Selection Surplus (SSS)
`mean(xPTS_i^quality) − Σ_c w_c · xPTS_league(c)` where strata *c* = possession origin × period half × score-margin band and *w_c* the player's exposure shares; by-zone mix differences; bootstrap interval. The surplus belongs to the attempts the player took, not to the player causing them.
