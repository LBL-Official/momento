# 4. Feature Dictionary

Generated from `stryke/backend/stryke/features/registry.py` (features-1.0.0, schema stryke-features/1). The same registry drives the API (`/api/features/definitions`), the info icons in the Advanced Stats interface and the methodology page. Provenance classes: **observed** (counted from the feed), **reconstructed** (deterministic from events: possessions, lineups, stints), **inferred** (model or shrinkage estimate).


## Family A — Usage & involvement

### 1. Conditional Shot Share (CSS) — `css`

**Provenance:** reconstructed · **Unit:** probability · **Representations:** opportunity, possession, clock, context, decayed · **Status:** implemented

Probability that the player takes a team field-goal attempt under context S.

- **Equation:** `CSS_i(S) = FGA_i(S) / TeamFGA_while_i_on(S); shrunk: (FGA_i + κ·m) / (TeamFGA_on + κ), m = player's season share, κ by marginal likelihood`
- **Numerator:** player FGA in context S
- **Denominator / exposure:** team field-goal attempts while the player is on court (shots.off_lineup contains the player) in context S
- **Conditioning contexts:** lineup, teammate on/off, opponent lineup, period, score margin, possession origin, home/away, stint age, recent usage
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Shot share is not possession initiation: PBP has no touches or passes. Team-attributed endings are excluded from the denominator.
- **Implementation:** `stryke.features.usage.css`

### 2. Usage Redistribution Elasticity (URE) — `ure`

**Provenance:** reconstructed · **Unit:** ratio / percentage points · **Representations:** opportunity · **Status:** implemented

Change in the player's conditional shot share when teammate j is off versus on the floor.

- **Equation:** `URE(i,j) = CSS_i(j off) / CSS_i(j on) − 1; Δpp = CSS_i(j off) − CSS_i(j on); adjusted: Δ of the conditional-logit usage model's P(use | five) with j swapped for the most common replacement, averaged over observed contexts`
- **Numerator:** shrunk CSS with j off and with j on
- **Denominator / exposure:** team field-goal attempts while the player is on court (shots.off_lineup contains the player) in each state
- **Conditioning contexts:** single teammate, pairs, three-man cores, starters vs bench, post-substitution
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Raw on/off differences are confounded by opponent benches, score and game phase; the adjusted estimate controls for the observed five/opponent/game state but is still observational, never causal.
- **Implementation:** `stryke.features.usage.ure`

### 3. Usage–Efficiency Frontier (UEF) — `uef`

**Provenance:** inferred · **Unit:** xPTS per FGA; slope per +0.10 share · **Representations:** context · **Status:** implemented

Expected shot value per attempt as a function of the player's workload (shot share) in a game or stint, and its slope.

- **Equation:** `f_i(u) = E[xPTS/FGA | usage = u]; UEF_i(u) = ∂f_i/∂u; penalized cubic B-spline (ridge on second differences) on game-level (u_g, mean xPTS_g) weighted by FGA_g, shrunk to the league curve by exposure`
- **Numerator:** expected points of the player's attempts (xSV)
- **Denominator / exposure:** player FGA at usage level u
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Slope is a descriptive conditional relationship (workload is not randomized). Regions with < 3 games of support are marked unsupported and the curve is not extrapolated there.
- **Implementation:** `stryke.features.usage.uef`

### 4. Offensive Event Intensity (OEI) — `oei`

**Provenance:** reconstructed · **Unit:** events per offensive minute; events per 100 possessions; probability · **Representations:** clock, possession, opportunity, decayed · **Status:** implemented

Rate of each possession-ending offensive event credited to the player per eligible offensive minute and per 100 eligible possessions, as a coherent competing-event distribution.

- **Equation:** `λ_{i,k} = N_{i,k} / T_i^off (gamma–Poisson shrinkage toward the player's role prior); per-possession distribution P(k | possession, i on) = N_{i,k} / Poss_on with team-attributed and other-player endings as their own categories`
- **Numerator:** possession-ending FGA / shooting-foul trip / turnover credited to the player (a shooting foul on a shot counts once as a trip)
- **Denominator / exposure:** eligible offensive minutes: time of the team's possessions while the player is on court (possessions.off_lineup) and team offensive possessions while the player is on court (offensive-rebound continuations are NOT new possessions)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Only possession-ending events are attributable without touches; assists are not creation events here.
- **Implementation:** `stryke.features.usage.oei`

### 5. Role Stability Index (RSI) — `rsi`

**Provenance:** reconstructed · **Unit:** 0–1 (1 = identical) · **Representations:** opportunity · **Status:** implemented

