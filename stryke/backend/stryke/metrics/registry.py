"""Methodology registry: the single source of truth for every statistic STRYKE shows. The API serves this list;
the Settings -> Statistical Methodology page renders it; abbreviation tooltips read `short`. Each entry names the
implementing function so documentation cannot drift from code (tests check that every `impl` exists).

kind: observed (counted from the feed) | derived (formula on observed counts) | estimated (shrinkage / model)
"""
from __future__ import annotations

VERSION = "metrics-1.1.0"
MODEL_VERSION = "models-2.0.0"

SRC_PBP = "NBA liveData play-by-play (S3 origin mirror), reconstructed by stryke.reconstruct.game"
SRC_BOX = "NBA liveData boxscore"
SRC_SEG = "Reconstructed lineup segments (both five-man units constant) and feed possession changes"
SRC_SHOT = "Shot events from liveData play-by-play: xLegacy/yLegacy (tenths of feet), area, subType, descriptor, qualifiers"

METRICS: list[dict] = []


def m(**kw):
    kw.setdefault("version", VERSION)
    kw.setdefault("kind", "derived")
    kw.setdefault("missing", "Unavailable (shown as —) when the denominator is 0 or an input is missing; never 0.")
    kw.setdefault("normalization", "None.")
    kw.setdefault("weighting", "None.")
    METRICS.append(kw)
    return kw


# ------------------------------------------------------------------ production
m(id="min", name="Minutes played", abbr="MIN", category="Production", kind="observed",
  formula="Sum of on-court intervals rebuilt from substitutions and period boundaries",
  numerator="Seconds on court from stints", denominator="60", source=SRC_PBP,
  inclusion="Every period, overtime included. Period-opening five inferred from first appearances when not in the feed (count reported as inferred_gaps).",
  min_sample="—", limitations="Reconciled against boxscore minutes: max difference 0.04 min across 2,635 games except flagged feed errors (shown per game).",
  impl="stryke.reconstruct.game.build", short="Minutes on court, rebuilt from substitutions")
m(id="pts_min", name="Points per minute", abbr="PTS/MIN", category="Production",
  formula="PTS / MIN", numerator="Points scored (made FG value + made FT)", denominator="Minutes played (reconstructed)", source=SRC_PBP,
  inclusion="Games with MIN > 0 in the selected season / competition / cutoff.", min_sample="≈150 minutes for a stable rate (season CV of game values ≈ 0.2-0.3 for starters).",
  limitations="Rate statistics inflate for short-minute players; the card shows GP and minutes alongside.", impl="stryke.metrics.formulas.per_min",
  short="Points per minute on court")
for k, lab in (("fga", "Field-goal attempts"), ("fgm", "Field goals made"), ("fg3a", "Three-point attempts"), ("ast", "Assists"), ("tov", "Turnovers"),
               ("oreb", "Offensive rebounds"), ("dreb", "Defensive rebounds"), ("stl", "Steals"), ("blk", "Blocks"), ("fta", "Free-throw attempts"), ("pf", "Personal fouls")):
    m(id=f"{k}_min", name=f"{lab} per minute", abbr=f"{k.upper()}/MIN", category="Production", formula=f"{k.upper()} / MIN",
      numerator=lab, denominator="Minutes played (reconstructed)", source=SRC_PBP, inclusion="Games with MIN > 0.", min_sample="≈150 minutes.",
      limitations="Steals/blocks are low-frequency; per-minute values are noisy below 500 minutes.", impl="stryke.metrics.formulas.per_min",
      short=f"{lab} per minute on court")
m(id="pts_75", name="Points per 75 on-court possessions", abbr="PTS/75", category="Production",
  formula="75 × PTS / team possessions while on court", numerator="Points", denominator="Team offensive possessions while the player was on court (feed possession changes)",
  source=SRC_SEG, inclusion="Games with on-court possessions > 0.", min_sample="≈300 possessions.", normalization="Pace-neutral: per 75 possessions ≈ one 36-minute game at league pace.",
  limitations="Possessions follow the feed's possession team; they agree with FGA + 0.44 FTA − OREB + TOV within ≈2 per game.", impl="stryke.metrics.formulas.per_poss",
  short="Points per 75 team possessions on court (pace-neutral)")
m(id="pts_100", name="Points per 100 on-court possessions", abbr="PTS/100", category="Production", formula="100 × PTS / on-court possessions",
  numerator="Points", denominator="On-court team possessions", source=SRC_SEG, inclusion="As PTS/75.", min_sample="≈300 possessions.",
  normalization="Per 100 possessions.", limitations="As PTS/75.", impl="stryke.metrics.formulas.per_poss", short="Points per 100 team possessions on court")
# ------------------------------------------------------------------ usage
m(id="usg", name="Usage percentage (event estimate)", abbr="USG%", category="Usage & creation",
  formula="100 × (FGA + 0.44 × FTA + TOV) / (team FGA + 0.44 × team FTA + team TOV while on court)",
  numerator="Player possession-ending usage events, estimated", denominator="Team usage events while the player was on court (from on-court accumulators)",
  source=SRC_PBP, inclusion="On-court events only: the denominator is accumulated while the player is on the floor, not the team total.",
  min_sample="≈200 on-court possessions.", limitations="0.44 × FTA approximates possession consumption by free-throw trips (and-ones and technicals do not end possessions); it does not identify distinct possessions. See POSS USG% for the possession-attributed version.",
  impl="stryke.metrics.formulas.usg_pct", short="Share of team usage events while on court (FGA + 0.44 FTA + TOV)")
m(id="poss_usg", name="Possession-ending usage (possession attribution)", abbr="POSS USG%", category="Usage & creation", kind="observed",
  formula="possessions ended by the player / team possessions with the player on court", numerator="Possessions whose last usage event (FGA, FT trip, turnover) was his",
  denominator="Team offensive possessions while he was on court", source=SRC_SEG, inclusion="Possessions from the feed's possession team; an offensive rebound continues the possession, so only the last attempt counts.",
  min_sample="≈200 possessions.", limitations="Independent of the 0.44 estimate; the two usually agree within a point.", impl="stryke.metrics.lineups.player_on_segments_usage",
  short="Share of on-court team possessions he ended")
m(id="fga_share", name="FGA share on court", abbr="FGA%", category="Usage & creation", formula="FGA / team FGA while on court", numerator="Player FGA",
  denominator="Team FGA while on court", source=SRC_PBP, inclusion="On-court only.", min_sample="≈200 possessions.", limitations="Ignores free throws and turnovers.",
  impl="stryke.metrics.formulas.share", short="Share of team shots while on court")
m(id="ast_pct", name="Assist percentage", abbr="AST%", category="Usage & creation", formula="AST / (team FGM while on court − own FGM)",
  numerator="Assists", denominator="Teammates' made field goals while on court", source=SRC_PBP, inclusion="On-court only.", min_sample="≈300 possessions.",
  limitations="Assist scoring is the official scorer's judgment.", impl="stryke.metrics.formulas.ast_pct", short="Share of teammate baskets he assisted while on court")
m(id="ast_tov", name="Assist-to-turnover ratio", abbr="AST/TOV", category="Usage & creation", formula="AST / TOV", numerator="Assists", denominator="Turnovers",
  source=SRC_PBP, inclusion="All games in scope.", min_sample="≈30 turnovers.", limitations="Undefined with zero turnovers.", impl="stryke.metrics.formulas.ast_to_tov",
  short="Assists per turnover")
m(id="tov_pct", name="Turnover percentage", abbr="TOV%", category="Usage & creation", formula="100 × TOV / (FGA + 0.44 × FTA + TOV)", numerator="Turnovers",
  denominator="Estimated usage events", source=SRC_PBP, inclusion="Player turnovers only (team turnovers excluded).", min_sample="≈200 usage events.",
  limitations="0.44 convention as in USG%.", impl="stryke.metrics.formulas.tov_pct", short="Turnovers per usage event")
