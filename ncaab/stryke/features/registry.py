# [STRYKE-NCAAB fork of stryke/features/registry.py (NBA, read-only reference). Feature owners edit only their own entries (limitations / college availability).]
"""Central feature registry: the single source of truth for every advanced feature (id, family, equation, numerator,
denominator, unit, provenance class of its inputs, limitations, version). The API serves it (/api/features/definitions),
the frontend info-icons read it, the docs chapter is generated from it, and the methodology registry imports it so
`Abbr` tooltips resolve. Tests check every `impl` exists.

provenance: observed (counted from the feed) | reconstructed (deterministic from events: possessions, lineups, stints)
            | inferred (model / shrinkage estimate) | unavailable (not measurable from the sources; documented)
"""
from __future__ import annotations

FEATURE_VERSION = "ncaab-features-1.0.0"   # 1.1.0: feature-specific data-quality eligibility (game_quality); quarantined games no longer enter features
SCHEMA_VERSION = "stryke-features/1"

FEATURES: list[dict] = []
FAMILIES = {"A": "Usage & involvement", "B": "Shot selection & quality", "C": "Possession & scoring efficiency", "D": "Lineups, temporal patterns & latent structure",
            "T": "Multiscale adaptive statistics", "X": "Discovered / additional features"}


# Data-quality eligibility per feature (metrics.scope.QUALITY_FAIL): the shared frames enforce it, so a game with valid
# shots but broken lineups still contributes to shot-diet / make features and is excluded from on-court-share,
# possession, stint and lineup features. Explicit research override: Scope(quality="none").
QUALITY_BY_FAMILY = {"A": "possessions", "B": "shots", "C": "possessions", "D": "possessions", "T": "possessions", "X": "possessions"}
QUALITY_RULES = {"shots": "exclude games whose play-by-play scoring does not reconcile with the box (missing scoring events bias make rates and shot counts)",
                 "lineups": "shots + exactly five per side, no duplicate player, no inactive player on court",
                 "possessions": "lineups + monotonic clock within periods + no possession opened by its own offensive rebound"}


def f(**kw):
    kw.setdefault("version", FEATURE_VERSION)
    kw.setdefault("representations", ["opportunity"])
    kw.setdefault("status", "implemented")
    kw.setdefault("sources", ["possessions", "shots", "segments", "events"])
    kw.setdefault("historical_from", "2015-16 (ESPN-era limits apply before 2019-20)")
    kw.setdefault("quality", QUALITY_BY_FAMILY.get(kw.get("family"), "possessions"))
    kw.setdefault("quality_rule", QUALITY_RULES[kw["quality"]])
    FEATURES.append(kw)
    return kw


DEN_TEAM_FGA_ON = "team field-goal attempts while the player is on court (shots.off_lineup contains the player)"
DEN_OFF_MIN = "eligible offensive minutes: time of the team's possessions while the player is on court (possessions.off_lineup)"
DEN_OFF_POSS = "team offensive possessions while the player is on court (offensive-rebound continuations are NOT new possessions)"

# ------------------------------------------------------------------ Family A: usage & involvement
f(id="css", n=1, family="A", name="Conditional Shot Share", abbr="CSS", provenance="reconstructed",
  definition="Probability that the player takes a team field-goal attempt under context S.",
  equation="CSS_i(S) = FGA_i(S) / TeamFGA_while_i_on(S); shrunk: (FGA_i + κ·m) / (TeamFGA_on + κ), m = player's season share, κ by marginal likelihood",
  numerator="player FGA in context S", denominator=DEN_TEAM_FGA_ON + " in context S", unit="probability",
  contexts=["lineup", "teammate on/off", "opponent lineup", "period", "score margin", "possession origin", "home/away", "stint age", "recent usage"],
  representations=["opportunity", "possession", "clock", "context", "decayed"],
  limitations="Shot share is not possession initiation: PBP has no touches or passes. Team-attributed endings are excluded from the denominator.",
  impl="ncaab.stryke.features.usage.css", college={"status": "supported", "reason": "Possession frame from reconstructed lineups; share of team FGA while on court. Needs the game to pass five-per-side quality."})
