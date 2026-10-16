# 8. Possession and Efficiency Intelligence

## Second-Chance Expected Value (SCEV)
Points scored **after** an offensive rebound within the same possession (running-score delta from the rebound event to the possession end), by rebounder / miss zone / margin band, shrunk toward the league continuation mean (κ = 40). Also: remaining possession time, putback rate, next-shot zone mix, share of second continuations. Continuations are never new possessions.

## Offensive Rebound Recovery Probability (ORRP)
Team: live OREB / live rebounds, with team rebounds and dead-ball / unrecorded outcomes split out, beta-binomial shrunk (prior 0.23, κ = 60). Reboundable misses = missed FG + missed final free throws (technical / flagrant excluded). Player: credited OREB per reboundable team miss while on court and share of team live OREB — credited rebounds, because PBP does not observe rebound chances.

## Foul-Generation Intensity (FGI)
Trips (reconstructed free-throw sequences; technical / flagrant separated) per eligible offensive minute (gamma–Poisson, κ = 30 min) and per 100 possessions; attempts per trip; and-one rate per FGM; shrunk FT% and expected FT points; trips drawn in the bonus (defence had ≥ 4 team fouls earlier in the period, reconstructed from foul events); team trips on court and unassigned team trips.

## Turnover Severity Mix (TSM)
Observed turnover types (live steal, bad pass, lost ball, traveling, offensive foul, out of bounds, shot clock, other dead) as a Dirichlet-smoothed distribution; severity = league mean opponent points on the **next** possession by type (shrunk toward the overall mean, κ = 100), computed from possessions in scope (before the cutoff); expected opponent points per turnover = Σ P(type)·severity. A modelled consequence, not a causal effect.

## Possession-Origin Efficiency (POE)
PPP, duration, FGA / TOV / OREB / trip rates and three-point share by origin (period start, after made FG, defensive rebound, live-ball turnover, dead-ball turnover, after free throws), shrunk toward the league PPP for the origin (κ = 60); for a player also his attempt share and points per possession by origin.

## Tempo-Adjusted Creation Rate (TACR)
`xV_i = Σ xPTS_j (quality) + expected FT points`; per 100 eligible possessions and per eligible offensive minute; actual − expected; team points per 100 while on court and the player's share. Player-attributed events only; team-attributed endings are counted separately.
