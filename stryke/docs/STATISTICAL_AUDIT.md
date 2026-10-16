# STRYKE statistical audit (Phase II, 2026-10-15)

Inspection of the code as it stood before the Phase II work, with the evidence used and the gaps found. File
references are to `stryke/backend/stryke/`.

## 1. Classification of every displayed statistic (before Phase II)

| statistic | class | where | evidence / note |
|---|---|---|---|
| MIN, FGA/FGM/3PA/3PM/FTA/FTM/OREB/DREB/AST/STL/BLK/TOV/PF/PTS | **observed** (counted from the feed) | `reconstruct/game.py` | reconciled against the official boxscore: 0 point / FGA differences in 2,635 games, minutes within 0.04 min |
| on-court team / opponent counts, possessions | **derived from reconstructed PBP** | `reconstruct/game.py` (feed possession team) | feed possessions vs FGA+0.44FTA−OREB+TOV within ≈2 per team-game |
| PTS/MIN, per-75, per-100, TS%, eFG%, FTr, 3PAr, AST%, TOV%, OREB%/DREB%, ORtg/DRtg/net, on/off, lineup net | **descriptive formula** | `metrics/formulas.py`, `metrics/players.py`, `metrics/lineups.py` | ratios of sums; None on zero denominators |
| USG% (event estimate) | descriptive formula | `formulas.usg_pct` | 0.44 × FTA convention; denominator = on-court events |
| possession-ending share | derived (attribution) | `lineups.player_on_segments_usage` | share of on-court possessions whose last usage event was his |
| usage with / without teammate | descriptive split | `lineups.teammate_on_off` | raw splits over segments; no pooling |
| zone FG% adjusted | **estimated (empirical Bayes)** | `metrics/shrink.py` | beta-binomial toward the league zone rate; κ by method of moments per zone; weight and interval exposed |
| hot-zone rating | estimated rule | `models/zones.py` | z of adjusted PPA vs league with posterior sd; INSUFFICIENT < 8 attempts |
| consistency (SD, MAD, CV, rolling, thresholds) | observed dispersion | `metrics/players.consistency` | game-level; not predictive; **misleading on 2-game samples** (now labelled, n shown) |
| conditional usage (v1) | **fitted model**, limited | `models/usage.py` (v1) | conditional logit over the five with 9 shared slopes: teammates' baseline usage sum/max/count, two defensive indices, state. Jointly normalized (softmax), teammate dependence only through aggregate baseline usage, defence only through two lineup indices. Not an additive subtraction, but not a true offence-five × defence-five model either |
| conditional zone selection (v1) | fitted model | `models/selection.py` (v1) | Dirichlet-shrunk player shares + 6 context slopes |
| expected FG% (v1) | fitted model | `models/make.py` (v1) | league surface + EB player offsets + 5 context slopes; **training defensive indices were in-sample** (leak) |
| matchup assignments, shot clock, contestedness | **unsupported** | — | not in public play-by-play; never shown as observed |

### Specific findings
- **Conditional usage was jointly normalized but shallow**: no handler / spacing / role interaction, no turnover-pressure or
  foul defence, no uncertainty, no unseen-lineup evaluation. Fixed in Phase II (`models/usage.py`).
- **Defensive context leaked in training**: the rim / three indices used as make-model features were computed from the same
  shots the model was fitted on. On holdout the richer feature set then scored *worse* than player-only (0.6398 vs 0.6383).
  Fixed with expanding-window indices (`DefenseModel.fit_online`): each training game sees only earlier games. After the
  fix the full model beats player-only (0.6381 vs 0.6383 on 2025-26, 0.6402 vs 0.6409 on 2024-25).
- **Lineup samples of 5–12 possessions were shown with net ratings** without pooling. The lineup tables already fade
  rows under 100 possessions; the Dependency view now returns support counts next to every modelled scenario instead of
  raw small-sample splits.
- **Two-game preseason players** (e.g. Neemias Queta) drove every card statistic from 2 games. Phase II keeps the
  observed numbers labelled as such and introduces competition-aware priors: the 2026-27 preseason bundle is fitted
  with the 2025-26 regular-season bundle as a prior whose strength is chosen on the preseason holdout (not fixed).
- **Shot-profile table placed FTA under "FGA"**: column renamed to ATT with the free-throw row marked "FTA, not FGA".
- **Offensive action vs team possession** were conflated in labels: the Possession view now distinguishes "his action" from
  "he ended the team possession" (an OREB keeps the possession open).

## 2. Lineup integrity (Mitchell Robinson at PG, Sam Hauser at SG)

Source check (raw liveData boxscores, 2026-27 preseason, Boston):

| game | starters as listed by the NBA (position) |
|---|---|
| 0012600011 (10-08) | Walsh SF, González PF, Garza C, Scheierman SG, Conley PG |
| 0012600013 (10-10) | Tatum SF, George PF, Robinson C, White SG, Walsh PG |
| 0012600017 (10-14) | George SF, Tatum PF, Robinson C, Walsh SG, White PG |

Identities and rosters are correct (Robinson and George are on Boston's boxscores). The defect was in the projection:
with White and Walsh reported OUT by the news feed, the top-five-by-score rule replaced two guards with Hauser and a
second centre (Queta), and the slot assignment then had to put a centre at PG (fit 0). The selection was not
position-aware. Fix (`lineup/engine.select_five`): choose the five maximizing Σscore + 0.35·Σfit over the top nine
candidates, with a 0.6 penalty per slot nobody can play. Result for the next game: Conley PG, Scheierman SG, Tatum SF,
George PF, Robinson C (slot fit 0.94). Back-test on 2025-26 (as-of tip, inactive list known, 200 team-games per window):
starters matched 91.2% / 86.6% / 87.2%, all five 61.0% / 49.5% / 51.5% — unchanged or better.

## 3. Gap analysis against the Phase II requirements (what changed)

| requirement | status after Phase II |
|---|---|
| defensive personnel (prevent vs lower, TOV, fouls, DREB, team structure) | `models/defense.py`: per-defender and team indices, shrunk, with sd; expanding-window for training |
| joint make model with lineup / defence / fatigue / state | `models/make.py`: 27 context features, Hessian sds, difficulty index, decomposition |
| coupled usage → selection → make | `service.infer_state` composes the three + outcome + continuation into xPPP |
| possession outcome / continuation / duration | `models/possession.py` |
| shooting distributions (historical quartiles / credible / predictive) | `metrics/distributions.py`, three separately labelled quantities |
| Bayesian shrinkage with validated prior strength | prior-strength grid on the chronological holdout per model |
| dependency layer (scenarios, partial dependence, correlations) | `models/dependency.py` |
| epistemic vs aleatoric uncertainty | sds / draws are parameter uncertainty; Machine samples outcomes |
| Machine interface | `models/machine.py`, `/api/machine/v1/{schema,infer}` |
| validation incl. pregame acceptance, unseen lineups, coverage | `models/calibration.py`, `models/validation.py` |
| still unsupported | defender assignments, shot clock, contestedness, catch-and-shoot (never inferred) |
