# Early-Season Ten-Game Readiness

MACHINE launches once all 30 teams have played ten regular-season games. `readiness/early_season.py` reproduces that regime in every past season:

1. Launch date L = the first date every team has ≥ 10 completed regular-season games (from the stored games).
2. Forecasts for games on or after L under three protocols: **cross-season only** (earlier seasons), **frozen at launch** (earlier seasons + this season before L), **monthly refit** (chronological updates every 30 days).
3. Point-in-time features: team and league priors from games before the date, previous-season fallbacks, injury reports by publication time.
4. Results by phase of the season (min team games: 10–15, 16–30, 31–50, 51+) with sample sizes, for M4, M5 and M7; monthly refit vs cross-season and M7 vs M5 after launch with game-clustered CIs.

Prior-season information enters through team-level priors and shrinkage; player-level priors follow players across teams in the bundle's cross-season prior (`models.service.prior_scope`), and roster turnover lowers the team prior's weight automatically because the expanding within-season mean takes over.
