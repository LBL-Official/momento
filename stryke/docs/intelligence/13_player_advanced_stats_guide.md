# 13. Player Advanced Stats — User Guide

Open any player → **Advanced Stats**. The page computes the full feature payload for the player under the current scope (season / competition / cutoff / last-n from the top toolbar) and the context filters in the control bar. The first load of a player takes 10–30 s (24 features with bootstrap intervals); later loads are cached (six hours, invalidated by code or data changes).

## Global controls
Opponent · home/away · period (incl. halves and OT) · score margin band · possession origin · teammate on / teammate off · stint age (first 4 / 8 minutes, after 6 / 8) · last 3 / 10 / 25 games · **estimate** (shrunk vs raw) · **context** (adjusted vs unadjusted where both exist) · **minimum sample** (hide low-quality rows) · **compare** (a teammate; headline cards and the Efficiency table show both) · **export JSON / shots CSV**. Filters drive the backend: context-aware features are recomputed on the server. When a combination is unsupported the section shows an *insufficient data* state with the reason.

The point-in-time cutoff lives in the top toolbar ("set point-in-time cutoff"); every feature then uses only games before it and a bundle trained before it.

## Tabs
1. **Advanced Overview** — headline cards (intensity, CSS, credited endings, xSV, CSMR, SSS, RSI, USS, drift, FGI, ORRP, teammate interaction) with sample, interval and quality; shot share by origin; multi-horizon intensity; per-game share with change-points.
2. **Usage Lab** — usage and share timelines, recency-weighted vs baseline for the last game, usage–efficiency curve with band and support, teammate redistribution matrix (click a teammate; filter the page to "teammate off"), interaction network, ending-event distribution, surprise and stability, five-man concentration.
3. **Shot Lab** — shot chart (shots / density / expected value / making residual layers), per-shot evidence and provenance on click, zone and family distributions, quality vs conversion by zone, distance and angle densities, drift table, selection surplus by zone; family filter.
4. **Efficiency Lab** — expected vs actual points per shot, residual, foul generation, second-chance value, rebound efficiency, tempo-adjusted creation, turnover severity, possession-origin table, comparison.
5. **Lineup & Teammates** — most frequent fives with entropies and coverage, lineup interaction effects with intervals, team pairwise matrix, teammate shot-mix influence (filter to "teammate on"), adjusted vs raw on/off.
6. **Temporal & Stints** — game selector, event selector, half-life toggles (1–12 min), decayed intensity vs season baseline with BOCPD alerts, plain windows and stints, across-game horizons with z, stint-age table and curve, post-substitution windows.
7. **Distributions & Archetypes** — event-type and origin distributions, learned archetype with confidence and similar players, stability over time.
8. **Research & Diagnostics** — feature definitions / estimators / versions, conditional performance surprise with BH flags, interaction discovery table, season validation results, bundle calibration.
9. **Data Provenance** — sources, eligible games and availability cutoff, knowledge mode, model artefact lineage, historical coverage, provenance class per feature.

## Info icons
Every non-trivial statistic has an **i** icon: name, abbreviation, definition, equation, numerator, denominator, unit, contexts, sources, sample, uncertainty, limitations, model version, historical availability, implementation — all read from the central registry.
