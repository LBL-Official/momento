# NCAAB SM V1, model half: `ncaab-machine-mcs1/1.0.0`

Status 2026-12-02. Research only; submits nothing; touches no NBA system (`machine/`, `stryke/`, `momento-nba-001`, `momento-live`) and
no cloud resource (one read-only copy of the STRYKE-NCAAB store from momento-hz-1 to the Mac). Everything below is **2026-27 data only**
(standing rule). Sample is small: one month, mostly non-conference, 10 conference games. Read the limits first.

## Verdict in five lines

1. The model is a real, sha256-locked release with hierarchical team + conference effects, a fitted home term, college duration quantiles
   and a measured pace residual. 46 ncaab/machine tests pass (11 new).
2. On 677 chronological, never-tuned-on games (2026-11-18 to 11-30) it **beats a no-team-information baseline clearly** on total, margin and win.
3. It is **worse than the pre-tip DraftKings line on total (CRPS +0.44, CI [+0.15, +0.73])** and slightly worse on margin
   (+0.29 [-0.08, +0.67]); win probability is statistically indistinguishable from the market (Brier +0.005 [-0.010, +0.019]).
4. **Totals run 4.6 points low** (scoring efficiency rose across November; the locked drift prior did not track it). Pace is unbiased (68.33 vs 68.32).
5. No edge is claimed. Not a trading input.

## What was fit

Data: STRYKE-NCAAB store copied from hz-1 (`/var/lib/momento/ncaab/stryke/db`, snapshot of 2026-12-01 14:42), 1,715 games, 1,632 completed
and usable for 2026-11-01..11-30 (one defective feed dropped: possessions < 45 per team). Team rows and possession timings are rebuilt
from the plays by `ncaab_machine/possessions.py` (checked against ESPN box scores: FGA/3PA/FTA/TOV/FGM/points agree to 0.01-0.03 per
team-game; offensive rebounds are counted differently on purpose).

**Estimator `ncaab-estimation-1.0.0`** (`estimation.py`, `fit`): per rate (make2, make3, tov, ft_trip, oreb, ftp) a ridge-penalised binomial
GLM, `logit p = level(block) + home*h + off[team] + def[opp] + conf_off[conf] + conf_def[conf]`, Gaussian priors, Laplace posterior sds
(used by epistemic sampling). Conference = ESPN D1 conference, or `NONE` for non-D1 opponents (an unseen team falls back to `NONE`).
League level is a 3-day random walk and a forecast uses the **latest block** (carry-forward, never an extrapolated trend). Pace: regulation-equivalent
log possessions per team = level + pace[team] + pace[opp], same drift treatment. The old closed-form fit stays as `fit_closed_form`.

**Hyperparameters were chosen on the DEV block only** (games <= 2026-11-17, 955 games), rolling-origin held-out binomial log-loss,
`tools/v1/tune_dev.py`, output `~/MomentoArchive/ncaab/machine/v1/dev_tuning.json`:

| rate | team prior sd | conference prior sd | drift sd/3 days | held-out log-loss without / with conference level |
|---|---|---|---|---|
| make2 | 0.15 | 0.2 | 0.005 | 0.68957 / 0.68647 |
| make3 | 0.03 (grid floor) | 0.1 | 0.005 | 0.63273 / 0.63271 (no detectable 3-point team skill) |
| tov | 0.15 | 0.1 | 0.06 | 0.47195 / 0.47140 |
| ft_trip | 0.15 | 0.1 | 0.005 | 0.39228 / 0.39207 |
| oreb | 0.15 | 0.2 | 0.03 | 0.63730 / 0.63469 |
| ftp | 0.08 | 0.1 | 0.03 | 0.60303 / 0.60285 |

Pace prior sd 0.05, pace drift 0.03; held-out sd of log(actual/expected) game possessions = **0.0724** (n=556), now `pace.SD_LOG_RESIDUAL`
(the game-level pace shock is on; the NBA number is not borrowed). `F_MOD = F_REG = 1.0` by construction (parsed possessions are the kernel's terminal events;
pace level is regulation-equivalent).