f(id="ure", n=2, family="A", name="Usage Redistribution Elasticity", abbr="URE", provenance="reconstructed",
  definition="Change in the player's conditional shot share when teammate j is off versus on the floor.",
  equation="URE(i,j) = CSS_i(j off) / CSS_i(j on) − 1; Δpp = CSS_i(j off) − CSS_i(j on); adjusted: Δ of the conditional-logit usage model's P(use | five) with j swapped for the most common replacement, averaged over observed contexts",
  numerator="shrunk CSS with j off and with j on", denominator=DEN_TEAM_FGA_ON + " in each state", unit="ratio / percentage points",
  contexts=["single teammate", "pairs", "three-man cores", "starters vs bench", "post-substitution"],
  limitations="Raw on/off differences are confounded by opponent benches, score and game phase; the adjusted estimate controls for the observed five/opponent/game state but is still observational, never causal.",
  impl="ncaab.stryke.features.usage.ure", college={"status": "partial", "reason": "Raw and shrunk on/off only; the model-adjusted counterfactual (conditional-logit usage model) is not built for college."})
f(id="uef", n=3, family="A", name="Usage–Efficiency Frontier", abbr="UEF", provenance="inferred",
  definition="Expected shot value per attempt as a function of the player's workload (shot share) in a game or stint, and its slope.",
  equation="f_i(u) = E[xPTS/FGA | usage = u]; UEF_i(u) = ∂f_i/∂u; penalized cubic B-spline (ridge on second differences) on game-level (u_g, mean xPTS_g) weighted by FGA_g, shrunk to the league curve by exposure",
  numerator="expected points of the player's attempts (xSV)", denominator="player FGA at usage level u", unit="xPTS per FGA; slope per +0.10 share",
  representations=["context"],
  limitations="Slope is a descriptive conditional relationship (workload is not randomized). Regions with < 3 games of support are marked unsupported and the curve is not extrapolated there.",
  impl="ncaab.stryke.features.usage.uef", college={"status": "supported", "reason": "Game-level (usage, xPTS/FGA) P-spline; xPTS from the NCAAB shot model fit on 2026-27 only; fewer games than NBA, so wider bands."})
f(id="oei", n=4, family="A", name="Offensive Event Intensity", abbr="OEI", provenance="reconstructed",
  definition="Rate of each possession-ending offensive event credited to the player per eligible offensive minute and per 100 eligible possessions, as a coherent competing-event distribution.",
  equation="λ_{i,k} = N_{i,k} / T_i^off (gamma–Poisson shrinkage toward the player's role prior); per-possession distribution P(k | possession, i on) = N_{i,k} / Poss_on with team-attributed and other-player endings as their own categories",
  numerator="possession-ending FGA / shooting-foul trip / turnover credited to the player (a shooting foul on a shot counts once as a trip)", denominator=DEN_OFF_MIN + " and " + DEN_OFF_POSS,
  unit="events per offensive minute; events per 100 possessions; probability", representations=["clock", "possession", "opportunity", "decayed"],
  limitations="Only possession-ending events are attributable without touches; assists are not creation events here.",
  impl="ncaab.stryke.features.usage.oei", college={"status": "supported", "reason": "Possession-ending FGA / FT trip / turnover credited via ESPN plays; priors fit on the scope's own players; ESPN team turnovers are team-attributed."})
f(id="rsi", n=5, family="A", name="Role Stability Index", abbr="RSI", provenance="reconstructed",
  definition="How stable the player's offensive role distribution (event mix, shot-zone mix, usage share) has been between a recent window and the baseline.",
  equation="RSI = 1 − JSD(P_recent ‖ P_base) / ln 2 on Dirichlet-smoothed distributions (α = 1), with a game-level bootstrap interval; reported per component (event mix, zone mix, usage)",
  numerator="Jensen–Shannon divergence of smoothed distributions", denominator="ln 2 (maximum JSD)", unit="0–1 (1 = identical)",
  contexts=["current game", "last 3", "last 10", "last 25", "season"],
  limitations="Small windows widen the interval rather than lowering the index; the index does not say whether a change is good or bad.",
  impl="ncaab.stryke.features.usage.rsi", college={"status": "supported", "reason": "Event mix, zone mix and usage windows; needs at least 4 games."})
