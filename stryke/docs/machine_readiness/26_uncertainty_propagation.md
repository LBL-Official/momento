# Uncertainty Propagation

STRYKE separates the sources MACHINE must not conflate:

| source | where it is represented |
|---|---|
| A basketball outcome randomness | the event kernel's class / timing distributions; bundle make / zone / shooter probabilities |
| B parameter estimation | bundle `p_use_sd`, `p_zone_sd`, `p_make_sd`, `eff_n_usage`, `eff_n_family`; feature `lo`/`hi`, `eff_n`, shrinkage weights; Dirichlet concentrations (`n` + pseudo-count) of every empirical mix; kernel cell counts via backoff |
| C rotation / participation | joint opening-five distribution with `remaining_probability_mass`; P(enter), minutes 80% intervals; hazard trajectories |
| D injury / availability | group A–E with fitted target-specific probabilities (`availability_targets` per player); report status and known time |
| E model uncertainty | competing baselines and model selection evidence (benchmarks, kernel selection grid); production model choice recorded |
| F source data | replay tier, reconstruction quality flags, quarantine, limitations lists |
| G Monte Carlo | MACHINE's own; never mixed into the above |

## Coherent sampling

- Categorical vectors (shooter, zone, outcome, foul / turnover type) are distributions that sum to one; MACHINE samples the vector, not independent marginals. For parameter uncertainty it draws a Dirichlet vector with concentration `p · (n + pseudo)`.
- Bundle sds are epistemic and per probability; correlated parameters (a player's zone mix) must be drawn jointly from the Dirichlet, then make probabilities from their Beta posteriors (`p_make`, `p_make_sd` → method-of-moments Beta).
- Home and away Q2 scoring use the benchmark's bivariate Gaussian with ρ; the dependence study states whether ρ matters.
- Opening fives: sample the listed fives by their probabilities; with `remaining_probability_mass` draw five by conditional Bernoulli on the opener odds and reject listed fives — never renormalise the listed subset.
