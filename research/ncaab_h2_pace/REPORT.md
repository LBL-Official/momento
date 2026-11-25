# NCAAB live totals after a slow start — report (2026-11-24)

Research only; no orders, no production change. Runner: `extract.py` → `meta.py` → `panel.py` → `analysis.py` →
`path.py` (all in this folder, memory-capped, one heavy job at a time). Protocol frozen before outcomes were read:
`PROTOCOL.md`, `config_frozen.json`, `FREEZE.sha256` (2026-11-24T22:19Z). Full tables: `results/RESULTS.md`,
history: `HIST_SCORING.md`.

**Data (ours only).** Quotes and prints come from the archive's normalized `ticker_updates`/`trades` on S3 for
every strike of every `KXNCAAMBTOTAL` ladder (plus spread and winner contracts for the pregame priors), Nov 2–24.
Game state comes from our ESPN feed with receipt stamps. Strikes, results and ESPN links come from the archive
catalog. Neutral-site and D-I status come from the raw ESPN scoreboards in our tape. No Kalshi API data feeds any test.

**Split.**
- DEV: Nov 2–17, 695 games.
- EVAL: Nov 18–23, 251 games. This is the repo's unexposed 2026-27 block, read once.
- History for scoring only: 2024-25 and 2025-26 P5 play-by-play, 1,637 games.
- Excluded: App State–Yale, Ole Miss–BYU (traded on the same idea), and the whole Nov 24 slate.

## 1. The motivating trade (worked example, excluded from everything)

| Time (UTC) | Game state (ESPN) | 113 ladder, yes bid/ask | Event |
|---|---|---|---|
| 21:08:08 | 31–24 (55), **16:15** left, between free throws | 56/57 | Order created: buy NO 44¢, 600 contracts, later raised to 800 |
| 21:08:53 | 31–25 (56), 15:54 | 55/58 | Screenshot state |
| 21:11:14 / 21:11:44 | 33–28 (61), 14:45, TV timeout | 55/56 | Fills of 4.33 and 20.78 |
| 21:13:08 | 33–30 (63), 14:34, **Yale layup the same second** | 54/56 | **774.89 filled** |

- **Cost:** maker fees $3.4497 on $352.00 → $355.45, 44.43¢ all-in. Settled under (final 107): +$444.55 gross.
- **Order state:** H = 58 in 16.25 min → 3.57 pts/min required vs 2.32 observed, +54% acceleration.
- **What each benchmark said at that state:**

  | Benchmark | Final-total forecast |
  |---|---|
  | Straight line | 92.6 |
  | +7.75 rule | 97.9 |
  | Pregame-share benchmark (DEV curve × the 135.5 pregame total) | **112.4** |
  | Market median | ~113.5 |

  The market was pricing the pregame expectation, not the first-half pace.
- **Fill quality:** 97% of the position filled as a resting maker order, in the same second as an over-favourable
  basket. That is classic adverse selection.

## 2. Did +7.75 hold, and what predicts remaining scoring?

**Mean D = 2H − 1H points:**

| Sample | Mean D | 95% CI |
|---|---|---|
| History | 7.80 | 7.14–8.53 |
| DEV | 7.79 | 6.77–8.84 |
| EVAL | 6.07 | 4.14–7.91 |

- **On average, yes.**
- **Conditionally, no.** D is about +16 after a low first half and about −1 to −5 after a high one, which is
  regression to the mean. With the pregame total known, first-half points add ~nothing to second-half points
  (history: 2H ≈ 13.6 + 0.43 × pregame total).
- **Where the uplift comes from:** free throws (+7.5 of the 7.8). Pace is flat.

**Headline table 1: MAE of remaining regulation points (EVAL, games ≈ 248)**

| Clock | A straight line | C +7.75 | C'' clock curve | B pregame share | D possession model |
|---|---|---|---|---|---|
| Halftime | 13.0 | 12.2 | 12.2 | 9.6 | **9.5** |
| 16:00 (primary) | 11.0 | 10.4 | 10.5 | 8.3 | **8.3** |
| 8:00 | 7.5 | 7.1 | 7.2 | 6.7 | **6.6** |
| 4:00 | 5.5 | 5.3 | 5.2 | 5.1 | **5.0** |

- **Straight line:** always worst, with a +6 point bias.
- **+7.75 rule:** beats the straight line but loses ~2 points of MAE to anything that uses the pregame total.
- **Late game:** remaining scoring speeds up 25–40% over the observed rate at 4:00 with margins of 4–10
  (fouling), and OT risk is 18% when within 3.