f(id="uss", n=6, family="A", name="Usage Surprise Score", abbr="USS", provenance="inferred",
  definition="How surprising the player's realized involvement is relative to the point-in-time expectation formed before the window.",
  equation="z = (FGA_i − Σ_poss p̂_i) / sqrt(Σ p̂_i(1−p̂_i) + Var_prior), p̂_i from the cutoff-eligible usage model (or the shrunk pre-window share when no bundle); two-sided tail probability under the predictive binomial",
  numerator="observed minus expected credited possessions", denominator="predictive standard deviation", unit="z-score; tail probability",
  limitations="A large surprise is evidence of unusual involvement, not of a persistent role change; evidence strength = eligible opportunities.",
  impl="ncaab.stryke.features.usage.uss", college={"status": "partial", "reason": "Expectation = shrunk pre-window share only (no usage model); 1/5 structural prior."})

# ------------------------------------------------------------------ Family B: shot selection & quality
f(id="xsv", n=7, family="B", name="Expected Shot Value", abbr="xSV", provenance="inferred",
  definition="Expected points of a field-goal attempt from pre-outcome information, in two specifications: shot quality (no shooter identity) and player conversion (with shooter ability).",
  equation="xPTS_j = v_j · P(make_j | X_j); quality: league zone-11 surface with context slopes (defence, game state), no player offsets; conversion: + empirical-Bayes player offsets; v_j ∈ {2,3}",
  numerator="Σ v_j P(make_j)", denominator="player FGA", unit="points per attempt",
  limitations="No defender distance, contest or shot-clock inputs (not in PBP). shotResult, made-only assist labels and later events never enter the features. Evaluated by log loss, Brier, calibration on chronological holdouts (ACCEPTANCE_REPORT).",
  impl="ncaab.stryke.features.shots.xsv", college={"status": "partial", "reason": "Shooter-agnostic quality = location surface + shot mechanics + game state; NO defender/contest/shot-clock/catch-and-shoot inputs; conversion is in-sample for the player."})
f(id="csmr", n=8, family="B", name="Contextual Shot-Making Residual", abbr="CSMR", provenance="inferred",
  definition="Points scored above the expected shot value, per attempt and in total.",
  equation="CSMR_i = Σ_j (PTS_j − xPTS_j^quality) / FGA_i; shrunk toward 0 with normal–normal weight FGA/(FGA+κ), κ from the league variance of per-player residuals",
  numerator="Σ (actual − expected points)", denominator="player FGA", unit="points per attempt; total points",
  limitations="Expected values come from a bundle trained before the cutoff (as-of) or the league surface fitted on other games; never from the same shots' outcomes.",
  impl="ncaab.stryke.features.shots.csmr", college={"status": "partial", "reason": "Residual against the NCAAB quality model (no defence terms), game-clustered seeded bootstrap."})
f(id="sdd", n=9, family="B", name="Shot-Diet Distribution", abbr="SDD", provenance="observed",
  definition="Probability distribution of the player's attempts over zones, distance, angle, shot family, assisted (made-only), putback / post-OREB and possession origin.",
  equation="P(zone) = (n_zone + α) / (N + 11α) (Dirichlet, α = 0.5); distance and angle as 1-ft / 10° histograms; family from the feed's shot descriptors",
  numerator="attempts in the category", denominator="player FGA with coordinates", unit="probability",
  limitations="Assisted/unassisted exists only for made shots (labelled as such; never a shot-quality input). Transition is a proxy (possession < 8 s after a live-ball change).",
  impl="ncaab.stryke.features.shots.sdd", college={"status": "partial", "reason": "Zone/geometry from ESPN coordinates (~99% of 2026-27 shots; unlocated excluded and counted); left/right is the feed frame; no catch-and-shoot or contest split."})
f(id="sdd_drift", n=10, family="B", name="Shot-Diet Drift", abbr="SDD-Δ", provenance="reconstructed",
  definition="Divergence between the recent and baseline shot-diet distributions.",
  equation="JSD(P,Q) = ½KL(P‖M) + ½KL(Q‖M), M = (P+Q)/2 on Dirichlet-smoothed distributions; reported for zone, family, 2/3, distance and lineup-conditioned selection with a game-level bootstrap p-value",
  numerator="JSD (nats)", denominator="ln 2 for the normalized version", unit="0–1",
  limitations="Drift says the player is shooting differently, not better or worse; pair it with xSV and SSS.",
  impl="ncaab.stryke.features.shots.sdd_drift", college={"status": "partial", "reason": "As SDD; needs at least 4 games with located attempts."})