How stable the player's offensive role distribution (event mix, shot-zone mix, usage share) has been between a recent window and the baseline.

- **Equation:** `RSI = 1 − JSD(P_recent ‖ P_base) / ln 2 on Dirichlet-smoothed distributions (α = 1), with a game-level bootstrap interval; reported per component (event mix, zone mix, usage)`
- **Numerator:** Jensen–Shannon divergence of smoothed distributions
- **Denominator / exposure:** ln 2 (maximum JSD)
- **Conditioning contexts:** current game, last 3, last 10, last 25, season
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Small windows widen the interval rather than lowering the index; the index does not say whether a change is good or bad.
- **Implementation:** `stryke.features.usage.rsi`

### 6. Usage Surprise Score (USS) — `uss`

**Provenance:** inferred · **Unit:** z-score; tail probability · **Representations:** opportunity · **Status:** implemented

How surprising the player's realized involvement is relative to the point-in-time expectation formed before the window.

- **Equation:** `z = (FGA_i − Σ_poss p̂_i) / sqrt(Σ p̂_i(1−p̂_i) + Var_prior), p̂_i from the cutoff-eligible usage model (or the shrunk pre-window share when no bundle); two-sided tail probability under the predictive binomial`
- **Numerator:** observed minus expected credited possessions
- **Denominator / exposure:** predictive standard deviation
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** A large surprise is evidence of unusual involvement, not of a persistent role change; evidence strength = eligible opportunities.
- **Implementation:** `stryke.features.usage.uss`


## Family B — Shot selection & quality

### 7. Expected Shot Value (xSV) — `xsv`

**Provenance:** inferred · **Unit:** points per attempt · **Representations:** opportunity · **Status:** implemented

Expected points of a field-goal attempt from pre-outcome information, in two specifications: shot quality (no shooter identity) and player conversion (with shooter ability).

- **Equation:** `xPTS_j = v_j · P(make_j | X_j); quality: league zone-11 surface with context slopes (defence, game state), no player offsets; conversion: + empirical-Bayes player offsets; v_j ∈ {2,3}`
- **Numerator:** Σ v_j P(make_j)
- **Denominator / exposure:** player FGA
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** No defender distance, contest or shot-clock inputs (not in PBP). shotResult, made-only assist labels and later events never enter the features. Evaluated by log loss, Brier, calibration on chronological holdouts (ACCEPTANCE_REPORT).
- **Implementation:** `stryke.features.shots.xsv`

### 8. Contextual Shot-Making Residual (CSMR) — `csmr`

**Provenance:** inferred · **Unit:** points per attempt; total points · **Representations:** opportunity · **Status:** implemented

Points scored above the expected shot value, per attempt and in total.

- **Equation:** `CSMR_i = Σ_j (PTS_j − xPTS_j^quality) / FGA_i; shrunk toward 0 with normal–normal weight FGA/(FGA+κ), κ from the league variance of per-player residuals`
- **Numerator:** Σ (actual − expected points)
- **Denominator / exposure:** player FGA
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Expected values come from a bundle trained before the cutoff (as-of) or the league surface fitted on other games; never from the same shots' outcomes.
- **Implementation:** `stryke.features.shots.csmr`

### 9. Shot-Diet Distribution (SDD) — `sdd`

**Provenance:** observed · **Unit:** probability · **Representations:** opportunity · **Status:** implemented

Probability distribution of the player's attempts over zones, distance, angle, shot family, assisted (made-only), putback / post-OREB and possession origin.

- **Equation:** `P(zone) = (n_zone + α) / (N + 11α) (Dirichlet, α = 0.5); distance and angle as 1-ft / 10° histograms; family from the feed's shot descriptors`
- **Numerator:** attempts in the category
- **Denominator / exposure:** player FGA with coordinates
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Assisted/unassisted exists only for made shots (labelled as such; never a shot-quality input). Transition is a proxy (possession < 8 s after a live-ball change).
- **Implementation:** `stryke.features.shots.sdd`

### 10. Shot-Diet Drift (SDD-Δ) — `sdd_drift`

**Provenance:** reconstructed · **Unit:** 0–1 · **Representations:** opportunity · **Status:** implemented

Divergence between the recent and baseline shot-diet distributions.