m(id="usage_events", name="Usage events", abbr="USG EV", category="Usage & creation", formula="FGA + 0.44 × FTA + TOV", numerator="—", denominator="—",
  source=SRC_PBP, inclusion="All games in scope.", min_sample="—", limitations="An estimate of possessions consumed, kept separate from possession attribution.",
  impl="stryke.metrics.formulas.usage_events", short="FGA + 0.44 FTA + TOV")
# ------------------------------------------------------------------ efficiency
m(id="ts", name="True shooting percentage", abbr="TS%", category="Scoring efficiency", formula="PTS / (2 × (FGA + 0.44 × FTA)) × 100", numerator="Points",
  denominator="2 × true-shooting attempts", source=SRC_PBP, inclusion="All games in scope.", min_sample="≈150 true-shooting attempts (binomial SE ≈ 4 pts at 150).",
  limitations="0.44 convention; technical free throws count as attempts.", impl="stryke.metrics.formulas.ts_pct", short="Points per 2 true-shooting attempts")
m(id="efg", name="Effective field-goal percentage", abbr="eFG%", category="Scoring efficiency", formula="(FGM + 0.5 × 3PM) / FGA × 100", numerator="FGM + 0.5 × 3PM",
  denominator="FGA", source=SRC_PBP, inclusion="All games in scope.", min_sample="≈150 FGA.", limitations="Ignores free throws.", impl="stryke.metrics.formulas.efg_pct",
  short="Field-goal % with threes worth 1.5")
m(id="pts_fga", name="Points per field-goal attempt", abbr="PTS/FGA", category="Scoring efficiency", formula="PTS / FGA", numerator="Points (FT included)", denominator="FGA",
  source=SRC_PBP, inclusion="All games in scope.", min_sample="≈150 FGA.", limitations="Rewards free-throw drawing.", impl="stryke.metrics.formulas.pts_per_fga", short="Points per shot attempt")
m(id="pts_tsa", name="Points per true-shooting attempt", abbr="PTS/TSA", category="Scoring efficiency", formula="PTS / (FGA + 0.44 × FTA)", numerator="Points",
  denominator="True-shooting attempts", source=SRC_PBP, inclusion="All games in scope.", min_sample="≈150 TSA.", limitations="= 2 × TS%.", impl="stryke.metrics.formulas.pts_per_tsa",
  short="Points per true-shooting attempt")
m(id="ftr", name="Free-throw rate", abbr="FTr", category="Scoring efficiency", formula="FTA / FGA", numerator="FTA", denominator="FGA", source=SRC_PBP, inclusion="All games in scope.",
  min_sample="≈150 FGA.", limitations="Technical FTs included in FTA.", impl="stryke.metrics.formulas.ftr", short="Free throws attempted per shot")
m(id="fg3ar", name="Three-point attempt rate", abbr="3PAr", category="Scoring efficiency", formula="3PA / FGA", numerator="3PA", denominator="FGA", source=SRC_PBP,
  inclusion="All games in scope.", min_sample="≈150 FGA.", limitations="—", impl="stryke.metrics.formulas.fg3ar", short="Share of shots that are threes")
m(id="fg2_pct", name="Two-point percentage", abbr="2P%", category="Scoring efficiency", formula="(FGM − 3PM) / (FGA − 3PA)", numerator="Two-point makes", denominator="Two-point attempts",
  source=SRC_PBP, inclusion="All games in scope.", min_sample="≈100 2PA.", limitations="—", impl="stryke.metrics.formulas.fg_pct", short="Two-point field-goal %")
m(id="fg3_pct", name="Three-point percentage", abbr="3P%", category="Scoring efficiency", formula="3PM / 3PA", numerator="3PM", denominator="3PA", source=SRC_PBP,
  inclusion="All games in scope.", min_sample="≈150 3PA (SE ≈ 4 pts).", limitations="Highly variable below 100 attempts; see adjusted zone FG%.", impl="stryke.metrics.formulas.fg_pct",
  short="Three-point field-goal %")
m(id="ft_pct", name="Free-throw percentage", abbr="FT%", category="Scoring efficiency", formula="FTM / FTA", numerator="FTM", denominator="FTA", source=SRC_PBP,
  inclusion="All free throws, technicals included.", min_sample="≈100 FTA.", limitations="—", impl="stryke.metrics.formulas.fg_pct", short="Free-throw %")
m(id="ts_vs_league", name="TS% relative to league", abbr="rTS%", category="Scoring efficiency", formula="player TS% − league TS% (same season / competition)",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="League baseline from all player rows in the same scope.", min_sample="As TS%.",
  limitations="Not opponent-adjusted; see conditional shot models for defensive context.", impl="stryke.metrics.players.league_baselines", short="TS% minus the league average")
# ------------------------------------------------------------------ shot profile
m(id="zone", name="Primary shot zone", abbr="ZONE", category="Shot profile", kind="observed",
  formula="ra | paint | mid_short (<16 ft outside the paint) | mid_long (16+ ft two) | corner3 | atb3, from the feed's area label and legacy coordinates",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="Every field-goal attempt; mutually exclusive so zone shares sum to 100% of FGA.",
  min_sample="—", limitations="Coordinates are the NBA's charted location (tenths of feet). Shot clock, defender distance and contestedness are not in public play-by-play and are not labelled.",
  impl="stryke.reconstruct.shots.primary_zone", short="Mutually exclusive shot location class")
m(id="zone11", name="Hot-zone geometry (11 regions)", abbr="ZONE11", category="Shot profile", kind="observed",
  formula="Primary zone split by side: restricted area; left/right paint; short midrange; left/right midrange and long midrange (16+ ft, |angle| ≥ 30° is a side); left/right corner 3 (feed corner area); left/right wing 3 (|angle| ≥ 27°) and centre above-the-break 3",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="Angle = atan2(x, y) with the basket at the origin, 0 = straight on; x < 0 is the feed's 'left'.",
  min_sample="—", limitations="Region boundaries are STRYKE's documented geometry, not the NBA's (which it approximates).", impl="stryke.reconstruct.shots.zone11",
  short="Court region used on the hot-zone map")
m(id="mech", name="Shot mechanics class", abbr="MECH", category="Shot profile", kind="observed",
  formula="From the feed's subType (Jump Shot / Layup / DUNK / Hook), descriptor (pullup, step back, driving floating, turnaround, fadeaway, alley-oop, tip, putback, running …) and qualifiers (fastbreak, 2ndchance, fromturnover)",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="One display class per shot (resolution order: dunk, alley-oop, putback, tip, floater, layup, hook, runner, step-back, pull-up, fadeaway, turnaround, jump); overlapping flags kept separately.",
  min_sample="—", limitations="Never inferred from coordinates. Catch-and-shoot is not labelled (assisted makes are shown as a proxy only; misses carry no assist information).",
  impl="stryke.reconstruct.shots.mechanics", short="Feed-labelled shot type (pull-up, floater, …)")
m(id="zone_fga_share", name="Zone attempt share", abbr="FGA%z", category="Shot profile", formula="zone FGA / total FGA", numerator="Attempts from the zone", denominator="All FGA",
  source=SRC_SHOT, inclusion="All attempts in scope.", min_sample="≈100 FGA.", limitations="—", impl="stryke.metrics.shotprofile.profile", short="Share of his shots from this zone")
m(id="zone_pts_share", name="Zone points share", abbr="PTS%z", category="Shot profile", formula="zone points / (field-goal points + free-throw points)",
  numerator="Points from makes in the zone", denominator="All points, free throws as their own component", source=SRC_SHOT, inclusion="All points in scope.",
  min_sample="≈100 FGA.", limitations="—", impl="stryke.metrics.shotprofile.profile", short="Share of his points from this zone (FT is a separate component)")
