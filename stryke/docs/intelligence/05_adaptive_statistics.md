# 5. Adaptive Time and Opportunity Statistics

## Exposure

For player *i*, eligible offensive exposure is the game-clock time of the team's possessions while *i* is on court (`possessions.off_lineup` contains *i*). Team possessions on court and team FGA on court are the possession- and opportunity-denominators. Clock stoppages add nothing.

## Five representations

| Representation | Form | Example |
|---|---|---|
| clock-normalized | events / eligible offensive minutes | FGA per offensive minute |
| possession-normalized | 100 · events / team possessions on court | FGA per 100 |
| opportunity-normalized | events / exact eligible opportunities | CSS = player FGA / team FGA on court |
| context-adjusted | actual − model expectation | CSMR, SSS, CPS |
| recency-weighted | Σ w(t−t_j)·event_j / ∫ w(t−u)·I(u) du | λ̂(t) at half-lives 1–12 min, 3–10 games |

## Conditional event intensities

`λ_{i,k}(s) = lim P(E_{i,k} in [t, t+Δt) | S_t = s) / Δt`, estimated as counts over eligible exposure within strata of *s* and shrunk with a gamma–Poisson prior whose strength (in exposure units) is estimated from the population's between-subject dispersion in excess of Poisson noise (`stats.prior_exposure_from_population`). Rates are reported raw, shrunk, with a 90% interval, and as a coherent per-possession distribution (FGA / trip / turnover / other player's ending / team-attributed ending) that sums to one.

## Recency weighting

`w(t, t_j) = 2^{−(t−t_j)/h}`; the denominator is the closed-form decayed integral over eligible intervals (`stats.decayed_exposure`). Effective sample size `ESS = (Σw)² / Σw²` accompanies every decayed estimate. Half-lives are **compared by predictive performance**, not assumed: `validation.horizon_selection` predicts each player's next 20 eligible team FGA from season-to-date, last-3, last-10, game-decayed (h = 3/5/10) and shrunk-season estimates and reports the log loss of each.

## Standardized change

`z = (λ̂_recent − λ̂_baseline) / sqrt(Var(λ̂_recent) + Var(λ̂_baseline))` with the recent window **removed** from the baseline so the two samples do not overlap.

## Change-point detection

Within a game: Bayesian online change-point detection on 1-minute exposure bins with a gamma–Poisson predictive (hazard 1/12 per minute); the reported signal is the posterior mass on short run lengths after a break (P(r_t = 0) equals the hazard by construction and is not used); warm-up bins never alert; alerts carry counts, exposure and a reliability class. Across games: binary segmentation on per-game shares with a binomial likelihood ratio and a BIC penalty; `validation.role_change` measures whether flagged changes predict the next five games better than the full history and the false-positive rate on shuffled game orders.