- **Equation:** `JSD(P,Q) = ½KL(P‖M) + ½KL(Q‖M), M = (P+Q)/2 on Dirichlet-smoothed distributions; reported for zone, family, 2/3, distance and lineup-conditioned selection with a game-level bootstrap p-value`
- **Numerator:** JSD (nats)
- **Denominator / exposure:** ln 2 for the normalized version
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Drift says the player is shooting differently, not better or worse; pair it with xSV and SSS.
- **Implementation:** `stryke.features.shots.sdd_drift`

### 11. Shot Geometry Preference (SGP) — `sgp`

**Provenance:** observed · **Unit:** density / share · **Representations:** opportunity · **Status:** implemented

Continuous attempt density over distance and angle, left/right and corner/wing tendencies, and a 2-D court density.

- **Equation:** `Gaussian-kernel densities on distance (bw 1.5 ft) and angle (bw 10°); 2-D grid density on 1-ft cells; left-right index = (n_left − n_right)/(n_left + n_right)`
- **Numerator:** attempts per cell
- **Denominator / exposure:** player FGA with coordinates
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Geometry only: no contest, defender or movement information.
- **Implementation:** `stryke.features.shots.sgp`

### 12. Shot Selection Surplus (SSS) — `sss`

**Provenance:** inferred · **Unit:** points per attempt · **Representations:** opportunity · **Status:** implemented

Expected value of the player's observed shot mix above a comparable-context reference mix.

- **Equation:** `SSS_i = mean(xPTS_i^quality) − Σ_c w_c · xPTS_league(c), c = (possession origin, period, score-margin band) strata, w_c the player's exposure shares; by zone: P_i(zone) − P_ref(zone)`
- **Numerator:** player mean expected shot value minus reference
- **Denominator / exposure:** player FGA
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Attributes the surplus to the player's attempts, not to the player causing them.
- **Implementation:** `stryke.features.shots.sss`


## Family C — Possession & scoring efficiency

### 13. Second-Chance Expected Value (SCEV) — `scev`

**Provenance:** reconstructed · **Unit:** points · **Representations:** opportunity · **Status:** implemented

Expected remaining points of a possession after an offensive rebound, by state.

- **Equation:** `SCEV(s) = E[points after the OREB | s]; normal–normal shrinkage toward the league continuation mean by stratum (rebounder, miss zone, lineup, score band)`
- **Numerator:** points scored after the offensive rebound within the same possession
- **Denominator / exposure:** offensive rebounds (live, in-possession continuations)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Rebound location is proxied by the missed shot's zone; continuation value is in-possession only, never counted as a new possession.
- **Implementation:** `stryke.features.possession.scev`

### 14. Offensive Rebound Recovery Probability (ORRP) — `orrp`

**Provenance:** reconstructed · **Unit:** probability · **Representations:** opportunity · **Status:** implemented

Probability that a reboundable miss is recovered by the offence; player credited share while on court.

- **Equation:** `ORRP = live offensive rebounds / reboundable misses (missed FG + missed final FT, excluding dead-ball outcomes); player: OREB_i / reboundable misses while i on court (credited, not chances)`
- **Numerator:** live offensive rebounds
- **Denominator / exposure:** reboundable misses (team rebounds and dead balls split out)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Individual rebound chances are not observable in PBP; the player rate is a credited-rebound share of team opportunities.
- **Implementation:** `stryke.features.possession.orrp`

### 15. Foul-Generation Intensity (FGI) — `fgi`

**Provenance:** reconstructed · **Unit:** trips per minute; per 100; points · **Representations:** opportunity · **Status:** implemented

Shooting-foul trips drawn per eligible offensive minute and per 100 possessions, with and-one rate, attempts per trip and expected free-throw points.

- **Equation:** `FGI = trips_i / T_i^off; trips reconstructed from free-throw sequences (not single attempts); xFT pts = Σ trips · FTA/trip · FT%_shrunk; bonus trips = trips in the team-foul bonus (reconstructed from period foul counts)`
- **Numerator:** free-throw trips drawn (shooting, and-one, penalty)
- **Denominator / exposure:** eligible offensive minutes: time of the team's possessions while the player is on court (possessions.off_lineup) / team offensive possessions while the player is on court (offensive-rebound continuations are NOT new possessions)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Technical and flagrant trips are separated; team-attributed trips are excluded from the player rate.
- **Implementation:** `stryke.features.possession.fgi`

### 16. Turnover Severity Mix (TSM) — `tsm`

**Provenance:** reconstructed · **Unit:** probability; expected points · **Representations:** opportunity · **Status:** implemented

Distribution of the player's turnovers by observed type (live steal / dead ball / bad pass / lost ball / travel / offensive foul / other) and the modelled opponent points that follow each type.