m(id="zone_fg", name="Zone field-goal percentage (observed)", abbr="FG%z", category="Shot profile", kind="observed", formula="zone FGM / zone FGA", numerator="Makes", denominator="Attempts",
  source=SRC_SHOT, inclusion="All attempts in scope.", min_sample="≈50 attempts per zone; shown with the adjusted value and interval.", limitations="Raw rate; small-sample zones are flagged.",
  impl="stryke.metrics.shotprofile.profile", short="Observed make rate in the zone")
m(id="zone_fg_adj", name="Zone field-goal percentage (adjusted)", abbr="aFG%z", category="Shot profile", kind="estimated",
  formula="(FGM + κ × league FG%zone) / (FGA + κ); κ estimated per zone by the method of moments from the between-player spread of zone FG% in the same season / competition",
  numerator="Makes plus prior pseudo-makes", denominator="Attempts plus prior strength κ", source=SRC_SHOT,
  inclusion="League prior from all shots in scope; κ is capped to [20, 5000] attempts.", min_sample="Any; the weight n/(n+κ) states how much is data.",
  weighting="Empirical-Bayes beta-binomial; 90% credible interval from the posterior Beta.", limitations="The prior is the league rate in the zone (not position-specific); cross-season evidence is not mixed in.",
  impl="stryke.metrics.shrink.shrink", short="Shrunk make rate: observed pulled toward the league zone rate by κ")
m(id="zone_ppa", name="Points per attempt in zone", abbr="PPA", category="Shot profile", formula="zone points / zone FGA", numerator="Points from the zone", denominator="Attempts",
  source=SRC_SHOT, inclusion="All attempts.", min_sample="≈50.", limitations="Excludes and-one free throws.", impl="stryke.metrics.shotprofile.profile", short="Points per shot from the zone")
m(id="ft_pts_share", name="Free-throw points share", abbr="FT PTS%", category="Shot profile", formula="FTM / total points", numerator="Made free throws", denominator="All points",
  source=SRC_PBP, inclusion="All games in scope.", min_sample="—", limitations="—", impl="stryke.metrics.shotprofile.profile", short="Share of points from the line")
# ------------------------------------------------------------------ lineups
m(id="on_ortg", name="On-court offensive rating", abbr="ORtg on", category="Lineups & matchups", formula="100 × team points while on court / team possessions while on court",
  numerator="Team points while the player is on court (running score)", denominator="Team possessions while on court (feed possession changes)", source=SRC_SEG,
  inclusion="Segments with the player on court.", min_sample="≈500 possessions (SE ≈ 5 pts/100).", limitations="Descriptive. Not an individual impact estimate.",
  impl="stryke.metrics.formulas.rating", short="Team points per 100 possessions with him on court")
m(id="on_drtg", name="On-court defensive rating", abbr="DRtg on", category="Lineups & matchups", formula="100 × opponent points while on court / opponent possessions while on court",
  numerator="Opponent points", denominator="Opponent possessions while on court", source=SRC_SEG, inclusion="As ORtg on.", min_sample="≈500 possessions.",
  limitations="Descriptive.", impl="stryke.metrics.formulas.rating", short="Opponent points per 100 possessions with him on court")
m(id="on_net", name="On-court net rating", abbr="NET on", category="Lineups & matchups", formula="ORtg on − DRtg on", numerator="—", denominator="—", source=SRC_SEG,
  inclusion="As above.", min_sample="≈500 possessions.", limitations="Descriptive; lineup and opponent dependent.", impl="stryke.metrics.players.rates_from_sums",
  short="Team net rating with him on court")
m(id="onoff_net", name="On/off net-rating difference", abbr="ON/OFF", category="Lineups & matchups", formula="NET on − NET off; off = team totals in his games minus his on-court totals",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="His team's games in scope.", min_sample="≈800 possessions each side.",
  limitations="Does not establish individual causal impact: who replaces him and whom he plays with are not controlled.", impl="stryke.metrics.players.player_summary",
  short="Team net rating with him minus without him (descriptive)")
m(id="lineup_net", name="Five-man lineup net rating", abbr="NET 5", category="Lineups & matchups", formula="100 × (pts for / poss for − pts against / poss against) over segments where exactly this five was on court",
  numerator="Points", denominator="Possessions in those segments", source=SRC_SEG, inclusion="Segments with 5 v 5; zero-length segments dropped.",
  min_sample="≈100 possessions (shown faint below).", limitations="Opponent lineup not controlled.", impl="stryke.metrics.lineups.team_lineups", short="Net rating of an exact five-man unit")
m(id="lineup_pace", name="Lineup pace", abbr="PACE", category="Lineups & matchups", formula="48 × possessions / lineup minutes", numerator="Lineup possessions", denominator="Lineup minutes",
  source=SRC_SEG, inclusion="As NET 5.", min_sample="≈50 minutes.", limitations="—", impl="stryke.metrics.formulas.pace", short="Possessions per 48 minutes")
m(id="ppp", name="Points per possession", abbr="PPP", category="Lineups & matchups", formula="points / possessions", numerator="Points", denominator="Possessions", source=SRC_SEG,
  inclusion="As NET 5.", min_sample="≈100 possessions.", limitations="—", impl="stryke.metrics.formulas.div", short="Points per possession")
m(id="oreb_pct", name="Offensive rebound percentage", abbr="OREB%", category="Lineups & matchups", formula="OREB / (team OREB + opponent DREB while on court)", numerator="Player OREB",
  denominator="Available offensive rebounds while on court", source=SRC_PBP, inclusion="Player rebounds only (team rebounds excluded from both sides).", min_sample="≈300 possessions.",
  limitations="—", impl="stryke.metrics.formulas.reb_pct", short="Share of available offensive rebounds he got")
m(id="dreb_pct", name="Defensive rebound percentage", abbr="DREB%", category="Lineups & matchups", formula="DREB / (team DREB + opponent OREB while on court)", numerator="Player DREB",
  denominator="Available defensive rebounds while on court", source=SRC_PBP, inclusion="Player rebounds only.", min_sample="≈300 possessions.", limitations="—",
  impl="stryke.metrics.formulas.reb_pct", short="Share of available defensive rebounds he got")
m(id="usg_with_without", name="Usage with / without a teammate", abbr="USG w/wo", category="Lineups & matchups",
  formula="USG% computed over segments where the player is on court with (resp. without) the teammate", numerator="Player usage events in those segments",
  denominator="Team usage events in those segments", source=SRC_SEG, inclusion="Only segments with the player on court.", min_sample="≈200 possessions each side.",
  limitations="Descriptive split; the conditional usage model (below) is the regularized estimate.", impl="stryke.metrics.lineups.teammate_on_off",
  short="His usage when a given teammate is on vs off the floor")
m(id="matchup", name="Defender matchup assignments", abbr="MATCHUP", category="Lineups & matchups", kind="observed", formula="UNAVAILABLE",
  numerator="—", denominator="—", source="Not in public play-by-play", inclusion="—", min_sample="—",
  limitations="Public liveData does not record who guarded whom. STRYKE shows opposing five-man units instead and never invents assignments.", impl="stryke.metrics.lineups.team_lineups",
  short="Not available from public data")
# ------------------------------------------------------------------ consistency
m(id="cv", name="Coefficient of variation (game values)", abbr="CV", category="Consistency", kind="observed", formula="SD of per-game values / mean (minutes-weighted mean for rates)",
  numerator="Sample standard deviation of game-level values", denominator="Mean", source=SRC_PBP, inclusion="Games with ≥ 5 minutes.", min_sample="≥ 10 games.",
  limitations="Observed dispersion only; it is not a predictive uncertainty. Rate CVs depend on minutes and opportunities.", impl="stryke.metrics.players.consistency",
  short="Game-to-game variability relative to the mean")
m(id="mad", name="Median absolute deviation", abbr="MAD", category="Consistency", kind="observed", formula="median(|x − median(x)|)", numerator="—", denominator="—", source=SRC_PBP,
  inclusion="Games with ≥ 5 minutes.", min_sample="≥ 10 games.", limitations="Robust spread; not scaled to SD.", impl="stryke.metrics.players.consistency", short="Robust spread of game values")