**Home-court term: fitted from 2026-27 data** (non-neutral games, jointly with team effects; applied only off a neutral court). Fit through 11-30
(logit shift on the home offence, away gets the negative): make2 +0.041 (sd 0.010), make3 +0.053, tov -0.051, ft_trip +0.066, oreb +0.037,
ftp +0.024 (z 1.9); simulated, two mid-major teams give a home margin edge of about **4.7 points** versus a neutral court. That is on the high side
of the usual 3.5-4 and is estimated almost entirely from non-conference games (hosts are stronger than visitors; the conference level absorbs most
but not all of that). Expect it to move once conference play is in.

**College duration quantiles** (q10/25/50/75/90 s, clipped at the 30 s shot clock; DEV games): fga 6/11/17/24/30, ft_trip 2/6/13/20/26,
turnover 4/8/14/21/28 (9% / 4% / 7% of raw durations exceed 30 s; they come from the previous terminal event, not the true start, and are clipped).
The clock calibration still pins `dur_scale` per game so simulated possessions match the pace target, so the shape matters more than the scale.

League constants measured per refit: `and1` 0.057 of made FGs, `p_three_shot` 0.032, `p_common_foul` 0.104 (an **upper bound**: ESPN does not
separate offensive fouls from non-shooting defensive fouls). Still PROVISIONAL / absent: state classes (one base class), FT-miss rebounds (v0 kernel),
players.

## The release

`ncaab/machine/releases/ncaab-machine-mcs1/{1.0.0.json, REGISTRY.json}`, code `ncaab_machine/releases.py` (mirror of
`machine/backend/machine/releases.py`): spec sha256 `b20cb35fc67e6395752db9d0185973c603b16553ef9f13e99bd4f4f9cf49ef57`; `load()` refuses a modified
spec; `check_constants_consistent` ties `pace.py` / `estimation.VERSION` to the spec; `run_game` runs the pinned configuration and records
`provenance.release`, `effective_config.release`, `release_spec_sha256` beside the existing `config_fingerprint` / `run_identity`. Pinned: estimator
and every hyperparameter, duration quantiles, pace constants, pilot 1,000 paths with the game+cutoff seed, block size 250, epistemic sampling on,
training season, PIT rule, kernel, rules. **Not pinned: the coefficients**; they are refit as of each cutoff under the PIT rule. A frozen state is registered append-only:
`coefficients/1.0.0-train-through-2026-11-30.json` (3,264 team rows, 623 teams, sha256 `e55da448...`, in `REGISTRY.json`).

Disclosure: the first spec I locked (sha `0ff48568...`, no conference level) was discarded **before any evaluation score existed**, because the
full-data fit showed an implausible home term (+0.21 logit on make2, z=27: the home term was absorbing host-strong / visitor-weak confounding). I added conference effects,
re-tuned on DEV only, and re-locked. The evaluation was run once, on the final spec.

## Walk-forward evaluation (EVAL = 2026-11-18..11-30, 677 games, never used for any choice)

Each ET date: refit on rows dated before it (PIT, `check_eligible` enforced by the runner), 5,000 epistemic-sampled paths per game, neutral flag respected.
Benchmarks: **FLAT** (league mean total / home margin, normal with the training sd; no team information) and **MARKET** (pre-tip DraftKings line as
captured in the scoreboard snapshots, 282 of the 677 games have one; normal centred on the line with bias and sd fitted on 423 DEV games: total sd 15.95, margin sd 11.38;
win = de-vigged moneyline). **The line is not a closing line**: snapshots come 2-4 times a day, so a line can be hours old (that favours the model).
Paired bootstrap over games, 2,000 resamples. Lower is better. Script `tools/v1/evaluate.py`, scoring `tools/v1/analyze.py`, results `~/MomentoArchive/ncaab/machine/v1/eval/`.

| metric (n) | model | flat | market | model - flat [95% CI] | model - market [95% CI] |
|---|---|---|---|---|---|
| total CRPS (677 / 282 lined) | 10.18 | 10.93 | 9.69* | **-0.75 [-1.22, -0.28]** | **+0.44 [+0.15, +0.73]** |
| margin CRPS | 7.71 | 10.90 | 7.03* | **-3.18 [-3.62, -2.75]** | +0.29 [-0.08, +0.67] |
| win Brier | 0.160 | 0.234 | 0.164* | **-0.073 [-0.091, -0.055]** | +0.005 [-0.010, +0.019] |
| win log loss | 0.466 | 0.677 | 0.478* | **-0.212 [-0.256, -0.170]** | +0.020 [-0.013, +0.051] |

\* market on the 282 lined games; the model on those games: total 10.13, margin 7.32, Brier 0.169, log loss 0.498.

