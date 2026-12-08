# NCAAB vs NBA: what the live methods (L1-L8) do about it

Owner directive 2026-12-03: every live method is built on NCAAB structure and fitted on NCAAB (ESPN men's college) 2026-27 play-by-play; no NBA code or
parameter. The NBA V1 specification was read as the definition of each method only. Enforced by `live_tests/test_no_nba.py` (no import outside numpy / duckdb /
pandas / ncaab modules; no 2880 / 720 / quarter literals in code) and by a `training_data` provenance block on every live forecast (`extra.training_data`, copied
into the registry LiveForecast provenance): league `ncaab-m`, season 2026-27, `train_through`, constants id, `foreign_league_data: false`.

## Structural differences and where the code handles them
| difference | NBA | NCAAB (men) | where handled |
|---|---|---|---|
| periods | 4 x 12 min, 5-min OT | 2 x 20 min halves, 5-min OT | `lcommon/state.py` (HALF_S, OT_S, `elapsed_s`, `rem_reg_s`); L1 kernel via `ncaab_machine.rules` |
| possessions | ~100 per team | ~70 per team (DEV mean 71.2, 33.7 s per possession) | `constants_dev.json` (pace_per_40, sec_per_poss, dur_k fitted on DEV PBP); pace from the M or team form (`lcommon/derive.py`) |
| shot clock | 24 s | 30 s, 20 s after an offensive rebound | L1 kernel (rules interface); L2/L7 possession gaps are the DEV-fitted gap distribution (mean 18.1 s per closed possession, Gamma k 2.06) |
| bonus | per quarter, 5 team fouls, two shots | per half, one-and-one at 7-9, two shots from 10, resets at the half, carries into OT | `events.Builder` (team fouls, reset at period 2 only), L1 kernel, L8 bonus feature (>= 7) |
| fouls out | 6 | 5 (DQ) | `state.FOUL_OUT`, `Builder` -> `state.dq`, `avail.margin_shift` (DQ removes the player's value for the rest of the game) |
| timeouts | 20-s / full, quarter-end breaks | official TV timeouts at the 16/12/8/4 marks of each half | decision triggers = `OfficialTVTimeOut` events + halftime + tip (`events.triggers`), `deadline.py` |
| possession after a held ball | jump ball each period | alternating-possession arrow | `LiveState.arrow` (tip loser, flips on each held ball), passed to the L1 kernel |
| field of teams | 30 teams, small talent spread | ~360 teams, many mismatches, neutral sites | priors come from the M (team strength), `tau_eff` is a DEV fit on 2026-27 college games; neutral flag in the adapter inputs; the league home-win rate (0.82 on DEV games) is the L8 intercept's job |
| lineups / substitutions | 5-on-5 stint data | substitution rows in the ESPN PBP (no on-court table) | on-court five inferred from the feed prefix (actors never announced as entering are on the floor), 96 % of non-tip decisions complete on 30 EVAL games; remainder filled with the rotation average, labelled |

## Parameter provenance (every number a live method uses)
FITTED = estimated on 2026-27 NCAAB DEV games (<= 2026-11-17) with the script named; DECLARED = a fixed choice with the reason; BORROWED = taken from elsewhere (none from NBA).
| parameter | value / source | status |
|---|---|---|
| ppp_mean, ppp_var, pts_dist, mix, pace_per_40, sec_per_poss, dur_k, dur_mean_s | `lcommon.fit_constants` on 956 DEV games / 132,927 possessions | FITTED |
| tau_eff (prior sd of a team-game efficiency tilt), tau_pace | same; tau_eff is an UPPER BOUND (includes naive-prior team-strength error) | FITTED, known-wide |
| q_drift (within-game efficiency random walk) | maximum predictive likelihood on DEV, grid; indistinguishable from 0 | FITTED |
| league_total_mean / sd, league_margin_sd, league_home_win | DEV games | FITTED |
| L8 logistic + Platt overlay | `l8.fit` (games <= 2026-11-10; overlay 11-11..11-17) | FITTED |
| L6 lineup coefficient beta (0.23, CI 0.10-0.36), horizon 233 s | `l6.fit`, 5,202 segments / 579 DEV games | FITTED |
| game-score replacement level (6.0 per 40) and the game-score formula | standard box formula, level chosen as a typical bench value | DECLARED (not fitted) |
| MARGIN_SD_COND 14.8 (margin sd when an M gives only p_home) | the conditional sd M1 reports on real 2026-27 games | DECLARED from an NCAAB model output |
| K_SHRINK 8 (team-form shrinkage for derived total / pace) | fixed | DECLARED |
| POSS_COUNT_OD 0.6, POSS_COVERAGE_MIN 0.6 | fixed, see `latent.py` | DECLARED |
| L7 regime parameters (volatile x100 variance, switch 0.01) | fixed | DECLARED, unfitted |
| L5 noise constants (model-market 2 pts, quote-age 0.02 pts^2/s, gate 5 sd, max age 600 s, tick 1c) | fixed; no NCAAB live-quote history to fit | DECLARED, unfitted |
| L1 FG_SHARE 0.8 (efficiency tilt -> make-probability map) | approximation | DECLARED |
| receipt lag 60 s | reconstructed receipt time in the archive | DECLARED (replaced by real stamps once the poller runs) |
| stoppage lengths (TV timeout ~120 s nominal) | `deadline.py` | DECLARED, not measured on NCAAB |
| injury value per player (`value_from_box`) | uses the fitted beta | FITTED beta, game-score proxy DECLARED |
| M1 kernel inside L1 (M1 pairing) | `ncaab_machine` (fit on 2026-27 by the model session) | NCAAB-fitted elsewhere |

Still not NCAAB-measured: stoppage lengths, ESPN publication delay, late-game fouling / clock-kill regimes (no method models them; L7's volatile regime is only a placeholder),
home court by venue inside the live methods (the M's prior carries it), women's / other levels.


## Pregame models M2 / M3 / M4 (section by the M2-M4 session, 2026-12-03)
Audit result: no NBA import, data file, fitted coefficient or game-structure literal was found in `m2/`, `m3/`, `m4/` or `backend/ncaab_machine/m234_common.py`; the NBA models appear only in docstrings as the design being transposed. Two NCAAB-structure items WERE hard-coded in my code (40-minute pace scaling, 1200 s / 300 s periods) and are now read from the rules interface (`m234_common.structure()` = `ncaab_machine.rules.active_rules()`: regulation periods, period and OT length, bonus per team-foul count, which periods reset team fouls).
Enforced by `tests/test_m234.py`: no NBA package import, no NBA data path, no 2880 / 48.0 / quarter literal in code; the only parameter file allowed in a model dir is `partial_rule.json` and it must say 2026-27; game structure equals the rules interface; every Forecast carries `provenance.training_data` {league ncaab, source = STRYKE-NCAAB ESPN college play-by-play + box scores, season 2026-27, `train_before_et_exclusive`, game count, fingerprint, `nba_data_used: false`, `nba_fitted_parameters_used: false`}, `provenance.rules` and `provenance.parameters` {fitted / from rules / borrowed}; no NBA module is loaded after a forecast.
| difference | M2 | M3 | M4 |
|---|---|---|---|
| halves, 5-min OT, ~68-70 possessions | pace scaled to regulation minutes from the rules interface; no NBA pace | same | simulator periods / OT from the rules interface; durations are fitted college durations; pace pinned on past 2026-27 totals |
| bonus (1-and-1 7-9, double 10+, reset at the half, carry into OT) | not an input | not an input | **0.4.0: team-foul counts per half tracked in training and simulation; bonus flags (both teams) interact with the previous event** |
| 30 s shot clock (20 s after OREB), 5-foul DQ | not modelled | not modelled | not modelled (durations are empirical; DQ absent: no players) |
| media timeouts | absorbed (rolling form) | absorbed | **dropped from the vocabulary, time folded into event durations** (ticket) |
| jump-ball arrow | n/a | n/a | second half starts with the team that did not start the first (arrow); OT re-tip 50/50 (assumption) |
| mismatches, neutral sites, many unseen teams | opponent-adjusted form, neutral flag, labelled partial-history rule for unseen sides | sequence padding rule (labelled) | home term off on neutral, labelled partial-history rule |
Still BORROWED / assumed (none are NBA-fitted): M2 boosted-tree hyper-parameters (depth 2, 80 rounds, lr 0.05) and windows 5 / 10, MIN_GAMES 3, PARTIAL_K 3, possession constant 0.475*FTA (Dean Oliver, a league-agnostic formula), regular-player threshold 15 min; M3 sequence length 5 and PCA 4 (design values from the NBA M3 paper mapping, not fitted there), MLP size 8 / alpha 1, shot-zone band edges; M4 L2 C=0.5, form window 10, arrow and OT re-tip assumptions, no shot-clock-violation / media-timeout / steal / block events. Fitted on 2026-27 NCAAB: every model weight, calibrator, residual distribution, duration table, dur_scale and partial-rule inflation.
Not yet NCAAB-modelled in M2-M4: shot-clock violations and media timeouts as events, DQ / foul-out effects, late-game fouling regimes, per-venue home court, stoppage lengths.

## M1 / kernel (section by the M1 session, 2026-12-03)

Audit of `ncaab/machine/backend/ncaab_machine/` (kernel, rules, pace, estimation, releases) for NBA literals and borrowed parameters. Evidence: 2026-27 NCAAB play-by-play (`tools/v1/state_effects.py`), STRYKE-NCAAB store copy, DEV games <= 2026-11-17, EVAL 2026-11-18..30 (677 games), `V1_MODEL_REPORT.md`.

| item | status | detail |
|---|---|---|
| Period/clock/bonus/OT/arrow/foul reset | **NCAAB, from the rules interface** | two 20:00 halves, 5:00 OT with jump ball, 30 s shot clock, one-and-one 7-9 / double 10+, fouls reset at the half and carry into OT, alternating arrow. The kernel holds no NBA quarter or bonus code (`rules-swap` test). NB: scripts and tests resolve `active_rules()` to the PROVISIONAL `ConfigRules` unless the repo root is on `sys.path`; the canonical `ncaab/rules` adapter is tested bit-identical to it |
| League rates, team and conference effects, home term, drift | **refit on 2026-27** | hierarchical logit-ridge, priors tuned on DEV only (1.0.0); team-specific home deviations and rest/travel (1.1.0) |
| Pace level, team pace, pace residual | **refit** | regulation-equivalent log-pace with carry-forward drift; `SD_LOG_RESIDUAL` 0.0724 (NBA 0.0466 not used); `F_MOD = F_REG = 1` by construction. `K_TEAM`, `K_LEAGUE` are legacy v0 constants, unused by the V1 path |
| Possession duration quantiles | **refit** from college possession timings (clipped at the 30 s clock); per class in 1.2.0 | 9% of fga durations exceed 30 s because an offensive-rebound reset (20 s) extends a possession; the kernel draws ONE duration per possession and truncates at the bound. PROVISIONAL simplification, absorbed by the pinned `dur_scale` |
| Free-throw trip rate and turnover rate vs foul state and clock | **was a gap (constant), now fitted in 1.2.0** | measured on DEV: ft_trip per possession 0.102 (defence 0-6 team fouls) / 0.188 (7-9) / 0.236 (10+); 0.098 with > 10 min left in the half vs 0.233 in the last minute; turnovers 0.192 / 0.171 / 0.164; mean possession 16.7 s / 15.5 s / 14.2 s; OT trips 0.26 |
| and-one, three-shot trips, common-foul rate | **refit** | 0.057, 0.032, 0.104 (upper bound: offensive fouls not separable) |
| Offensive-rebound continuation | **refit** per team (league 0.337); the 20 s shot-clock reset is not modelled | |
| Media timeouts, halftime | **not modelled, measured irrelevant to the game clock** | timeouts stop the clock; possessions per half are 70.5 / 71.3 in the data vs a symmetric simulation. No halftime effect is fitted |
| Make rates by state (clutch, garbage time) | PROVISIONAL: one base shooting class | only ft_trip / tov / durations vary by class in 1.2.0 |
| `PROVISIONAL_LEAGUE` placeholders (model.py) | used only by synthetic tests, the benchmark and as a fallback for a missing fit field | no V1 release run reads them |
| FT-miss rebound, players, rotations | not modelled (v0 kernel) | declared absent in every run |

Releases (all sha256-locked): 1.0.0, 1.1.0 (home/away), **1.2.0 = 1.1.0 + six state classes** (defence team-fouls bucket x last 4:00 of a half or OT; per-class ft_trip and turnover logit offsets, shrunk, plus per-class duration quantiles, plus global shifts so a league-only simulation reproduces DEV ft_trip 0.1292 and turnover 0.1857).

**Effect on forecasts (same 677 EVAL games, 1.2.0 vs 1.1.0, paired bootstrap):** win Brier 0.1602 vs 0.1605 (diff -0.0002 [-0.0007, +0.0002], nothing); win log loss -0.0004 [-0.0014, +0.0006]; margin CRPS -0.006 [-0.017, +0.006]; margin MAE 10.91 vs 10.92; **total CRPS 10.38 vs 10.14 (+0.24 [+0.18, +0.29], worse)**; total MAE 14.20 vs 13.92 (+0.28 [+0.18, +0.37]); mean total error -5.79 vs -4.56. Cause visible on DEV: the league-only 1.2.0 simulation totals 150.0 vs 151.2 in the data (1.1.0: 151.1); I calibrated the new classes to the ft_trip and turnover RATES, not to points per possession, so the new structure carries a 1.2-point total deficit. The state effects are real in the PBP (tables above) but do not improve win or margin forecasts at this sample size, and totals got worse. **Do not run 1.2.0; 1.1.0 stays the release.** A 1.2.1 that also calibrates points per possession on DEV is the obvious fix (not tuned on EVAL).

Injury listing (`ncaab/injuries`, about 4% of absences): no model change; see `ncaab/machine/availability/STATUS.md` (no gain even from the oracle availability share).

**M1 follow-up 2026-12-04 (1.3.0):** the intentional-fouling / endgame structure (ft_trip 0.63 when the offence leads by 3-8 in the last 30 s) is now representable in the kernel (15 classes, class FT%), fitted on 2026-27 PBP early block only, and calibrated to league ft_trip, turnover and total. On the 677 EVAL games it ties 1.1.0 on win and margin, is slightly worse on total CRPS (+0.066 [+0.042, +0.090]) and leaves the close-game upper total tail unchanged (0.169 above q90): not adopted; 1.1.0 remains the M1 release. Fits (`state_fit_v2.json`, `poss_state.parquet`) are shared for the possession-simulator session.