m(id="roll", name="Rolling 3 / 5 / 10-game mean", abbr="L3/L5/L10", category="Consistency", kind="observed", formula="Trailing mean of game values over the last k games", numerator="—",
  denominator="—", source=SRC_PBP, inclusion="Games with ≥ 5 minutes.", min_sample="—", limitations="Trailing windows lag; use with the game log.", impl="stryke.metrics.players._roll",
  short="Trailing k-game average")
m(id="thresh", name="Threshold exceedance rate", abbr="P(≥x)", category="Consistency", kind="observed", formula="share of games with value ≥ x", numerator="Games at or above x",
  denominator="Games with ≥ 5 minutes", source=SRC_PBP, inclusion="—", min_sample="≥ 10 games.", limitations="Empirical frequency, not a forecast.", impl="stryke.metrics.players.consistency",
  short="Share of games at or above a threshold")
m(id="se_mean", name="Standard error of the mean", abbr="SE", category="Consistency", kind="estimated", formula="SD / √n", numerator="—", denominator="—", source=SRC_PBP,
  inclusion="—", min_sample="≥ 10 games.", limitations="Assumes independent games.", impl="stryke.metrics.players.consistency", short="Uncertainty of the season mean from game-to-game spread")
# ------------------------------------------------------------------ lineup intelligence
m(id="start_score", name="Starter projection score", abbr="START", category="Lineup intelligence", kind="estimated",
  formula="0.55 × recency-weighted start rate (last 10 roster games, 0.8^k) + 0.25 × min(L5 minutes / 34, 1) + 0.20 × share of last 5 games on court inside the first 6:00 of Q1; OUT → removed, QUESTIONABLE → × 0.6",
  numerator="—", denominator="—", source="Reconstructed stints and boxscore starter flags; local news feed for availability", inclusion="Only games with tip before the analysis cutoff.",
  min_sample="≥ 3 team games; below 4 games the features blend with the prior competition with weight n/(n+3).", weighting="Explicit weights above; all returned with the projection.",
  limitations="Back-test on 2025-26: 87-91% of starters, 50-58% of complete fives (as-of tip, inactive list known). Projected ≠ confirmed; confirmed lineups are attributed to NBA.com / RotoWire via the news feed.",
  impl="stryke.lineup.engine.project", short="Projection score for starting; never shown as confirmed")
m(id="exp_min", name="Expected rotation minutes", abbr="xMIN", category="Lineup intelligence", kind="estimated", formula="recency-weighted mean of the last 10 played games' minutes (0.8^k), early-season blended with the prior competition",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="Played games only.", min_sample="≥ 3 games.", weighting="0.8^k recency, n/(n+3) blend.",
  limitations="Does not model blowouts or injuries beyond the feed.", impl="stryke.lineup.engine._features", short="Expected minutes from recent games")
m(id="p_q1", name="Probability of entering in Q1", abbr="P(Q1)", category="Lineup intelligence", kind="observed", formula="share of last 5 played games with a first entry before 12:00 elapsed",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="Played games only.", min_sample="≥ 3 games.", limitations="Empirical frequency.", impl="stryke.lineup.engine._features",
  short="How often he enters in the first quarter")
m(id="slot_fit", name="Position slot fit", abbr="FIT", category="Lineup intelligence", kind="estimated", formula="mean eligibility of the five assigned slots; eligibility from positions the NBA listed for the player on boxscores (PG/SG/SF/PF/C), maximized over the 120 permutations",
  numerator="—", denominator="—", source=SRC_BOX, inclusion="This season first, then prior seasons.", min_sample="—", limitations="Below 0.6 the lineup is flagged non-traditional and slots are a best fit, not a claim.",
  impl="stryke.lineup.engine.assign_slots", short="How well the five map onto PG-C slots")
# ------------------------------------------------------------------ conditional models (section 19)
m(id="cond_usage", name="Conditional usage probability", abbr="P(use)", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="P(player j ends the possession | offensive five, defensive five, game state) = softmax over the five of u_j + β·x_j; x_j = teammate composition (sum / max of teammates' shrunk usage, number of high-usage teammates, best handler AST/min, spacing = mean 3PAr×3P%, rim share, OREB rate), defensive personnel (tov_force, foul_give, rim_prevent, three_prevent lineup means + team tov_force), game state (period≥4, |diff|≤5, |diff|≥16, late Q4, last 30 s), role interactions (own usage × best handler, own rim share × rim_prevent); u_j per-player intercepts with L2 toward the league mean, or toward the previous competition's u_j when a validated prior strength > 0",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Possessions with a usage event and 5 v 5 lineups; trained inside the season / competition.", min_sample="Any (regularized); the response carries the observed on-court usage next to the model value.",
  weighting="L2 on player intercepts (λ=5·(1+prior strength)) and context slopes (λ=1); Adam on the conditional-logit likelihood; training defensive indices are expanding-window (each game sees only earlier games).",
  limitations="Teammate interaction is learned through composition features, not exact 5-man memorization (sparse). Uncertainty: sd of u_j from the inverse-Hessian diagonal (epistemic). Holdout calibration incl. an unseen-lineup subset is in models/status.",
  impl="stryke.models.usage.UsageModel", short="Who ends this possession, given the ten on court")
m(id="cond_zone", name="Conditional shot-zone distribution", abbr="P(zone)", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="P(zone | player, offensive five, defensive five, state) = softmax over 6 primary zones of a_jz + γ_z·x; a_jz = log Dirichlet-multinomial posterior of his zone shares (prior = league distribution × κ=60, plus previous-competition counts × validated prior strength); x = defensive PREVENT indices (rim, three; player and team), defensive LOWER indices (rim, three), teammate spacing / best handler / rim share, usage intensity, game state, own rim share × rim_prevent. Within-zone distance = empirical quantiles of his attempts.",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="All attempts in scope with 5 v 5 lineups.", min_sample="Any (shrunk); observed shares shown alongside.",
  weighting="Dirichlet prior κ = 60 attempts; context slopes by penalized multinomial logistic regression.", limitations="Defensive personnel enters through two lineup indices, not identities.",
  impl="stryke.models.selection.SelectionModel", short="Where the shot comes from, given the context")
m(id="cond_make", name="Conditional make probability (expected FG%)", abbr="xFG%", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="logit P(make) = league SURFACE f(distance, angle, zone, mechanics class, is3) + player ABILITY offset o_j(zone family) + δ·CONTEXT; context = defensive personnel PREVENT and LOWER indices (rim/paint/mid for 2-pt, three for 3-pt; player and team), defensive tov_force, teammate composition (usage sum/max, handler, spacing, rim share, OREB), usage intensity, fatigue (seconds played so far, back-to-back, previous-game minutes), game state; f = penalized logistic regression on hinge bases of distance (knots 2–27 ft) and |angle|; o_j = empirical-Bayes offset per player × family (κ by method of moments; prior mean = surface expectation, shifted by the previous competition's offset at a validated strength)",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="All attempts in scope.", min_sample="Any; interval widens with few attempts.",
  weighting="L2 on surface (λ=1) and context (λ=2) coefficients; beta-binomial shrinkage for offsets; training defensive indices are expanding-window.", limitations="No defender distance, assignments or shot clock in the data. The level that validates best out of sample (league / player / full) is reported with the fit; context adds little beyond player ability on a full season. Uncertainty: offsets have a Beta posterior sd, slopes an inverse-Hessian sd (epistemic only).",
  impl="stryke.models.make.MakeModel", short="Probability this shot goes in, given who, where and against whom")
m(id="xpts", name="Expected points per attempt", abbr="xPPA", category="Conditional models", kind="estimated", version=MODEL_VERSION, formula="xFG% × shot value (2 or 3)",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="—", min_sample="—", limitations="Excludes and-one free throws.", impl="stryke.models.make.MakeModel",
  short="Expected points of the attempt")