f(id="sgp", n=11, family="B", name="Shot Geometry Preference", abbr="SGP", provenance="observed",
  definition="Continuous attempt density over distance and angle, left/right and corner/wing tendencies, and a 2-D court density.",
  equation="Gaussian-kernel densities on distance (bw 1.5 ft) and angle (bw 10°); 2-D grid density on 1-ft cells; left-right index = (n_left − n_right)/(n_left + n_right)",
  numerator="attempts per cell", denominator="player FGA with coordinates", unit="density / share",
  limitations="Geometry only: no contest, defender or movement information.",
  impl="ncaab.stryke.features.shots.sgp", college={"status": "partial", "reason": "Located attempts only; half-court grid in tenths of feet; left/right is the feed frame."})
f(id="sss", n=12, family="B", name="Shot Selection Surplus", abbr="SSS", provenance="inferred",
  definition="Expected value of the player's observed shot mix above a comparable-context reference mix.",
  equation="SSS_i = mean(xPTS_i^quality) − Σ_c w_c · xPTS_league(c), c = (possession origin, period, score-margin band) strata, w_c the player's exposure shares; by zone: P_i(zone) − P_ref(zone)",
  numerator="player mean expected shot value minus reference", denominator="player FGA", unit="points per attempt",
  limitations="Attributes the surplus to the player's attempts, not to the player causing them.",
  impl="ncaab.stryke.features.shots.sss", college={"status": "partial", "reason": "Surplus vs league xPTS in (origin x half x margin band) strata of the same scope; same model limits as xSV."})

# ------------------------------------------------------------------ Family C: possession & scoring efficiency
f(id="scev", n=13, family="C", name="Second-Chance Expected Value", abbr="SCEV", provenance="reconstructed",
  definition="Expected remaining points of a possession after an offensive rebound, by state.",
  equation="SCEV(s) = E[points after the OREB | s]; normal–normal shrinkage toward the league continuation mean by stratum (rebounder, miss zone, lineup, score band)",
  numerator="points scored after the offensive rebound within the same possession", denominator="offensive rebounds (live, in-possession continuations)", unit="points",
  limitations="College: the player view counts credited offensive rebounds only; team rebounds are team-attributed. Sample per player is small early in the season (n shown, quality label). | NBA: Rebound location is proxied by the missed shot's zone; continuation value is in-possession only, never counted as a new possession.",
  college={"status": "supported", "reason": 'Offensive-rebound continuations are observed (team rebounds included in the team view; player view = credited rebounds). Prior strength fitted from the 2026-27 between-rebounder variance.'},
  impl="ncaab.stryke.features.possession.scev")
f(id="orrp", n=14, family="C", name="Offensive Rebound Recovery Probability", abbr="ORRP", provenance="reconstructed",
  definition="Probability that a reboundable miss is recovered by the offence; player credited share while on court.",
  equation="ORRP = live offensive rebounds / reboundable misses (missed FG + missed final FT, excluding dead-ball outcomes); player: OREB_i / reboundable misses while i on court (credited, not chances)",
  numerator="live offensive rebounds", denominator="reboundable misses (team rebounds and dead balls split out)", unit="probability",
  limitations="College: individual rebound chances are not observable; ESPN logs team (dead-ball) rebounds separately, reported as team_rebounds. | NBA: Individual rebound chances are not observable in PBP; the player rate is a credited-rebound share of team opportunities.",
  college={"status": "supported", "reason": 'Missed FG / last FT and the live vs team rebound split are observed; league rate and prior strength fitted on 2026-27 team data.'},
  impl="ncaab.stryke.features.possession.orrp")