Cuts: games where both teams had >=5 prior games (438): total -0.98 [-1.61,-0.35] vs flat, margin -2.74 vs flat; vs market on 152 lined: total +0.51 [+0.10,+0.90], win Brier -0.005 [-0.025,+0.015].
Non-neutral (465): margin -4.20 vs flat. Neutral (212, mostly early-season events): margin -0.95 vs flat, and on 68 lined games the model is ahead of the market on margin
(-0.39 [-1.24,+0.38]) and win (-0.014 [-0.057,+0.025]), within noise. First half of EVAL dates and second half agree in sign everywhere.

Calibration (diagnostic only; nothing was refit on it):

- **Total mean: model - actual = -4.6** (all cuts -4.3 to -4.9). Mean regulation-equivalent pace is unbiased (predicted 68.33, actual 68.32), so the bias is scoring efficiency:
  actual points per possession 1.089 in EVAL versus about 1.06 in the training rows; the locked drift prior for make2 was 0.005 (DEV showed no gain from tracking it). Total interval coverage
  50/80/90% = 54/83/90% and `sd(z)` = 1.00, so the width is right and only the centre is low.
- Margin: unbiased (-0.34), intervals slightly too wide (50/80/90% -> 57/85/93%, `sd(z)` 0.94; the narrow-spread neutral games are 65/89/96%).
- Win probability: under-confident. Logistic recalibration slope 1.21 (intercept -0.18); the 0.9-1.0 bin has 171 games and all home teams won; 0.35-0.5 bin: model 0.44, observed 0.41.
- Epistemic sampling is not mean-preserving at the output (one 12-game check: totals -2.5 with it on); the DEV in-sample deficit was mostly the carry-forward pace level, not a kernel fault (a league-only run reproduces the data: 151.1 vs 151.2 total).

## Limits and what is not done

- Sample: 30 days, 10 conference games. Team effects are shrunk hard (median 7 games per team; 623 teams including non-D1 one-offs). The result says nothing about conference play, March, or late-season.
- The evaluation market line is a morning/pre-tip snapshot, not the close, and covers 42% of EVAL games (snapshot gaps on 11-23..11-28). No Kalshi college prices are used; Kalshi comparison is not done.
- No tuning on EVAL, but I read EVAL diagnostics. Anything built from them (efficiency drift, win recalibration slope 1.2, totals +4.6) must be a new version and be scored on later games.
- Scoring efficiency drift is the clearest fix to try in 1.1.0 (allow the make2 / make3 / ftp level to move; or a recency weight). I did not do it: it would be tuning on EVAL.
- Kernel v0 simplifications stand: terminal FT trips (no FT-miss rebound), one base state class, no players or rotations (no player stats; declared absent). Offensive rebounds after missed first FTs are not modelled.
- Possession parser noise: ESPN event order, team deadball rebounds, one-and-ones logged as "1 of 1" are not separated from and-ones/technicals; durations include the gap from the previous terminal event.
- `p_common_foul` upper bound; `SD_LOG_RESIDUAL` is a rolling-origin DEV figure (0.0724 vs fit-in-sample 0.049), so the pace shock is wide on purpose.
- Home term (about +4.7 margin) is probably high for conference play; re-estimate once conference games exist.
- Not done: Kalshi price benchmark; conference-play evaluation; the supervisor/publisher wiring (other sessions); installing the snapshot into the API's `coefficients/` folder (I did not touch the data dir).

## Reproduce

```
cd ncaab/machine/backend
python tools/v1/prep_data.py        # needs the hz-1 db copy at ~/MomentoArchive/ncaab/machine/v1/db/
python tools/v1/tune_dev.py         # DEV only -> dev_tuning.json
python tools/v1/build_release.py    # writes + locks 1.0.0 (refuses a different spec for an existing version)
python tools/v1/build_lines.py ; python tools/v1/evaluate.py 5000 ; python tools/v1/analyze.py
python tools/v1/ship_snapshot.py    # AFTER evaluation: fit on all rows, register the snapshot
python -m pytest tests -q           # 46 passed
```

Changed files (all under `ncaab/machine/`): `estimation.py` (V1 fit, home, conference, drift; closed form kept), `pace.py` (constants), `runner.py` (`neutral`,
`return_samples`; default behaviour unchanged), new `possessions.py`, `releases.py`, `releases/`, `tools/v1/`, `tests/test_v1_model.py`.