m(id="actual_minus_expected", name="Actual minus expected efficiency", abbr="A−xFG", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="observed FG% − mean xFG% over the same attempts", numerator="—", denominator="—", source=SRC_SHOT, inclusion="—", min_sample="≈50 attempts.",
  limitations="Residual shooting above the model; regresses with sample.", impl="stryke.models.make.MakeModel", short="Shooting above or below the model's expectation")
m(id="hot_zone", name="Hot-zone rating", abbr="COLD/NEUTRAL/HOT/LETHAL", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="z = (adjusted zone PPA − league zone PPA) / posterior SD of the player's zone PPA; LETHAL if z ≥ 2 and n ≥ 25, HOT if z ≥ 1, COLD if z ≤ −1, NEUTRAL otherwise; INSUFFICIENT if n < 8",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="Adjusted PPA from the empirical-Bayes zone FG%.", min_sample="8 attempts to rate, 25 for LETHAL.",
  limitations="A rating is evidence relative to the league baseline in that zone, not raw FG%; thresholds are documented constants.", impl="stryke.models.zones.rate_zone",
  short="Evidence-based zone rating vs league baseline")
m(id="calibration", name="Model calibration (chronological holdout)", abbr="CAL", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="Train on games before the split date, score games after: log loss, Brier score and reliability bins vs baselines (league rate; player-only)",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="Holdout games never enter the fit.", min_sample="—", limitations="Preseason and regular season are evaluated separately.",
  impl="stryke.models.calibration.run", short="Out-of-sample scoring of the conditional models")


# ------------------------------------------------------------------ Phase II: defence, possessions, distributions, dependency, Machine
m(id="def_prevent", name="Defensive attempt suppression (PREVENT)", abbr="PREVENT", category="Defensive personnel", kind="estimated", version=MODEL_VERSION,
  formula="per defender d: log( share of opponent FGA from the zone (rim / three) while d is on court / league share ), shrunk toward the league with κ (method of moments); lineup value = mean of the five; team value = same at team level (κ/4)",
  numerator="Opponent rim (three) attempts while on court", denominator="Opponent FGA while on court", source=SRC_SEG, inclusion="All opponent attempts while the defender is on court; expanding-window for training rows.",
  min_sample="≈300 attempts faced for the data to carry half the weight.", limitations="A personnel effect, not an assignment: public play-by-play has no defender matchups. Not causal.", impl="stryke.models.defense.DefenseModel",
  short="Does this defender's presence reduce rim / three attempts?")
m(id="def_lower", name="Defensive accuracy suppression (LOWER)", abbr="LOWER", category="Defensive personnel", kind="estimated", version=MODEL_VERSION,
  formula="per defender d: logit( opponent FG% allowed in the zone while on court ) − logit( league FG% in the zone ), shrunk toward the league (κ by method of moments); rim, paint, mid, three separately",
  numerator="Opponent makes in the zone while on court", denominator="Opponent attempts in the zone while on court", source=SRC_SEG, inclusion="As PREVENT.",
  min_sample="≈350 rim attempts faced; the between-defender spread of opponent 3P% is undetectable (κ at its cap), so three_lower stays near 0.", limitations="Personnel effect; not causal; no contestedness data.", impl="stryke.models.defense.DefenseModel",
  short="Does this defender's presence lower opponent accuracy?")
m(id="def_pressure", name="Turnover pressure, foul generation, defensive rebounding", abbr="TOV/FOUL/DREB", category="Defensive personnel", kind="estimated", version=MODEL_VERSION,
  formula="logit( opponent possessions ending in a turnover | FT trip ) − logit( league ), and logit( defensive rebounds / opponent misses ) − logit( league ), per defender while on court, shrunk (κ by method of moments)",
  numerator="Opponent turnovers / FT trips / defensive rebounds while on court", denominator="Opponent possessions / opponent misses while on court", source=SRC_SEG, inclusion="As PREVENT.",
  min_sample="≈600 possessions faced.", limitations="Personnel effect; not causal.", impl="stryke.models.defense.DefenseModel", short="Turnovers forced, fouls given, misses secured — personnel effects")
m(id="poss_outcome", name="Possession outcome probabilities", abbr="P(outcome)", category="Possession intelligence", kind="estimated", version=MODEL_VERSION,
  formula="P(terminal action ∈ {FGA, FT trip, turnover} | offensive five, defensive five, state) = softmax(W x + b); x = offensive composition (mean TOV / FT-trip rate per usage event, OREB rate, spacing, best handler), defensive personnel + team indices (tov_force, foul_give, …), game state; L2 (λ=1)",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Possessions with a usage event and 5 v 5 lineups; an OREB continuation keeps the possession open, so only the terminal action counts.",
  min_sample="Any (regularized).", limitations="The FG result is the make model's; holdout log loss vs league rates is in models/status (small but consistent gain).", impl="stryke.models.possession.PossessionModel",
  short="Will this possession end in a shot, a trip to the line, or a turnover?")
m(id="p_oreb", name="Offensive-rebound continuation probability", abbr="P(OREB|miss)", category="Possession intelligence", kind="estimated", version=MODEL_VERSION,
  formula="P(offence rebounds a missed FGA | offensive composition OREB rate, defensive dreb index, team dreb, zone of the miss) — penalized logistic regression", numerator="Possessions with a miss that continued via OREB",
  denominator="Possessions with a missed FGA", source=SRC_SEG, inclusion="Zone = first missed attempt of the possession.", min_sample="Any.", limitations="Team-level attribution; no box-out data.", impl="stryke.models.possession.PossessionModel",
  short="Chance a miss from here is rebounded by the offence")
m(id="poss_duration", name="Possession duration", abbr="DUR", category="Possession intelligence", kind="observed", formula="end − start of the reconstructed possession in game seconds; quantiles (10/25/50/75/90) by terminal outcome",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Possessions between 0 and 40 s.", min_sample="—", limitations="Includes dead-ball time inside the possession (free throws).", impl="stryke.models.possession.PossessionModel",
  short="Seconds per possession, by how it ended")
m(id="xppp", name="Expected points per possession", abbr="xPPP", category="Possession intelligence", kind="estimated", version=MODEL_VERSION,
  formula="xPPP = [ P(FGA) · Σ_j P(use_j) · Σ_z P(z|j) · P(make|j,z) · value_z + P(FT trip) · 2 · FT%_lineup ] / (1 − c), c = Σ P(use_j)·P(FGA)·P(z|j)·(1−P(make))·P(OREB|miss, z) (closed-form geometric continuation)",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Composition of the usage, selection, make, outcome and continuation models for one state.", min_sample="—",
  limitations="And-one free throws and defensive technicals are not in the composition; pregame RMSE vs observed team PPP is in the validation results.", impl="stryke.models.service.infer_state",
  short="Model-expected team points for one possession in this state")
m(id="shot_difficulty", name="Shot difficulty index", abbr="DIFF", category="Shooting distributions", kind="estimated", version=MODEL_VERSION,
  formula="(league-surface expected points of the attempt − league mean expected points) / league sd; surface only (distance, angle, zone, mechanics, is3), no player, no defence", numerator="—", denominator="—",
  source=SRC_SHOT, inclusion="Every attempt with a location.", min_sample="—", limitations="Shot quality as the league shoots it; contestedness unavailable. < 0 = harder than average.", impl="stryke.models.make.MakeModel.difficulty",
  short="How hard this attempt is for a league-average shooter")
m(id="fg_decomposition", name="Decomposition of observed FG% vs league", abbr="SEL/ABL/CTX/RES", category="Shooting distributions", kind="estimated", version=MODEL_VERSION,
  formula="observed − league = selection (mean surface p over his attempts − league FG%) + ability (mean player-level p − mean surface p) + context (mean full p − mean player-level p) + residual (observed − mean full p)",
  numerator="—", denominator="—", source=SRC_SHOT, inclusion="The player's attempts in scope.", min_sample="≈100 attempts for the residual to be informative.", limitations="Context is a modelled personnel/lineup/state effect, not a causal matchup effect.",
  impl="stryke.models.make.MakeModel.decompose", short="Why his FG% differs from the league: shots taken, ability, context, luck")