## 3. Does anything add information beyond the live market?

**Headline table 2: EVAL log-loss change vs a calibrated market (negative = worse); primary panel, 243 games**

| Feature family | ΔLL [95% CI] |
|---|---|
| Adjusted gap (z) | −0.0016 [−0.0038, +0.0005] |
| Pace + efficiency | −0.0051 [−0.0095, −0.0007] |
| 3PA rate / share / % | −0.0018 [−0.0049, +0.0012] |
| Closeness (margin, margin/√time) | −0.0032 [−0.0105, +0.0040] |
| Bonus / FT | −0.0059 [−0.0183, +0.0074] |
| All | −0.0062 [−0.0137, +0.0013] |

- **Across all panels** (2,279 rows, 251 games): nothing improves; closeness is significantly worse.
- **Calibration:** the raw market is already calibrated (raw 0.652 vs calibrated 0.651).
- **What this means:** the market's center sits on the possession model's forecast. The median z at the 50%
  strike is ~0, and |z| ≥ 1 occurs in only 3–6% of games.

## 4. Economics (taker = executable ask 2 s after our scoreboard receipt; maker = price benchmark only)

**Headline table 3: net ¢/contract after fees, game-clustered 95% CI**

| Rule | Split | Games | Taker net | 95% CI | P(≥ +1.25¢) | Maker price benchmark |
|---|---|---|---|---|---|---|
| U1: z ≥ 1 & accel ≥ 30% (frozen) | DEV | 10 | −0.1 | −24.2 … +18.9 | 0.47 | +9.1 |
| U1 (frozen) | EVAL | 3 | +5.3 | +0.9 … +7.5 | 0.96 | +10.3 |
| Raw accel ≥ 30% | EVAL | 40 | −10.0 | −24.4 … +5.4 | 0.07 | −5.9 |
| Raw accel ≥ 50% | EVAL | 7 | +2.1 | −28.6 … +29.8 | 0.53 | +6.2 |
| All primary (benchmark) | EVAL | 242 | −4.3 | −10.2 … +1.7 | 0.05 | +0.4 |
| Full ladder z ≥ 1 | DEV / EVAL | 437 / 220 | +1.9 / **−2.8** | … / −6.9 … +0.9 | 0.51 / 0.01 | |

- **U1 has 3 EVAL games.** That is not evidence; it does not support +1.25¢.
- **The maker column is the resting-bid price.** Whether those orders fill is unknown, and the motivating trade
  shows fills arrive on adverse baskets.
- **Capacity (prints only; queue depth isn't in our quote projection):** in the 5 min after a primary decision,
  ≥ 800 contracts printed at or better than the taker entry in 43% of EVAL states (31% DEV). Within 60 s it was 15%.
- **Price path (secondary):**
  - A +3¢ exit on the executable NO bid is reached first in 44% of EVAL entries; a −10¢ stop in 55%.
  - Spreads of 3–13¢ and fast quote swings make it −8¢ net per contract.
  - The path offers no edge either.

## Direct answers

1. **Was the 54% acceleration statistic informative on its own?** No. Under rates by raw-acceleration bin track
   the market (EVAL 30–50% bin: 44% under vs market 53%). Buying every ≥30% case lost 10¢ (EVAL).
2. **What made it misleading?** The pregame total. A slow first half in a game priced at 135 still projects ~72
   second-half points, so the "required" rate looks extreme against the first-half rate but is ordinary against
   the pregame rate. Late fouling (+25–40% scoring rate at 4:00 for margins 4–10) and overtime (18% at ≤3 points
   with 4 min left) do the rest. An 11+ lead at 16:00 later fell to ≤10 in 25–38% of games, so a big lead does
   not protect the under. Pace (possessions) barely changes between halves; the rise is free throws.
3. **Did any predeclared rule earn positive net EV?** U1 was positive on 3 EVAL games, too few to mean anything.
   It was flat on DEV. Nothing supports +1.25¢ per contract with confidence.
4. **What execution evidence is missing?**
   - Order-book depth and queue position at entry: the quote projection carries no sizes, and the deltas table
     wasn't reconstructed for depth.
   - Real maker fill rates.
   - ESPN receipt is 15–60 s behind the event, so a faster feed could change taker timing.
   - The study used 251 EVAL games and ~3 weeks of 2026-27 ladder history. Prospective games from Nov 25 are the
     next holdout for any new idea formed after reading EVAL.