- **Equation:** `P(type) Dirichlet-smoothed; severity(type) = E[opponent points on the next possession | type] from league possessions before the cutoff (shrunk); TSM = Σ P(type)·severity(type)`
- **Numerator:** turnovers by type; next-possession opponent points
- **Denominator / exposure:** player turnovers; next possessions
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Severity is a modelled consequence from historical league data, not a causal effect; the ex-ante feature uses only pre-cutoff severities.
- **Implementation:** `stryke.features.possession.tsm`

### 17. Possession-Origin Efficiency (POE) — `poe`

**Provenance:** reconstructed · **Unit:** points per possession; rates; duration · **Representations:** opportunity · **Status:** implemented

Offensive efficiency and event rates conditional on how the possession began.

- **Equation:** `origin ∈ {after made FG, defensive rebound, live-ball turnover (steal), dead-ball turnover, period start / jump ball, after FT}; PPP(origin) shrunk toward league PPP(origin); xPPP from the eligible bundle's possession model when available`
- **Numerator:** points, FGA, TOV, trips, OREB by origin
- **Denominator / exposure:** possessions by origin (team while on; player-ended)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Origin is reconstructed from the previous possession's terminal event; transition is a duration proxy.
- **Implementation:** `stryke.features.possession.poe`

### 18. Tempo-Adjusted Creation Rate (TACR) — `tacr`

**Provenance:** inferred · **Unit:** points per 100 / per minute · **Representations:** opportunity · **Status:** implemented

Expected offensive value of the player's credited terminal events per 100 eligible possessions and per eligible offensive minute, separating tempo from efficiency.

- **Equation:** `xV_i = Σ_FGA xPTS_j + Σ_trips xFT + 0·TOV; TACR_100 = 100·xV_i / Poss_on; TACR_min = xV_i / T_i^off; actual − expected = Σ(PTS − xPTS)`
- **Numerator:** expected value of player-attributed terminal events
- **Denominator / exposure:** team offensive possessions while the player is on court (offensive-rebound continuations are NOT new possessions) / eligible offensive minutes: time of the team's possessions while the player is on court (possessions.off_lineup)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Player-attributed events only (no initiation); team-attributed endings are reported separately.
- **Implementation:** `stryke.features.possession.tacr`


## Family D — Lineups, temporal patterns & latent structure

### 19. Lineup Interaction Effect (LIE) — `lie`

**Provenance:** inferred · **Unit:** points per 100 possessions · **Representations:** opportunity · **Status:** implemented

Non-additive effect of two players sharing the floor on possession points, beyond their individual effects.

- **Equation:** `pts_poss = β0 + Σ β_on(player) − Σ β_def(opponent) + Σ γ_pair·1[both on] + context; ridge (λ_pair ≫ λ_player), pairs with ≥ 150 possessions; per-100 effects with game-clustered bootstrap intervals`
- **Numerator:** possession points
- **Denominator / exposure:** possessions with both five-man units resolved
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Strong partial pooling; small-sample pairs shrink to 0 and carry wide intervals. Observational.
- **Implementation:** `stryke.features.lineups.lie`

### 20. Teammate Shot-Mix Influence (TSMI) — `tsmi`

**Provenance:** reconstructed · **Unit:** percentage points; points per attempt · **Representations:** opportunity · **Status:** implemented

How the player's shot-zone / family mix and expected shot value differ with a given teammate on versus off.

- **Equation:** `Δ_zone = P_i(zone | j on) − P_i(zone | j off) on Dirichlet-smoothed mixes; JSD between the two; Δ xSV^quality; bootstrap by game`
- **Numerator:** attempts by zone in each state
- **Denominator / exposure:** player FGA with j on / off
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Confounded by lineups and opponents like all on/off splits; minimum 40 attempts per state.
- **Implementation:** `stryke.features.lineups.tsmi`

### 21. Stint-Conditioned Efficiency (SCE) — `sce`

**Provenance:** reconstructed · **Unit:** per minute; points per attempt; probability · **Representations:** opportunity · **Status:** implemented

Event intensity, shot quality and conversion as a function of continuous time on court since the last entry.

- **Equation:** `stint age a = t − entry time (from reconstructed stints); rates per eligible offensive minute in bins [0,2),[2,4),[4,6),[6,8),[8,12),[12,∞) and a smoothed (Gaussian-kernel) curve; team ORtg/DRtg by lineup stint age`
- **Numerator:** events, xSV, makes by stint-age bin
- **Denominator / exposure:** eligible offensive minutes / attempts in the bin
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** An observational fatigue / rotation proxy: physical exertion is not measured.
- **Implementation:** `stryke.features.lineups.sce`