m(id="hist_quartiles", name="Historical per-game shooting distribution", abbr="Q1/Q3", category="Shooting distributions", kind="observed",
  formula="per-game FG% over games with ≥ 3 attempts in the family: mean, median, Q1, Q3, IQR, SD, variance", numerator="—", denominator="—", source=SRC_SHOT, inclusion="Games with ≥ 3 qualifying attempts.",
  min_sample="≥ 3 games (≥ 10 to read the quartiles).", limitations="Describes past game outcomes; it is NOT an interval for his true probability (see credible) nor for a future stretch (see predictive).",
  impl="stryke.metrics.distributions.historical", short="Spread of his past per-game shooting")
m(id="credible_interval", name="Credible interval of the make probability", abbr="CrI", category="Shooting distributions", kind="estimated", version=MODEL_VERSION,
  formula="Beta(k + κ·p̄, n − k + κ·(1 − p̄)) posterior of his family make probability; p̄ = surface expectation over his attempts; 90% equal-tailed interval", numerator="—", denominator="—",
  source=SRC_SHOT, inclusion="His attempts in the family.", min_sample="Any; the interval states the uncertainty.", limitations="Parameter (epistemic) uncertainty only.", impl="stryke.metrics.distributions.credible",
  short="Where his underlying make probability plausibly is")
m(id="predictive_interval", name="Predictive interval for future shooting", abbr="PrI", category="Shooting distributions", kind="estimated", version=MODEL_VERSION,
  formula="Beta-Binomial: draw p from the posterior, draw makes ~ Binomial(n_future, p); 80% interval of makes / n_future and P(FG% ≥ threshold)", numerator="—", denominator="—", source=SRC_SHOT,
  inclusion="—", min_sample="—", limitations="Parameter + binomial uncertainty; assumes the same mix of attempts. Holdout coverage of the 80% interval is in models/status (≈0.87: slightly conservative).",
  impl="stryke.metrics.distributions.predictive", short="What his FG% over the next n attempts could be")
m(id="dependency_scenario", name="Dependency scenario (what changes when the context changes)", abbr="Δ", category="Dependency intelligence", kind="estimated", version=MODEL_VERSION,
  formula="For a base state and a variation (swap a teammate / defender, change period, clock, score): modelled P(use), P(FGA/TOV/FT), zone shares, xFG% by zone, xPPA, team xPPP, P(OREB continuation) and their differences; 90% epistemic intervals from 200 parameter draws (usage intercepts ~ N(û, sd), zone shares ~ Dirichlet, make logits ~ N)",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Observed support (possessions with this exact offence / defence / both) is returned next to every estimate.", min_sample="—",
  limitations="Modelled responses, not causal effects; an unsupported scenario is still an estimate from shared parameters, which is why the support counts are shown.", impl="stryke.models.dependency.scenario",
  short="How the model's estimates move when one thing changes")
m(id="within_player_corr", name="Within-player correlations", abbr="r", category="Dependency intelligence", kind="estimated", formula="game-level values demeaned per player (players with ≥ 15 games of ≥ 12 min), Pearson r; Fisher-z shrunk by n/(n+50) with a 95% interval",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="—", min_sample="≥ 50 player-games per pair.", limitations="Within-player co-movement, not causation; usage shares are compositional.", impl="stryke.models.dependency.correlations",
  short="How a player's usage, efficiency and turnovers move together game to game")
m(id="machine_v1", name="Machine inference interface v1", abbr="MACHINE", category="Dependency intelligence", kind="estimated", version=MODEL_VERSION,
  formula="POST /api/machine/v1/infer: for each state (offensive five, defensive five, period, clock, score) the coherent set {usage distribution, outcome probabilities, zone distribution, make probability per zone, OREB continuation, FT%, turnover / FT-trip rates, duration quantiles, xPPP} with epistemic sds, model version and training cutoff; cached by lineups + bucketed state",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Served from the bundle fitted through meta.train_through.", min_sample="—", limitations="STRYKE does not run the simulation; Machine samples the aleatoric part.", impl="stryke.models.machine.infer",
  short="Typed, versioned probabilities for the possession-level simulator")
m(id="pregame_test", name="Pregame acceptance test", abbr="PREGAME", category="Conditional models", kind="estimated", version=MODEL_VERSION,
  formula="Bundle fitted through the window start; for each game only pre-tip information (projected starters with as_of = tip, inactive list) → team xPPP vs observed PPP (RMSE vs league-mean baseline), usage log loss vs baseline, zone and FG log loss vs league, 80% predictive-interval coverage; persisted per run",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Games in the window with five projected starters on both sides.", min_sample="—", limitations="Projected (not actual) lineups make this a true pregame test; actual minutes distribution is not predicted.",
  impl="stryke.models.validation.pregame_test", short="Out-of-sample pregame prediction check on real games")
# ------------------------------------------------------------------ Autonomous learning & model optimisation
m(id="auto_architecture", name="Autonomous learning architecture", abbr="AUTO", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="Five components: (1) unsupervised discovery of player archetypes and drift (PCA + k-means on shrunk behaviour vectors), (2) feature learning = the shrunk player / lineup / defensive-personnel representations that generalize to unseen fives (no neural embeddings: not justified by the data size), (3) supervised probabilistic models (usage, selection, make, possession outcome, OREB continuation, duration, FT%, starting five, minutes, substitutions), (4) automated optimisation (random search over regularisation, prior strength, Dirichlet κ, surface / context penalties with chronological validation), (5) continuous adaptation (online layer of baselines + defensive indices after every verified game; scheduled retraining)",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Learning, validation and deployment are separate steps; a newer model is never deployed because it is newer.", min_sample="—",
  limitations="Runs on one machine; training is serialized; live inference reads immutable bundles so training never blocks it.", impl="stryke.learning.supervisor.run_cycle", short="How STRYKE learns, validates and deploys on its own")
m(id="auto_lifecycle", name="Training lifecycle (12 steps)", abbr="LIFECYCLE", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="data arrival (schedule finals not in the store → ingest) → verification (minutes / points / 5v5 checks; failures excluded from training) → feature update (online baselines + defensive indices on the champion) → drift (player usage z, zone Jensen-Shannon, team structure; predictive rolling log loss) → decision (no champion | ≥10 new games | predictive degradation | weekly) → challenger (service.fit with chronological holdout) → forward backtest (champion vs challenger on games after the champion's cutoff, game-clustered bootstrap) → calibration (ECE, coverage, serve levels) → promotion rule → atomic publish → monitoring (per-game scoring) → rollback (rolling degradation vs baselines)",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="State persisted in STATE/learning/supervisor.json; survives restarts; daily window configurable.", min_sample="—",
  limitations="Scheduled work shares the Mac's CPU; jobs are cancellable and resumable at step granularity.", impl="stryke.learning.supervisor.run_cycle", short="What happens automatically after each game")
m(id="auto_promotion", name="Champion / challenger promotion rule", abbr="PROMOTE", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="promote iff (no champion and holdout ECE ≤ 0.03) or (forward games ≥ 20 and for make, usage and zone: mean(ll_challenger − ll_champion) ≤ 0 with 95% game-clustered bootstrap CI upper bound < 0.0005, and holdout ECE ≤ 0.03); inconclusive evidence keeps the champion; every decision is recorded with both evaluations",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Forward games are a true shadow test: they were never used to fit the champion.", min_sample="20 forward games",
  limitations="A marginal improvement on one holdout is not promoted; the challenger waits for more forward evidence.", impl="stryke.learning.supervisor.decide_promotion", short="A challenger replaces the champion only with out-of-sample proof")
