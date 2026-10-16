# 10. Unsupervised Feature Discovery

## Interaction screening (`discovery.screen_player`)
A configuration-driven candidate list (player × origin / period / margin / home / stint age / teammate on-off / opponent; three-point share × margin / origin; rim share × teammate). For each candidate: strata with ≥ 30 trials, a binomial likelihood-ratio test on the chronological training 70% of games, Benjamini–Hochberg FDR across candidates (q = 0.10), and a held-out log-loss gain of the shrunk stratified estimate (κ = 50) over the pooled estimate on the last 30% of games. A candidate is **retained** only if it passes BH **and** improves held-out log loss. Results are persisted in `discovered_features` with definition, support and evidence.

## Player archetypes (`discovery.archetypes`)
Behaviour vector per player with ≥ 150 minutes and ≥ 40 attempts: shot share, three share, rim share, pull-up share, trips per 100, turnovers per 100, offensive-rebound share, assisted share of makes, attempt rate. Standardized → PCA (4) → k-means for k ∈ {4…8}; k chosen by silhouette penalized by bootstrap instability (adjusted Rand index over 20 resamples); assignment confidence from the nearest / second-nearest centroid distance ratio; interpretable labels from cluster profiles. Learned structure, not validated prediction.

## Lineup archetypes (`discovery.lineup_archetypes`)
Lineups with ≥ 100 possessions: shot-share entropy, rim share, three share, OREB rate, turnover rate, duration → k-means (k = 4) with silhouette; labels name concentrated vs distributed usage, rim- vs perimeter-heavy, OREB / turnover propensity, fast vs slower. No spacing or defensive-positioning claims.

## Sequence pattern mining (`discovery.sequences`)
Origin → terminal outcome transition probabilities (Dirichlet α = 0.5) with counts and normalized entropy; outcome → opponent next-possession points; miss zone → offensive rebound → next action (putback / zone / turnover / trip / none) trigrams. No touch or pass data.

## Predictive validation
Discovery is not validation. Retained interactions must show held-out gain; archetypes and embeddings are reported with stability and are not promoted into any model unless `validation` shows incremental value over simpler baselines.
