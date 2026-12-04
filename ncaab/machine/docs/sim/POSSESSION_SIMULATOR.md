# NCAAB possession simulator (SM V1 spec §4.3)

Status 2026-12-03: **research / replay / shadow only**. Submits nothing, touches no bot, nothing deployed (hz-1 and Vercel untouched).
Code: `ncaab/machine/sim/` (import `sim`, put `ncaab/machine` on `sys.path`). Tests: `ncaab/machine/sim/tests/`. Params: `~/MomentoArchive/ncaab/sim/params_dev.{npz,json}`
(sha256 in the json). Validation lines + reports: `~/MomentoArchive/ncaab/sim/val/`. M1's kernel (`ncaab_machine/engine.py`) is untouched; this module is a second,
richer engine beside it (M1 = terminal-outcome team kernel; this = segment-level clock x outcome joint with endgame behaviour).

## What it is

One step of the simulation is one live-ball **segment** of one offence. Per step, per path:

1. non-FT team fouls (rate fitted by defence bonus bucket and late flag) update the bonus state;
2. elapsed **game clock** is drawn from a table **P(duration | state)** (Kaplan–Meier pmf on whole seconds, right-censored by the clock left in the period: a segment cut
   by the buzzer is a censored observation, not dropped);
3. if the draw outruns the clock the period ends inside the segment; else the **outcome is drawn given the clock**, **P(outcome | state, duration bucket)** over
   `m2 m3 x2 x3 tov ft` — the two are one joint model factorised "clock first, outcome conditioned on it";
4. the outcome is resolved with the rules of the sport (below); possession, clock, fouls, arrow and period are updated; a regulation tie continues into overtime **from the
   same path**.

State = period type (H1 | H2+OT) x clock bucket (>600, 300-600, 120-300, 60-120, 30-60, <=30 s) x offence margin class (7) x defence team-fouls bucket (0-6, 7-9, 10+) x
segment kind (after a make | other | offensive-rebound | period start). Every cell is a hierarchical shrinkage down a coarse-to-fine chain (counts kept in `tables.N` / `tables.NO`),
so sparse endgame cells never fall back to nothing. 653 of 1008 duration cells have < 50 observations: they are carried by their parents.