f(id="fgi", n=15, family="C", name="Foul-Generation Intensity", abbr="FGI", provenance="reconstructed",
  definition="Shooting-foul trips drawn per eligible offensive minute and per 100 possessions, with and-one rate, attempts per trip and expected free-throw points.",
  equation="FGI = trips_i / T_i^off; trips reconstructed from free-throw sequences (not single attempts); xFT pts = Σ trips · FTA/trip · FT%_shrunk; bonus trips = trips in the team-foul bonus (reconstructed from period foul counts)",
  numerator="free-throw trips drawn (shooting, and-one, penalty)", denominator=DEN_OFF_MIN + " / " + DEN_OFF_POSS, unit="trips per minute; per 100; points",
  limitations="College: foul drawing = FT trips credited to the shooter (shooting fouls, and-ones, bonus trips); non-shooting fouls draw no credit. Bonus counts are context, not a causal split. | NBA: Technical and flagrant trips are separated; team-attributed trips are excluded from the player rate.",
  college={"status": "partial", "reason": 'FT trips are observed and credited to the shooter (the only foul-drawing signal); who drew a non-shooting foul is not in the feed. Bonus (7th/10th team foul in the half) is reconstructed from foul events.'},
  impl="ncaab.stryke.features.possession.fgi")
f(id="tsm", n=16, family="C", name="Turnover Severity Mix", abbr="TSM", provenance="reconstructed",
  definition="Distribution of the player's turnovers by observed type (live steal / dead ball / bad pass / lost ball / travel / offensive foul / other) and the modelled opponent points that follow each type.",
  equation="P(type) Dirichlet-smoothed; severity(type) = E[opponent points on the next possession | type] from league possessions before the cutoff (shrunk); TSM = Σ P(type)·severity(type)",
  numerator="turnovers by type; next-possession opponent points", denominator="player turnovers; next possessions", unit="probability; expected points",
  limitations="College: types come from the play text and may fall in other_dead when the text is generic; an offensive foul is a personal foul by the same player at the same clock. | NBA: Severity is a modelled consequence from historical league data, not a causal effect; the ex-ante feature uses only pre-cutoff severities.",
  college={"status": "supported", "reason": 'Turnovers are observed; type is parsed from the ESPN play text (no sub-type field); steals attach at the same clock; team turnovers are team-attributed.'},
  impl="ncaab.stryke.features.possession.tsm")
f(id="poe", n=17, family="C", name="Possession-Origin Efficiency", abbr="POE", provenance="reconstructed",
  definition="Offensive efficiency and event rates conditional on how the possession began.",
  equation="origin ∈ {after made FG, defensive rebound, live-ball turnover (steal), dead-ball turnover, period start / jump ball, after FT}; PPP(origin) shrunk toward league PPP(origin); xPPP from the eligible bundle's possession model when available",
  numerator="points, FGA, TOV, trips, OREB by origin", denominator="possessions by origin (team while on; player-ended)", unit="points per possession; rates; duration",
  limitations="College: transition is a duration proxy only (no shot clock). League PPP by origin is the 2026-27 sample in scope; prior strength 60 possessions is fixed. | NBA: Origin is reconstructed from the previous possession's terminal event; transition is a duration proxy.",
  college={"status": "supported", "reason": "Origin is reconstructed from the previous possession's terminal event exactly as for the NBA; no shot clock, so no transition-by-clock refinement."},
  impl="ncaab.stryke.features.possession.poe")
f(id="tacr", n=18, family="C", name="Tempo-Adjusted Creation Rate", abbr="TACR", provenance="inferred",
  definition="Expected offensive value of the player's credited terminal events per 100 eligible possessions and per eligible offensive minute, separating tempo from efficiency.",
  equation="xV_i = Σ_FGA xPTS_j + Σ_trips xFT + 0·TOV; TACR_100 = 100·xV_i / Poss_on; TACR_min = xV_i / T_i^off; actual − expected = Σ(PTS − xPTS)",
  numerator="expected value of player-attributed terminal events", denominator=DEN_OFF_POSS + " / " + DEN_OFF_MIN, unit="points per 100 / per minute",
  limitations="College: expected shot value uses the 2026-27-fitted quality model on located shots only; unlocated shots are listed in coverage. | NBA: Player-attributed events only (no initiation); team-attributed endings are reported separately.",
  college={"status": "partial", "reason": 'Needs the xSV shot-quality model (fork A); shots without coordinates are excluded from xPTS; free throws from fitted FT%.'},
  impl="ncaab.stryke.features.possession.tacr")