---

# Addendum 2026-12-02: `ncaab-machine-mcs1/1.1.0`, the home/away model

Owner requirement (relayed by the public-publisher session): no neutral-court forecast for an ordinary game; team-specific home strength; rest, back-to-back and travel for both teams.
1.0.0 stays locked as released; 1.1.0 (spec sha256 `52ce1a77252b...`, `supersedes` 1.0.0) is the release to run. Frozen coefficients: `coefficients/1.1.0-train-through-2026-11-30.json` (registered).

**What 1.1.0 adds** (estimator `ncaab-estimation-1.1.0`; with the 1.0.0 hyper it reproduces 1.0.0 exactly):
- **Team-specific home strength**: per team and per rate, a deviation from the league home term (`home_team`), Gaussian prior sd `tau_hteam`, applied to the HOST (+ home offence, - visitor offence) and sampled in the epistemic draws. An unseen host gets deviation 0 with the prior sd. Fitted spread on make2: -0.13 to +0.12 logit.
- **Schedule covariates** (`ncaab_machine/context.py`, point-in-time from the schedule only): rest days (capped at 7), back-to-back, games in the last 7 days, away travel (km), time-zone shift, for own and opponent offence (10 features per rate, `cov`). Travel is **coarse**: the store has no coordinates, so a team's base is the state of its non-neutral home games so far and the venue is its state; same-state trips are 0 km; unknown base -> 0 with `travel_known=false`. Neutral games set travel to 0.
- **Output contract**: `game.neutral_court_assumed=false` for a non-neutral game; `game.context = {neutral, venue_state, home/away_rest_days, home/away_back_to_back, home/away_games_last_7d, home/away_prior_games, away_travel_km, away_tz_shift, travel_known, home_team_effect}`; `effective_config.home_court = {league_h, host_team_deviation, schedule_covariates}` (the fitted terms). `run_identity` includes the context.
- **Enforcement**: `releases.run_game` for a spec with `requires_context` raises without a context (neutral or not) and when `context.neutral` disagrees with `neutral`. Neutral-site games pass `neutral=True` and a context built with `neutral=True`.
- How a caller builds it: `h = context.History(rows_before_the_game)` (rows: team, date, venue_state, home, neutral; one per team-game; feed it each result as it lands), `ctx = context.game_context(h, home, away, date_et, venue_state, neutral)`, then `releases.run_game(spec, cs, rules, home, away, neutral=..., context=ctx, ...)`. Fit rows need `ctx` too: `context.add_context(rows)`.

**Evidence (DEV-only tuning, then the same 677 EVAL games)**: priors chosen on games <= 11-17, rolling origin (`tune_dev_ctx.py`). The data barely support either addition yet: held-out log-loss gains are about 1e-4 per trial (make2 0.68647 -> 0.68642 with team-specific home; tov and ftp gain slightly from covariates, the other rates keep the prior-floor of 0.005). Chosen: `tau_hteam` 0.1/0.05/0.005/0.05/0.02/0.005 and `tau_cov` 0.005/0.005/0.03/0.005/0.005/0.08 (make2, make3, tov, ft_trip, oreb, ftp). Walk-forward on EVAL, 1.0.0 -> 1.1.0: total CRPS 10.184 -> 10.139, margin 7.713 -> 7.749, win Brier 0.1604 -> 0.1605, win log loss 0.4655 -> 0.4662; vs the line (282 games) total +0.40 [+0.11,+0.69], margin +0.32 [-0.04,+0.70], Brier +0.006 [-0.009,+0.020]; total bias -4.56 (was -4.60). **No accuracy change: the structure is in place and the data cannot yet identify host-specific advantages or fatigue effects after 4 weeks of mostly non-conference play.** Fitted covariate coefficients are all small (make2 |coef| <= 0.003; the largest are in ftp, up to 0.07 logit, with no sign discipline), so treat them as shrunk toward zero, not as findings. Same limits as above (no tuning on EVAL, but EVAL was read once for 1.0.0 before 1.1.0 was built; both are scored on it).

