# Known Limitations and Blockers

## Blockers for MACHINE (must be resolved or accepted)

1. **No live archive yet** — the 2026-27 regular season starts 2026-10-20; no game has been archived with receipt times, so Tier A parity and live latency are unexercised (functionally implemented, verified on synthetic streams only).
2. **No dynamic final-game win-probability model** — halftime-to-final win probability is a prerequisite for MACHINE's probability-path outputs and is reported as absent, not fabricated.
3. **M6 / M7 features exist only on acceptance games** — rotation-forecast and advanced inputs are computed per game (seconds each); the full-population benchmark is M1–M5.

## Documented limitations

- No replay mode is certified zero-leakage (event wallclocks, not publication logs; 45 s latency assumption; no correction times).
- ESPN seasons 2015-19: integer box minutes, FGM gaps, synthetic ids outside the cross-reference, no NBA area labels; reconstructed tier only; no injury-report coverage (Tier C).
- Rotation models: in-season only before 2025-26 (no cross-season prior); sparse middle reliability buckets; hazards are 30 s discrete.
- Turnover likelihood: no model beats the league rate materially (reported).
- Possession duration: the bundle serves quantiles by outcome; a distributional duration score and an OREB-conditional duration model are future work (dependence check shows the association).
- Usage vs lineup: within-game excess share variance across lineups is not positive at n ≥ 6 shots per lineup; the conditional usage model still beats the player-only model by a small, significant margin on the shooter task.
- Q2 totals: Q1 evidence improves margins significantly, totals not significantly.
- Possession entitlement at Q2 12:00 is inferred from the opening jump ball (p = 0.9), not read from the feed.
- Feature engine quality/eligibility: Phase III features filter by `Scope`, not by `game_quality`; quarantined games can still enter descriptive player features.
- Player-level assimilation covers shot share only (not minutes or efficiency); team-level assimilation needs the in-process fitted prior (acceptance / API job), so the API context returns the evidence vector and player views without the team posterior unless a model is supplied.
- Starting-lineup announcements come from the news feed without receipt-time archiving (PARTIAL in the live audit).
- The acceptance experiment samples games per season (uniform over the calendar), not every game, because rotation forecasts + bundle inference cost seconds per game.

## Not done by design

Monte Carlo path loop, first-passage / TP-SL optimisation, trade recommendations, Kalshi order logic.

## Pre-MACHINE update

- Shot-clock state in the event kernel is a proxy (seconds since the offence gained the ball); play-by-play has no shot clock.
- The 45 s historical latency is an assumption with sensitivity analysis; measured live latency requires the 2026-27 receipt archive.
- Cutoff bundles fitted before the quarantine repair keep their training games; the share now quarantined is reported per bundle; future fits exclude them.
- Optional NBA Stats tracking / hustle endpoints are recorded by the probe; the core system never depends on them.
- Market / trading readiness (category C) is outside STRYKE by design.
- The event kernel fails its anomaly and timing-calibration checks on 2019-20 and 2020-21 (older ESPN-sourced conventions in training or test data). Its gates are evaluated on the liveData deployment regime (2021-22 onward), a refinement disclosed in page 32.