# ------------------------------------------------------------------ Family D: lineups, temporal patterns, latent structure
f(id="lie", n=19, family="D", name="Lineup Interaction Effect", abbr="LIE", provenance="inferred",
  definition="Non-additive effect of two players sharing the floor on possession points, beyond their individual effects.",
  equation="pts_poss = β0 + Σ β_on(player) − Σ β_def(opponent) + Σ γ_pair·1[both on] + context; ridge (λ_pair ≫ λ_player), pairs with ≥ 150 possessions; per-100 effects with game-clustered bootstrap intervals",
  numerator="possession points", denominator="possessions with both five-man units resolved", unit="points per 100 possessions",
  limitations="College: lineups come from substitution plays only; a pair needs >= max(30, 7% of the team's offensive possessions) together; strong shrinkage, wide intervals early in the season. | NBA: Strong partial pooling; small-sample pairs shrink to 0 and carry wide intervals. Observational.",
  college={"status": "partial", "reason": "Needs reconstructed five-man units; games failing quality 'possessions' (substitution reconstruction not five-a-side) are excluded; penalties and minimum pair possessions are rescaled to the sample."},
  impl="ncaab.stryke.features.lineups.lie")
f(id="tsmi", n=20, family="D", name="Teammate Shot-Mix Influence", abbr="TSMI", provenance="reconstructed",
  definition="How the player's shot-zone / family mix and expected shot value differ with a given teammate on versus off.",
  equation="Δ_zone = P_i(zone | j on) − P_i(zone | j off) on Dirichlet-smoothed mixes; JSD between the two; Δ xSV^quality; bootstrap by game",
  numerator="attempts by zone in each state", denominator="player FGA with j on / off", unit="percentage points; points per attempt",
  limitations="College: on-court status is reconstructed from substitutions; left/right zones are in the feed's frame, not verified as the shooter's perspective. | NBA: Confounded by lineups and opponents like all on/off splits; minimum 40 attempts per state.",
  college={"status": "partial", "reason": 'Teammate on/off from reconstructed fives; zones only for located shots; 20 located attempts per state (NBA 40).'},
  impl="ncaab.stryke.features.lineups.tsmi")
f(id="sce", n=21, family="D", name="Stint-Conditioned Efficiency", abbr="SCE", provenance="reconstructed",
  definition="Event intensity, shot quality and conversion as a function of continuous time on court since the last entry.",
  equation="stint age a = t − entry time (from reconstructed stints); rates per eligible offensive minute in bins [0,2),[2,4),[4,6),[6,8),[8,12),[12,∞) and a smoothed (Gaussian-kernel) curve; team ORtg/DRtg by lineup stint age",
  numerator="events, xSV, makes by stint-age bin", denominator="eligible offensive minutes / attempts in the bin", unit="per minute; points per attempt; probability",
  limitations="College: no wall-clock rest or fatigue measure; stint age is a rotation proxy. | NBA: An observational fatigue / rotation proxy: physical exertion is not measured.",
  college={"status": "supported", "reason": 'Stints reconstructed from substitutions; stint age restarts at the second-half tip (halftime is a 15-minute rest).'},
  impl="ncaab.stryke.features.lineups.sce")
f(id="psa", n=22, family="D", name="Post-Substitution Adaptation", abbr="PSA", provenance="reconstructed",
  definition="Change in the player's event rates in the minutes after a substitution (primary scorer leaving / entering, bench transitions) versus the pre-substitution baseline.",
  equation="Δλ(w) = λ_i(window w after sub) − λ_i(before); windows 0–2, 2–5, 5+ min of eligible exposure; immediate (0–2) vs persistent (5+) separated; gamma–Poisson shrinkage",
  numerator="events in the post-substitution window", denominator="eligible offensive minutes in the window", unit="events per minute; Δ",
  limitations="College: substitution batches at dead balls are common, so the 0-2 minute window mixes many simultaneous changes. | NBA: Substitution types are inferred from who left / entered (primary scorer = top season shot share on the team).",
  college={"status": "supported", "reason": 'Substitution events with player ids are observed (in/out); same-clock subs grouped.'},
  impl="ncaab.stryke.features.lineups.psa")
