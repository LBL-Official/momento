# 1. Statistical Intelligence Overview

STRYKE's feature engine turns the reconstructed play-by-play store into conditional, exposure-normalized, uncertainty-aware measurements of how NBA players and lineups behave. It answers, for any player and any point in time:

- **how often** meaningful offensive events happen (attempts, foul trips, turnovers, rebounds) per eligible exposure;
- **under which conditions** (lineup, teammate on/off, opponent, period, score margin, possession origin, stint age, home/away);
- **how the player's behaviour changes** with teammates, workload, and time;
- **whether the player converts above or below expectation** relative to comparable opportunities;
- **how confidently** each estimate is known (intervals, effective sample size, quality flags);
- **whether a tendency is stable, changing or statistically unusual** (stability indices, drift, change-points, surprise);
- **whether a feature adds predictive value** beyond simpler alternatives (chronological validation with baselines).

## Design principles

1. **Five representations, never interchanged.** Clock-normalized (per eligible on-court offensive minute), possession-normalized (per 100 eligible team possessions), opportunity-normalized (events / exact eligible opportunities), context-adjusted (actual − model expectation) and recency-weighted (exposure-decayed with shrinkage). Each statistic names its numerator and denominator.
2. **Exact eligible exposure.** Offensive exposure is the game-clock time of the team's possessions while the player is on court, rebuilt from possessions and lineup segments. Stoppages create no exposure. Offensive-rebound continuations are never new possessions.
3. **Shrinkage everywhere.** Beta-binomial for shares, gamma–Poisson for rates, Dirichlet for distributions, normal–normal for means, P-splines with a league prior for curves, ridge with strong partial pooling for lineup interactions. Prior strengths are estimated from population dispersion where possible, never chosen to flatter a player.
4. **Point-in-time by construction.** Every frame is built under a `Scope` (season, competition, as-of cutoff, knowledge mode). Model-based expectations come from a bundle trained before the cutoff or are unavailable (never fabricated). No mode is certified zero-leakage.
5. **Observational, not causal.** On/off differences, lineup interactions and stint effects are conditional associations with uncertainty; the interface and the registry say so.
6. **Validated before trusted.** Every family has a chronological validation task with a simple baseline; discovered interactions must pass FDR control and a held-out predictive gain before they are called retained.
7. **One source of truth.** The feature registry (`features/registry.py`) drives the API, the UI info-icons, the methodology page and this documentation.

## System map

| Layer | Module | Role |
|---|---|---|
| Frames | `features/frames.py` | point-in-time possession / shot / stint / team / league frames with origin, stint age, context |
| Estimators | `features/stats.py` | shrinkage, divergences, bootstrap, decay integrals, P-splines, BOCPD, segmentation, BH |
| Families A–D | `features/usage.py`, `shots.py`, `possession.py`, `lineups.py` | the 24 features |
| Temporal | `features/temporal.py` | multiscale decayed rates, change-points |
| Discovery | `features/discovery.py` | interaction screening, archetypes, lineup archetypes, sequence mining |
| Validation | `features/validation.py` | mandatory chronological tasks |
| Store | `features/store.py` | as-of feature records, validation results, discovered features, payload cache |
| Orchestration | `features/service.py` | full player payload, persistence |
| Contract | `features/contract.py` + `/api/machine/v2/*` | MACHINE-facing typed access |
| API | `api/features.py` | `/api/features/*` |
| UI | `frontend/src/components/advanced/` | Player → Advanced Stats (nine tabs) |

MACHINE (the future simulation consumer) is **not** implemented here; only the backend contract it will read.