### Rules mechanics implemented (all from the NCAA men's rules via `ncaab/rules` semantics; none is an NBA literal)
| rule | implementation |
|---|---|
| two 20:00 halves, 5:00 overtimes | period lengths from the kernel constants; regulation tie -> OT from the same path, repeated until decided (cap 8 then a coin; cap never reached in validation) |
| offensive rebound is NOT a change of possession | `x2`/`x3` + OREB draw (fitted per shot type) -> same offence, new segment of kind `oreb`; box possessions = FGA - OREB + TOV + 0.44 FTA, so they are not double counted |
| shot clock 30 s, 20 s after an offensive rebound | the segment kind `oreb` has its own duration table (mean 5.4 s, P(>20 s) = 2.6 %); first segments carry the 30 s clock (P(>30 s) 2.7 % other, 10.6 % after a make, see "Failure modes") |
| FTs are dead ball, consume no live clock | the foul trip ends the segment at the foul's clock; FT results add points only; the next segment starts at that clock |
| one-and-one at team fouls 7-9, two shots from the 10th (per half) | trip kind from the defence's team-foul count INCLUDING the foul: <7 shooting (2 FT, 3 w.p. 3.6 %), 7-9 one-and-one w.p. pi_OO (inferred 0.22-0.24) else two, 10+ two; team fouls reset at halftime, carried into OT |
| missed last FT is live | OREB probability on a missed final FT fitted (19 %) -> same offence, kind `oreb` |
| and-one | fitted share of made twos (8.5 %) / threes (0.9 %) -> one FT, +1 defence foul |
| possession arrow | tip loser holds it, 2H opens with the arrow holder and the arrow flips; OT opens with a jump ball (50/50). Held balls (~0.9 per game) are not modelled |
| intentional fouling when trailing late / clock-holding when leading | **not coded**: they live in the margin x time x bonus cells (a trailing late offence's defence fouls at ~0 s -> `ft`; a leading late offence runs the shot clock). Checked on real states below |
| media timeouts | do not consume game clock, no scoring effect in the sim (no evidence of one in this data); `api.media_marks(period, clock)` lists the scheduled 16/12/8/4-minute marks still ahead, bookkeeping for labelling only |
| substitutions / lineups / foul-outs | **not modelled** (team-level; the checkpoint has no player state). Declared, not faked |

### Selection effect in state tables (the central design decision)
Learned naively, the margin dependence of the tables mixes a strategic effect (fouling, holding the ball, late) with **selection** (the team that is ahead is the better team,
so it scores more per possession). Left in, that is positive feedback inside the simulator: for two league-average teams the full-game margin sd was **22.3** (conditional truth
~14.8). Collapsing the margin dependence for every clock bucket above 120 s (`margin_from_tb = 3`, count-weighted) gives **14.8** and P(OT) 3.3 % (observed 3.0 % DEV).
Team quality is carried by the per-team tilt instead. The late (<= 120 s) cells keep the margin dependence and still carry some selection; the endgame check below shows it is small.

## Interface (what the live session's ladder consumes)

```python
import sim.api as A, sim.kernel as K
m    = A.load_model()                                   # tables fitted on 2026-27 DEV (<= 2026-11-17)
st   = A.start_from_state(snapshot["state"])            # supervisor LiveState.canon(); halftime (p1, clock 0) -> 2H opening, fouls reset, arrow possession
tilt, diag = A.calibrate(m, mu_home_pts, mu_away_pts, pace_per_team, eff_sigma=.09, eff_common=.05)   # from registry Forecast extras["live_prior"]; ~1.6 s
P    = A.run(m, st, tilt, seed, n=10000)                # ONE joint set of paths (block-structured PCG64, ncaab_machine.rng semantics)
A.summary(P)                                            # remaining points home/away/combined, p_home, p_ot, box possessions, ppp, FT points, regulation histogram
A.ladder(P, strikes)                                    # p_under / p_over (final incl. OT), additional_needed, ot_contribution_over, mc_se, mc_se_block
A.spread_probs(P, lines)                                # same paths
```
`Paths` arrays (all length n): `home_final away_final` (incl. OT), `home_reg away_reg` (end of regulation), `n_ot`, `poss`, `fga fgm fta ft_pts tov oreb` (by offence side), `fouls_end`.
`Tilt(pm_mult, tov_mult, ftp, dur_scale, pace_sigma, eff_sigma, eff_common)` is the hook for a live latent posterior (per-team make multipliers, clock scale, per-path
efficiency noise). Reproducible by seed; a block regenerates exactly (`blocks=[b]`); the efficiency stream is a separate PCG64 stream so adding it never shifts the possession
draws. Speed: 20 000 paths from the tip = 2.4 s (single core, loaded machine).

Start-state rules: `possession` / `arrow` unknown -> 50/50 per path (arrow only matters for the 2H opening, held balls are not modelled); a start at a period boundary is resolved
before any possession; a decided game at the buzzer returns exactly the start state.

## Invariants (tests: `sim/tests/test_sim.py`, 10 pass)
legal scores (never below the start score, a game always ends decided, a decided game at the buzzer returns the start state exactly) · seed-reproducible and a block regenerates exactly ·
latent stream additive (sigma -> 0 leaves every possession draw untouched) · spreads, totals, winner and ladder are functions of the same arrays and reconcile to the two team scores ·
under probabilities monotone across 30 strikes · additional_needed = floor(strike)+1-current total · OT only from tied regulation paths, `ot_contribution_over` <= p_over, a start inside
overtime ends decided · FT points <= FT attempts, bonus kinds all occur, box possessions in the D-I range · checkpoint -> Start mapping (halftime p1/clock 0 -> 2H open, fouls reset, arrow
holder has the ball) · calibration hits the contract within 0.8 pts / 0.8 possessions · endgame direction (the trailing defence sends the leader to the line more).
**MC error at strikes**: binomial `mc_se` <= 0.5 pp at 10 000 paths (0.9 pp at the 3 000 used in validation); `mc_se_block` (spread of 500-path blocks) agrees (e.g. 0.34/0.49/0.45 pp vs 0.46/0.50/0.47 pp).

## Validation (full tables: `VALIDATION.md`, generated from the saved JSON by `sim/make_doc.py`)
Protocol: tables + the two latent sigmas fitted on DEV (<= 2026-11-17); EVAL (>= 2026-11-18, every 2nd game, 308 games, 924 (game, checkpoint) rows) scored once. The pregame
contract is a stand-in (prior-games form, affine-calibrated on DEV), not an M model; a registry `live_prior` replaces it.
* **Remaining regulation points (combined)**: bias +1.8 / +0.9 / +1.0 (pregame / halftime / first observed 2H media timeout, SE 1.0 / 0.7 / 0.6), RMSE 17.5 / 12.0 / 10.8, CRPS 9.8 / 6.7 / 6.1,
  80 % interval coverage 0.80 / 0.78 / 0.76, 90 % coverage 0.87 / 0.88 / 0.88, z sd 1.10 / 1.12 / 1.13: **about 10-13 % too narrow** in EVAL. Margin is better calibrated (z sd 1.03 / 1.04 / 0.99, cov80 0.81 / 0.81 / 0.80).
* **Tails**: blowouts (|margin| >= 15) are calibrated (z sd 0.96-0.99, cov90 0.92-0.95); **close games (z 1.17-1.23) and slow first halves (z 1.22-1.26) are too thin**; fast first halves are under-forecast by +3.1 to +3.3 pts (SE ~1.1), slow ones over-forecast by 0.6-1.5: the simulator has no live pace / efficiency tilt, and first-half pace persists.
* **Endgame behaviour on real states (676 EVAL games, no contract)**: from the first 2H segment with <= 180 s left the simulated P(trailing team wins) vs real is 0.321 vs 0.283 (trail 1-3, n=99), 0.117 vs 0.140 (4-6), 0.021 vs 0.036 (7-10), 0 vs 0 (11+); with <= 60 s left 0.213 vs 0.274 (1-3, n=106), 0.027 vs 0.022 (4-6); the sd of the margin change matches within ~10 % (4.5 vs 4.7, 4.2 vs 4.2, 3.9 vs 4.1 at 180 s). At 600 s the simulated margin-change sd is 7.4 vs 6.2 real (close games) and 7.0 vs 8.0 (blowouts, garbage time). All within sampling error of the bins; the learned clock / foul / hold behaviour reproduces what happens.
* **League components** (neutral simulation vs EVAL real): FGA 120.9 vs 117.8, TOV 26.5 vs 24.8, FTA 43.3 vs 40.4, FT points 30.2 vs 28.9, offensive rebounds 24.2 vs 23.3, box possessions 71.1 vs 68.6 per team: the EVAL window is slower than DEV (DEV real 72.1 possessions), which per-game pace calibration absorbs.
* **Winner** Brier 0.187 / 0.126 / 0.111; **ladder** Brier 0.214 / 0.187 / 0.180 on 1 540 strikes per checkpoint, binned probability-vs-frequency gap 5.4 / 3.1 / 4.5 pp (about 1-2x the MC error plus the width excess above).

## Failure modes and open items (read before trusting a number)
1. **Selection leak in state tables** (fixed, would recur if someone re-enables margin dependence early): margin sd 22.3 vs 14.8; late cells (<= 120 s) still carry some selection.
2. **Under-dispersion in EVAL (z sd 1.10-1.13)**: latent sigmas (team 0.09, common 0.05) were frozen on 95 DEV games where z sd was 0.91-1.03; EVAL (spent: not retuned) shows more spread. Candidates: contract error (the form contract is crude), no live pace/efficiency posterior, a different week. A registry contract with its own `total_sd` / `margin_sd` should set the latent sigmas (`calibrate(..., eff_sigma, eff_common)`); the live session's posterior is the right place for the tilt.
3. **Overtime**: simulated P(OT) 2.3-2.5 % (calibrated games; 3.3 % neutral) vs observed 6.2 % (19 of 308) in this EVAL sample (all 677 EVAL games 5.8 %; DEV 3.0 %). Totals including OT therefore show z sd 1.18-1.20 and bias +1.9 to +2.8. Not explained; do not quote OT-driven ladder tails (`ot_contribution_over`) as better than a few tenths of a point.
4. **Persistence not identified**: regressing the remaining-points residual on the first-half pace / efficiency residuals gives lambda_pace 0.07 +- 0.15 on DEV and 0.20 on EVAL (`val/persistence_dev.json`): nothing to hard-code; the bias split fast/slow halves says it exists.
5. **Feed noise kept, not cleaned**: clock resolution is 1 s; 7 % of segments after a make run > 30 s (ESPN stamps); technical-foul FTs are skipped (93.5 % of games reconcile to the box score exactly, the rest by 1-2 points); team fouls count offensive fouls as ESPN lists them; the one-and-one share inside the 7-9 bucket (pi_OO 0.22-0.24) is inferred from single-miss trips because the feed does not label shooting vs non-shooting fouls.
6. **Not modelled**: substitutions / lineups / foul-outs (no player state in the checkpoint), media-timeout effects, held balls (~0.9 / game), shot-clock violations as a separate state (they are the long-duration turnovers), possession-arrow use outside the 2H opening.
7. **Drift**: tables are one DEV fit (956 games; 653 of 1008 duration cells have < 50 observations and lean on their parents); EVAL pace is 3.5 possessions below DEV. Refit weekly (`python -m sim.build_segments && python -m sim.fit`), calibrate every game to its pace contract (done in `api.calibrate`).
8. The contract used here is a stand-in; nothing here is a statement about M1-M8. With real `live_prior` blocks the biases will move.

## Reproduce
```bash
cd ncaab/machine
U="uv run --python 3.12 --with pandas --with pyarrow --with numpy --with duckdb --with pyyaml"
$U python sim/build_segments.py          # segments.parquet from the store (read-only), ~40 s
$U python -m sim.fit                     # params_dev.{npz,json}
uv run --python 3.12 --with pandas --with pyarrow --with numpy --with pytest python -m pytest sim/tests -q
$U python sim/validate.py --split eval --stride 2 --n 3000 --eff 0.09 --common 0.05 --out ~/MomentoArchive/ncaab/sim/val/eval_main.jsonl
$U python -m sim.report ~/MomentoArchive/ncaab/sim/val/eval_main.jsonl ~/MomentoArchive/ncaab/sim/val/dev_b.jsonl ~/MomentoArchive/ncaab/sim/val/REPORT_eval.json
python -m sim.endgame_check 180 out.json ; python -m sim.component_check out.json ; python sim/make_doc.py
```
Discarded runs (kept for the record): `*_buggy_ftoreb_discard.jsonl` and `dev_base_oldcontract.jsonl` were made before two bugs were fixed (missed-final-FT rebound probability divided twice; form contract without margin calibration) and are not used anywhere.