f(id="ore", n=23, family="D", name="Offensive Role Entropy", abbr="ORE", provenance="reconstructed",
  definition="Concentration of credited offensive events across the five on-court players.",
  equation="H = −Σ p_i ln p_i over the five's shares; H_norm = H / ln 5; separately for shot attempts, credited terminal events and points; team-attributed endings reported as coverage, not forced into the five",
  numerator="credited events per on-court player", denominator="credited events of the five (team-attributed excluded, coverage shown)", unit="0–1",
  limitations="College: five-man lineups seldom repeat; minimum 10 possessions per lineup (NBA 20) and the sample shown with each row. | NBA: Entropy near 1 means balance, not quality; the time series follows lineup stints.",
  college={"status": "partial", "reason": 'Per-lineup entropy over reconstructed fives; terminal credit from end_pid (team-attributed endings reported as coverage).'},
  impl="ncaab.stryke.features.lineups.ore")
f(id="cps", n=24, family="D", name="Conditional Performance Surprise", abbr="CPS", provenance="inferred",
  definition="Standardized deviation between observed events and the pre-event predictive distribution (shot making, frequency, location, turnovers, rebounds, fouls, lineup scoring).",
  equation="z_k = (observed_k − E[k]) / sd_pred(k) with E from the cutoff-eligible bundle or shrunk pre-window rates; two-sided tail probability; family-wise Benjamini–Hochberg flag",
  numerator="observed minus expected", denominator="predictive standard deviation", unit="z; tail probability",
  limitations="College: needs > last_n + 2 games before it reports. | NBA: Surprise is not skill change; all expectations are formed before the window.",
  college={"status": "supported", "reason": 'Player-window surprises against the pre-window expectation (rescaled prior strength 40); rim share on located shots only.'},
  impl="ncaab.stryke.features.lineups.cps")

# ------------------------------------------------------------------ T: multiscale adaptive statistics
f(id="decayed_rate", n=25, family="T", name="Recency-weighted event intensity", abbr="λ̂(t)", provenance="reconstructed",
  definition="Exposure-normalized event rate with exponential recency weights at several half-lives, with raw, shrunk, baseline, change and surprise.",
  equation="λ̂(t) = Σ_j 2^{−(t−t_j)/h} 1[event_j] / ∫ 2^{−(t−u)/h} I_i(u) du; I_i(u) = 1 while the player is on court in an offensive possession (clock stoppages excluded); shrunk: (Σw·events + k·λ0)/(Σw·exposure + k) with gamma–Poisson k from the league variance; ESS = (Σw)²/Σw²",
  numerator="decayed eligible events", denominator="decayed eligible offensive exposure (game-clock minutes)", unit="events per offensive minute",
  contexts=["1, 2, 3, 5, 8, 12 min half-lives", "current stint", "current quarter", "current game", "last 3 / 10 / 25 games", "season"],
  representations=["decayed", "clock"],
  limitations="College: halves and 5-minute overtimes; horizons last 3 / 5 / 10 / 25 games appear once enough games exist. | NBA: Game-clock exposure only; wall-clock stoppages do not create exposure. Horizons are compared by predictive calibration (validation), not assumed.",
  college={"status": "supported", "reason": 'Exposure on the 40-minute game clock; per-period plain rates are h1 / h2 / ot (no quarters); prior exposure bounds 3-40 min.'},
  impl="ncaab.stryke.features.temporal.decayed_rates")
f(id="changepoint", n=26, family="T", name="Role change-point detection", abbr="CPD", provenance="inferred",
  definition="Probability that the player's usage / shot-mix / event-intensity process changed, within a game (minute bins) and across games.",
  equation="Bayesian online change-point detection with a gamma–Poisson predictive on per-minute exposure bins (hazard 1/λ_run); across games: binary segmentation on game shares with a binomial likelihood ratio and BIC penalty; alerts carry run-length posterior, sample sizes and a reliability class",
  numerator="posterior change probability", denominator="—", unit="probability",
  limitations="College: reliability thresholds rescaled (150 / 60 team FGA per segment, NBA 300 / 120). | NBA: Calibrated against historical false-positive rates on stable players (validation); a flag is a hypothesis, not a confirmed role change.",
  college={"status": "supported", "reason": 'Binary segmentation across games and BOCPD within a game on 1-minute bins (game minute 0-40+).'},
  impl="ncaab.stryke.features.temporal.changepoints")

BY_ID = {x["id"]: x for x in FEATURES}


def definitions() -> dict:
    return {"schema": SCHEMA_VERSION, "version": FEATURE_VERSION, "families": FAMILIES, "features": FEATURES}