Not done: venue coordinates (real travel km and zone from geocoded arenas), rest effects on pace, a conference-play check, fatigue from travel across multi-game road trips (only the last game's venue base is used).

---

# Addendum 2026-12-03: `ncaab-machine-mcs1/1.2.0` (NCAAB state classes), research-only

1.2.0 (spec sha256 `7ea90df16249...`, supersedes 1.1.0) adds six state classes to the kernel (`model.state_class`, `ParamTable.classes`, per-class durations; single-class tables stay bit-identical to <= 1.1.0): defence team-fouls bucket (0-6 / 7-9 / 10+) x late flag. The 2026-27 PBP shows large state effects the earlier kernel held constant (ft_trip per possession 0.10 -> 0.19 -> 0.24 across the bonus states; 0.23 in the last minute of a half). Constants fitted on DEV only (`tools/v1/statefit`/`fit_state.py`), calibrated so a league-only simulation reproduces DEV ft_trip and turnover rates.
EVAL (677 games), 1.2.0 vs 1.1.0: win Brier -0.0002 [-0.0007, +0.0002], margin CRPS -0.006 [-0.017, +0.006], **total CRPS +0.24 [+0.18, +0.29], total MAE +0.28, mean total error -5.79 (was -4.56)**. No improvement where the state effects should matter (win, margin), and a worse total because the calibration targeted rates, not points per possession (league-only total 150.0 vs 151.2). Verdict: not adopted; run 1.1.0. Next: 1.2.1 calibrating points per possession on DEV. Tests: `tests/test_state_classes.py`.

---

# Addendum 2026-12-04: `ncaab-machine-mcs1/1.3.0` (late-by-lead classes + PPP calibration), NOT adopted

Spec sha256 `b2bf8102b08b...`. Adds to 1.1.0: 15 state classes (defence team-fouls bucket x {more than 4:00, last 4:00, endgame (last 60 s of the 2nd half/OT) split by the offence margin: leads 1-8 / trails 1-8 or tied / more than 8 apart}), per-class ft_trip, turnover and FREE-THROW % offsets and duration quantiles, and three global shifts (ft_trip, turnover, make2/make3) calibrated on the EARLY block (games through Nov 17) so a league-only simulation matches the early-block ft_trip rate (0.1292), turnover rate (0.1857) AND mean game total (sim 151.30 vs 151.25). Evaluation block never used. Kernel: `ParamTable.classes(..., margin_off)`, class-specific FT% in the engine (`ftp_c`); single-class tables unchanged. Tests `tests/test_state_classes.py` (9).
Same 677 EVAL games, 1.3.0 vs 1.1.0 (paired bootstrap): win Brier -0.0004 [-0.0008, 0.0000]; log loss -0.0009 [-0.0019, +0.0001]; margin CRPS -0.006 [-0.018, +0.005]; margin MAE -0.015 [-0.034, +0.004]; **total CRPS +0.066 [+0.042, +0.090] (worse)**; total MAE +0.059 [+0.022, +0.095]; mean total error -4.80 (1.1.0: -4.56). Lined games (282) vs market: total CRPS +0.48 [+0.15, +0.79] (1.1.0 +0.40), margin +0.32 [-0.04, +0.69], Brier +0.006 [-0.009, +0.020]. Tail check by final-margin class (nominal 0.10 / 0.025): close games above q90 0.169 / above q97.5 0.062 (1.1.0 0.169 / 0.069); mid 0.135 / 0.024; blowouts 0.114 / 0.041 (1.1.0 0.123 / 0.036). The calibration fixed the league-total level on the early block, but the EVAL total is still 4.8 low: the deficit is the November rise in points per possession (EVAL 1.089 vs about 1.06 earlier), which no early-block calibration can see, not a kernel accounting error. The late-by-lead structure does not move the close-game upper tail (0.169 unchanged) and win/margin skill is unchanged within noise. **Verdict: keep 1.1.0; do not adopt 1.3.0.** The remaining lever for totals is a scoring-level that tracks the season (drift), to be tested prospectively, not a state class.
Also fixed: `rules.active_rules()` now always returns the canonical `ncaab/rules` adapter (repo root added by the adapter) or raises with a clear message (pyyaml missing); `NCAAB_ALLOW_PROVISIONAL_RULES=1` opts in to the old fallback. NB: the ROLLER venv has no pyyaml; the 1.0.0/1.1.0/1.2.0 evaluations above ran under the provisional config, tested bit-identical to the canonical adapter. Chaining 2024-25 priors into 2025-26: not run; the carry-over result (docs/models/STRENGTH_TEMPO_AND_BASELINE.md) says carry-over is not supported at this sample.

---

# Addendum 2026-12-04: `ncaab-machine-mcs1/1.4.0` (trailing league scoring level), recommended, adoption call open

Spec sha256 `febbad6b0776...` (`level.py`, `releases.fit_for_release`). 1.1.0 structure unchanged (no state classes); one addition: league points per possession from team-games strictly before the cutoff, exponentially weighted (half-life 2.0 days, chosen on the EARLY block only by day-ahead PPP forecast error: RMSE 0.0136 vs 0.0168 for an expanding mean, grid None/30/14/10/7/5/3/2/1 days, interior optimum), converted to a global make2/make3 logit shift for every team via a league-only neutral simulation at shifts 0 and +0.03 plus one secant step; applied when at least 150 effective team-games exist (typical shift +0.04 logit, +0.016 PPP). Disclosure: the spec was re-locked three times BEFORE any evaluation (a build-script bug put 1.3.0's state classes in it; the minimum-weight gate of 300 blocked every fit at the early-block weights of 240-270, so it was set to 150). The evaluation ran once on the final spec.
**Same 677 EVAL games, 1.4.0 vs 1.1.0 (paired bootstrap):** total CRPS 9.883 vs 10.139 (**-0.256 [-0.384, -0.136]**); total MAE 13.63 vs 13.92 (-0.293 [-0.506, -0.066]); mean total error -1.57 vs -4.56; win Brier 0.1604 vs 0.1605 (-0.0000 [-0.0003, +0.0003]); log loss +0.0001; **margin CRPS 7.755 vs 7.749 (+0.0068 [+0.0006, +0.0132], regression of 0.09%)**; margin MAE +0.011 [-0.000, +0.022]; margin bias -0.34. Lined games (282): total CRPS vs the pre-tip market +0.095 [-0.230, +0.407] (1.1.0: +0.400 [+0.079, +0.713]: now statistically tied), margin +0.324 [-0.042, +0.696] (1.1.0 +0.318), Brier +0.006 [-0.009, +0.020] (unchanged). Tails by final-margin class (nominal 0.10 above q90, 0.025 above q97.5, 0.10 below q10): close games above q90 0.131 (1.1.0: 0.169), above q97.5 0.050 (0.069), below q10 0.088 (0.062), bias -2.9 (-6.0); mid 0.098 / 0.024 / 0.057, bias -1.0 (-3.9); blowouts 0.105 / 0.027 / 0.059, bias -1.4 (-4.4). The upper tail is now close to nominal and the lower tail slightly heavy (the level now over-corrects some games).
**Rolling-origin check (every date from Nov 8, each forecast from games strictly before its date, 2000 sims, 1,196 games, both versions on identical games):** total CRPS 10.134 vs 10.354 (**-0.219 [-0.303, -0.136]**), total MAE -0.214 [-0.359, -0.057], mean total error -1.79 vs -4.38, margin CRPS +0.003 [-0.002, +0.009], margin MAE +0.009 [+0.001, +0.018], Brier -0.0001 [-0.0004, +0.0001]. Early dates (<= Nov 17, 519 games, overlapping the half-life tuning so optimistic): total CRPS -0.170 [-0.271, -0.070]. Later dates (677 games): -0.257 [-0.380, -0.122]. By 4-day block, total CRPS improves in 5 of 6 blocks (Nov 12-15 is the exception: 9.65 -> 9.68, the baseline was already unbiased at -0.9 and the level overshoots to +1.1); mean total error stays negative but shrinks from -3.9..-6.3 to -3.7..-0.5 (+1.1 in Nov 12-15). Margin CRPS is flat in every block.
**Reading:** the -4.6 point total bias is mostly the unmodelled rise in points per possession, and a point-in-time trailing level removes about two thirds of it with no change to win probability. Strict criterion "nothing else regresses": margin CRPS +0.007 at 5,000 sims is a statistical (CI barely above 0) but practically negligible regression (0.09%; +0.003 [-0.002, +0.009] in the rolling check). Recommendation: adopt 1.4.0 as the M1 release for totals (it is the only release with a clear total improvement), flagging the margin point; the call is the owner's / supervisor's. Remaining defects: still 1.6 points low on average, the lower tail slightly heavy, no improvement in margin. Tests `tests/test_level.py` (3). Not done: a level for pace (pace is already unbiased), a level for the home term, an exponential half-life per rate.