### 22. Post-Substitution Adaptation (PSA) — `psa`

**Provenance:** reconstructed · **Unit:** events per minute; Δ · **Representations:** opportunity · **Status:** implemented

Change in the player's event rates in the minutes after a substitution (primary scorer leaving / entering, bench transitions) versus the pre-substitution baseline.

- **Equation:** `Δλ(w) = λ_i(window w after sub) − λ_i(before); windows 0–2, 2–5, 5+ min of eligible exposure; immediate (0–2) vs persistent (5+) separated; gamma–Poisson shrinkage`
- **Numerator:** events in the post-substitution window
- **Denominator / exposure:** eligible offensive minutes in the window
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Substitution types are inferred from who left / entered (primary scorer = top season shot share on the team).
- **Implementation:** `stryke.features.lineups.psa`

### 23. Offensive Role Entropy (ORE) — `ore`

**Provenance:** reconstructed · **Unit:** 0–1 · **Representations:** opportunity · **Status:** implemented

Concentration of credited offensive events across the five on-court players.

- **Equation:** `H = −Σ p_i ln p_i over the five's shares; H_norm = H / ln 5; separately for shot attempts, credited terminal events and points; team-attributed endings reported as coverage, not forced into the five`
- **Numerator:** credited events per on-court player
- **Denominator / exposure:** credited events of the five (team-attributed excluded, coverage shown)
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Entropy near 1 means balance, not quality; the time series follows lineup stints.
- **Implementation:** `stryke.features.lineups.ore`

### 24. Conditional Performance Surprise (CPS) — `cps`

**Provenance:** inferred · **Unit:** z; tail probability · **Representations:** opportunity · **Status:** implemented

Standardized deviation between observed events and the pre-event predictive distribution (shot making, frequency, location, turnovers, rebounds, fouls, lineup scoring).

- **Equation:** `z_k = (observed_k − E[k]) / sd_pred(k) with E from the cutoff-eligible bundle or shrunk pre-window rates; two-sided tail probability; family-wise Benjamini–Hochberg flag`
- **Numerator:** observed minus expected
- **Denominator / exposure:** predictive standard deviation
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Surprise is not skill change; all expectations are formed before the window.
- **Implementation:** `stryke.features.lineups.cps`


## Family T — Multiscale adaptive statistics

### 25. Recency-weighted event intensity (λ̂(t)) — `decayed_rate`

**Provenance:** reconstructed · **Unit:** events per offensive minute · **Representations:** decayed, clock · **Status:** implemented

Exposure-normalized event rate with exponential recency weights at several half-lives, with raw, shrunk, baseline, change and surprise.

- **Equation:** `λ̂(t) = Σ_j 2^{−(t−t_j)/h} 1[event_j] / ∫ 2^{−(t−u)/h} I_i(u) du; I_i(u) = 1 while the player is on court in an offensive possession (clock stoppages excluded); shrunk: (Σw·events + k·λ0)/(Σw·exposure + k) with gamma–Poisson k from the league variance; ESS = (Σw)²/Σw²`
- **Numerator:** decayed eligible events
- **Denominator / exposure:** decayed eligible offensive exposure (game-clock minutes)
- **Conditioning contexts:** 1, 2, 3, 5, 8, 12 min half-lives, current stint, current quarter, current game, last 3 / 10 / 25 games, season
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Game-clock exposure only; wall-clock stoppages do not create exposure. Horizons are compared by predictive calibration (validation), not assumed.
- **Implementation:** `stryke.features.temporal.decayed_rates`

### 26. Role change-point detection (CPD) — `changepoint`

**Provenance:** inferred · **Unit:** probability · **Representations:** opportunity · **Status:** implemented

Probability that the player's usage / shot-mix / event-intensity process changed, within a game (minute bins) and across games.

- **Equation:** `Bayesian online change-point detection with a gamma–Poisson predictive on per-minute exposure bins (hazard 1/λ_run); across games: binary segmentation on game shares with a binomial likelihood ratio and BIC penalty; alerts carry run-length posterior, sample sizes and a reliability class`
- **Numerator:** posterior change probability
- **Denominator / exposure:** —
- **Inputs:** possessions, shots, segments, events
- **Historical availability:** 2015-16 (ESPN-era limits apply before 2019-20)
- **Limitations:** Calibrated against historical false-positive rates on stable players (validation); a flag is a hypothesis, not a confirmed role change.
- **Implementation:** `stryke.features.temporal.changepoints`