m(id="auto_rollback", name="Rollback rule", abbr="ROLLBACK", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="restore the previous bundle when the champion's rolling (last 30 games) log loss is worse than its baseline for make (league rate), usage (player shares + 0.002) or zone (league distribution), with at least 20 monitored games",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Monitoring rows are the champion's scores on games that arrived after it was trained.", min_sample="20 games", limitations="—", impl="stryke.learning.supervisor.run_cycle", short="When a deployed model is withdrawn automatically")
m(id="auto_hpo", name="Hyperparameter optimisation", abbr="HPO", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="random search (seeded) over usage {λ_u ∈ 2…20, λ_β ∈ 0.3…3}, selection {κ ∈ 30…240, λ_γ ∈ 0.5…8}, make {λ_surface ∈ 0.3…3, λ_ctx ∈ 0.5…32, κ multiplier ∈ 0.5…2}, possession {λ ∈ 0.3…10}; objective = holdout log loss of the chronological split; a tuned configuration is used only if it beats the default on that holdout",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Same training / holdout dates as the bundle's calibration.", min_sample="—", limitations="Small budget per model (4–6 trials) to stay practical on a laptop; the optimum is then re-validated by the forward test before promotion.", impl="stryke.learning.optimize.search",
  short="How regularisation and prior strengths are tuned without in-sample fitting")
m(id="auto_priors", name="Historical priors and recency", abbr="PRIOR", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="previous regular season's player parameters enter as prior means (usage intercepts, make offsets) or pseudo-counts (zone shares) with a strength chosen per model on the current competition's holdout (grid 0 / 0.5 / 1 / 2); the online layer uses expanding-window baselines so recent games enter immediately; no single recency constant is shared across statistics",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Preseason and regular season are never pooled; competition-aware priors only.", min_sample="—", limitations="Recency decay within a season is not yet modelled beyond the online refresh.", impl="stryke.models.service.fit",
  short="How last season informs this season, by a validated amount")
m(id="auto_drift", name="Drift detection", abbr="DRIFT", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="player usage: z = (recent share − baseline) / binomial sd; zone mix: Jensen–Shannon divergence between recent zone counts and the model's shares (≥ 30 attempts); team defence: log rim-share ratio vs the bundle's team index (≥ 300 attempts); predictive: rolling per-game log loss of the champion vs its baselines",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Flags: |z| ≥ 2.5 or JS > 0.05 or |Δ rim prevent| > 0.15.", min_sample="—", limitations="Data drift is reported separately from predictive degradation; only the latter triggers rollback.", impl="stryke.learning.drift.player_drift",
  short="How changes in player and team behaviour are detected")
m(id="auto_unsupervised", name="Unsupervised archetypes", abbr="ARCHETYPE", category="Autonomous learning", kind="estimated", version=MODEL_VERSION,
  formula="feature vector per player (≥150 min): shrunk usage, FGA/TOV/FT per usage event, AST/min, 3PAr, 3P%, rim share, OREB rate, six zone shares; standardized → PCA(4) → k-means with k ∈ 4…8 chosen by inertia + k·d·log n penalty; cluster = archetype with mean features and zone mix",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="Descriptive; a candidate prior for sparse players, retained only if it improves the holdout.", min_sample="30 players", limitations="Clusters are not outcome predictions.", impl="stryke.learning.unsupervised.archetypes",
  short="Player types discovered from behaviour, not labels")
m(id="joint_starting_five", name="Joint starting-five probability", abbr="P(five)", category="Lineup intelligence", kind="estimated", version=MODEL_VERSION,
  formula="candidate fives = 5-subsets of the top-9 available candidates; value(five) = Σ projection scores + 0.35 × slot fit − 0.6 × slots nobody can play; P(five) = softmax(T × value); T calibrated so mean P(top five) ≈ observed exact-five hit rate (chronological, as-of tip); marginal P(start_j) = Σ P(five ∋ j); confirmed lineups get 0.97",
  numerator="—", denominator="—", source=SRC_BOX, inclusion="Availability from the inactive list / news feed; positions from NBA-listed positions.", min_sample="≥ 3 team games", limitations="Alternatives beyond the top eight fives are not shown.", impl="stryke.learning.rotation.joint_starting_five",
  short="Probability of each legal starting five, not five independent picks")
m(id="minutes_distribution", name="Minutes distribution reconciled to 240", abbr="xMIN240", category="Lineup intelligence", kind="estimated", version=MODEL_VERSION,
  formula="expected minutes per available player from the rotation features, capped at 42, scaled to sum to 240 regulation minutes; sd = dispersion of the player's last 10 minute totals; the scaling induces the negative correlation among teammates' minutes",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="Available players only; overtime added by Machine.", min_sample="3 recent games for a player sd", limitations="Blowouts and foul trouble are not modelled explicitly.", impl="stryke.learning.rotation.minutes_distribution",
  short="Expected minutes that add up to a game")
m(id="rotation_eval", name="Rotation evaluation after each game", abbr="ROT-EVAL", category="Lineup intelligence", kind="observed", version=MODEL_VERSION,
  formula="for both teams, with as_of = tip and the inactive list: exact-five hit, starters matched, P(top five), marginal start log loss, minutes MAE, 80% minutes coverage; aggregated in the Auto Learning page",
  numerator="—", denominator="—", source=SRC_BOX, inclusion="Chronological replay only.", min_sample="—", limitations="—", impl="stryke.learning.rotation.evaluate_game", short="How good the lineup predictions actually were")
m(id="machine_bundles", name="Versioned inference bundles and pinning", abbr="BUNDLE", category="Dependency intelligence", kind="estimated", version=MODEL_VERSION,
  formula="every fit is stored immutably as MODELS/bundles/<bundle_id>; published.json is an atomic pointer per scope; POST /api/machine/v1/infer without bundle_id serves the champion and returns its id, with bundle_id it serves exactly that bundle for the whole call, so Machine pins one bundle per simulation run; a promotion changes the pointer only",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="validation_status = validated (champion) | pinned | legacy", min_sample="—", limitations="Bundles are never deleted automatically.", impl="stryke.models.machine.infer",
  short="Machine never mixes model versions inside a run")

# ------------------------------------------------------------------ Historical data, time travel & zero-leakage validation
m(id="hist_coverage", name="Historical data coverage and sources", abbr="ARCHIVE", category="Historical & time travel", kind="observed", version=MODEL_VERSION,
  formula="2019-20 → current: NBA liveData mirror (boxscore + play-by-play with coordinates, substitutions, event wallclock `timeActual`, correction stamp `edited`, possession team); 2015-16 → 2018-19: ESPN site API summaries (plays with coordinates in feet from the basket, substitutions, free throws, ESPN event wallclock; no NBA area labels, no possession field, no correction stamps). Canonical ids: NBA gameId / personId; ESPN games E<yy><stype><espn id>, ESPN athletes mapped by the news feed or an unambiguous name match, else 9e9 + espn id",
  numerator="—", denominator="—", source="see formula", inclusion="Regular season, play-in, playoffs, preseason kept separate; absent ids and failed fetches recorded per season in the ingestion checkpoint.",
  min_sample="—", limitations="stats.nba.com is unreachable here, so GameRotation / official rotation data are not used; ESPN play-by-play has occasional missing plays (per-game box vs play-by-play mismatches are kept as flags, the box is authoritative for totals).",
  impl="stryke.ingest.historical.HistoricalJob", short="What was imported from where, 2015-16 onward")
m(id="pit_modes", name="Point-in-time knowledge modes (replay integrity)", abbr="PIT", category="Historical & time travel", kind="estimated", version=MODEL_VERSION,
  formula="completed_game: a game is eligible once its last event wallclock (tip when the feed has none) < cutoff and it is final in the store (default; a game in progress at the cutoff is excluded); strict: final_at + 30 min ≤ cutoff where final_at = wallclock of the game's last event (games without one are excluded); reconstructed_intragame: in-progress events eligible when wallclock + 45 s ≤ cutoff; retrospective: no cutoff, modern data and bundle, diagnostic only",
  numerator="—", denominator="—", source="games.final_at, events.time_actual", inclusion="Every historical answer carries the mode, the cutoff, the max eligible observation time and the assumptions.",
  min_sample="—", limitations="No historical publication logs exist for either feed, so no mode is certified zero-leakage; eligibility is derived from archived event wallclocks (event time), which bounds availability from below.",
  impl="stryke.metrics.pit", short="Which observations a historical cutoff may see, and why it is not a certification")
m(id="temporal_metadata", name="Temporal metadata per record", abbr="TIME", category="Historical & time travel", kind="observed", version=MODEL_VERSION,
  formula="event time = game clock position (elapsed_s) + event wallclock (`time_actual`); source correction time = `edited` (liveData only); first observed / ingested = games.fetched_at / ingested_at; finalization = games.final_at; a re-ingest replaces the game's rows atomically under a new engine_version and logs it in ingest_log (corrections are new versions, the raw feed copy is kept as fetched)",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="—", min_sample="—", limitations="Effective times for rosters / injuries are not available historically (the news feed starts in 2026).", impl="stryke.store.db.upsert_results",
  short="Event vs publication vs ingestion vs correction time")
m(id="cutoff_bundles", name="Cutoff-eligible model bundles", abbr="CUTOFF", category="Historical & time travel", kind="estimated", version=MODEL_VERSION,
  formula="a historical inference at cutoff T may only use a bundle whose knowledge cutoff (lineage.cutoff) is <= T, or, for full-season bundles, whose last eligible observation (max(final_at, tip) of its training games) is < T — timestamp-precise, so earlier games on the same day count; the registry resolves the newest such bundle, or a reproducible cutoff bundle is trained with Scope(as_of=T) (prior = previous season's bundle, itself older than T); a pinned bundle trained later is rejected (HTTP 409); retrospective=true allows a modern bundle and labels the answer",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Bundle keys carry the cutoff date (season_stype@YYYY-MM-DD).", min_sample="—", limitations="Hyperparameters inside a cutoff fit are chosen on the last 20% of pre-cutoff games (nested), never on the evaluation window.",
  impl="stryke.models.service.eligible_bundle", short="No model trained past the cutoff is ever served for it")
m(id="rolling_pit", name="Rolling statistics at a cutoff", abbr="ROLL-PIT", category="Historical & time travel", kind="derived", version=MODEL_VERSION,
  formula="every player / team / lineup statistic is a sum over games satisfying the knowledge mode's eligibility at the cutoff; last-N windows rank those games by date descending; previous-season values come from a separate scope; nothing after the cutoff enters any denominator",
  numerator="—", denominator="—", source=SRC_PBP, inclusion="The same Scope object drives every query, so the page, the models and the Machine interface agree.", min_sample="—", limitations="—", impl="stryke.metrics.scope.Scope.game_where",
  short="Season-to-date and last-N windows that stop at the cutoff")
m(id="walkforward", name="Walk-forward training and nested validation", abbr="WALK", category="Historical & time travel", kind="estimated", version=MODEL_VERSION,
  formula="for cutoffs c_k every step_days from the season start + warmup: fit a cutoff bundle on games before c_k (prior = previous season's full bundle), score games in [c_k, c_{k+1}); log loss per window vs league / uniform baselines, shot-weighted summary; the prior strength chosen in each fit is the learned season-to-season transfer",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Cold-start windows (too little pre-cutoff data) are labelled and scored with the league rate from pre-cutoff games only.", min_sample="—",
  limitations="Era effects enter through the chained priors and per-fit strengths, not through an explicit era model.", impl="stryke.historical.walkforward.run", short="How the models would have learned through a season")
m(id="hist_backtest", name="Historical pregame / in-game backtests", abbr="BACKTEST", category="Historical & time travel", kind="estimated", version=MODEL_VERSION,
  formula="pregame: cutoff = tip, lineup input = projected starters (as-of tip + inactive list; eventual starters stored only as targets), bundle = newest trained before the cutoff (or trained on demand), xPPP and player probabilities vs the actual game; in-game: state reconstructed from events up to the chosen elapsed time, cutoff = last event wallclock + 45 s, prediction vs the remainder of the game; every row carries an audit record (prediction time, feature cutoff, training cutoff, bundle, max eligible observation, integrity mode, exclusions)",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="Persisted under state/backtests.", min_sample="—", limitations="Machine's full-game simulation is run by Machine; STRYKE records the inputs and the possession-level comparison.", impl="stryke.historical.backtest.pregame",
  short="Historical predictions with only pre-cutoff information, persisted with audits")
m(id="leakage_tests", name="Leakage detection tests", abbr="LEAK", category="Historical & time travel", kind="observed", version=MODEL_VERSION,
  formula="future-game mutation (alter a later game's shots and box → earlier-cutoff prediction and refit unchanged), future-lineup mutation, future-model rejection (409), season-average contamination (cutoff feature equals a manual pre-cutoff sum), strict-mode exclusion of games without finalization time, cross-season prior check, lineup-hindsight separation (projected vs eventual starters)",
  numerator="—", denominator="—", source="tests/test_leakage.py", inclusion="Run on a temp store of real games.", min_sample="—", limitations="Passing tests demonstrate compliance with the defined cutoff rules; they cannot prove historical publication times.", impl="stryke.historical.backtest.pregame",
  short="Automated look-ahead checks, and what they do not prove")
m(id="machine_historical", name="Machine historical inference contract", abbr="MACHINE-PIT", category="Historical & time travel", kind="estimated", version=MODEL_VERSION,
  formula="POST /api/machine/v1/infer with cutoff (ISO), mode, optional bundle_id (rejected if trained past the cutoff), retrospective flag; the response adds bundle_id, train_through, calibration_train_through, max_eligible_observation, knowledge_mode, replay_integrity (assumptions, certified=false), validation_status, data_freshness, lineage",
  numerator="—", denominator="—", source=SRC_SEG, inclusion="unsupported-state responses when no eligible bundle exists.", min_sample="—", limitations="—", impl="stryke.models.machine.infer", short="Timestamp-specific inference with provenance")


# ------------------------------------------------------------------ Advanced statistical intelligence (feature engine)
# Bridged from stryke.features.registry so the methodology page, the Abbr tooltips and the feature info-icons share
# one definition per feature. Edit the feature registry, not this block.
from ..features import registry as _feat  # noqa: E402

for _f in _feat.FEATURES:
    m(id=_f["id"], name=_f["name"], abbr=_f["abbr"], category="Advanced intelligence" if _f["family"] in "ABCD" else "Adaptive & discovered statistics",
      kind={"observed": "observed", "reconstructed": "derived", "inferred": "estimated"}.get(_f["provenance"], "derived"), version=_f["version"],
      formula=_f["equation"], numerator=_f["numerator"], denominator=_f["denominator"], source=", ".join(_f.get("sources", [])) + " (point-in-time frames, stryke.features.frames)",
      inclusion="Games eligible under the Scope (season / competition / as-of cutoff / knowledge mode); contexts: " + ", ".join(_f.get("contexts", [])) if _f.get("contexts") else "Games eligible under the Scope (season / competition / as-of cutoff / knowledge mode).",
      min_sample="Quality flags: insufficient / low / moderate / high from the eligible denominator; intervals widen for small samples.",
      limitations=_f["limitations"], impl=_f["impl"], short=_f["definition"], provenance=_f["provenance"], unit=_f["unit"], representations=_f.get("representations"), historical_from=_f.get("historical_from"))


CATEGORIES = []
for x in METRICS:
    if x["category"] not in CATEGORIES:
        CATEGORIES.append(x["category"])


def by_id() -> dict[str, dict]:
    return {x["id"]: x for x in METRICS}
