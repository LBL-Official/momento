# FIRST80 conditional entry filters — audit, discovery, frozen evaluation (2026-11-16/17)

Research only. No order was placed or amended, no strategy, config, service or host was touched. All Kalshi/ESPN access was public or
GET-only (PORTFOLIO read-only API). Nothing here is committed to git.

## 1. Bottom line

- **No filter survived.** Of 8 frozen candidate filters, 0 meet the frozen acceptance criteria on 2025-26 NBA; all are classified
  **UNSUPPORTED**. Do **not** change the live strategy on this evidence.
- The recorded sample cannot find a filter: 95 usable NBA live trades, only **15 non-wins**. 113 candidate filters were scanned;
  best family-wise adj p = **0.69** (0 below 0.10). With 15 losses, a filter would have to remove ~every loss to look real.
- **Closest lead (not adoptable): P4 "skip if the lead is off its peak AND 10-min price volatility > 4c".** Right sign in all 4 execution
  variants, both season halves and 4 of 7 months; skips 7% of trades, 17 wins / 12 losses. Primary (live stop-22 regime, conservative
  fill): +0.71c per contract, 95% CI [-0.25, +1.79], p = 0.07 (needs 0.00625). Under the *hold* variants it is nominally significant
  (+1.5c, p ≈ 0.00–0.01) but that is 1 of 32 (rule × variant) looks and the hold regime is not the live one. Treat as a shadow-log item only.
- **Discovery rankings did not replicate:** the two top live-ranked filters (D1 total-pace > +5, D2 fast move) gave +0.70c (CI -3.76..+5.10) and
  **-1.03c** out of sample; D2 is negative in all four variants.
- Context that matters more than any filter: the 2025-26 NBA replay of the rule is **-1.3c/contract (stop, through fill) to +0.5c (hold, touch fill)**,
  i.e. at breakeven; the live record is better (**+5.4c/contract, 85/103**) but its edge has shrunk by version: V6.2 +6.6c, V7 +0.8c, V7.3 +0.3c
  (small n; V7+ sizing is ~1.8x larger). 84.2% live win rate (Wilson 75.6–90.2%) contains the ~80% breakeven.

## 2. What was established (task 1)

**Trade history** (PORTFOLIO ledger, 137 closed rows; `data/canonical_ledger.csv`):

| Group | Trades | Wins | Net $ | Handling |
|---|---|---|---|---|
| bot_1 FIRST80 NBA | 103 | 85 | +2,079.27 | PRIMARY |
| bot_1 FIRST80 NCAAB | 17 | 15 | +439.97 | PRIMARY, separate; descriptive only (n too small, 2 non-wins) |
| bot_2 2839MRRV | 3 | 0 | -99.97 | excluded (different strategy) |
| manual (web/desk) | 14 | 10 | -964.93 | excluded (13 NBA −3,764.58; 1 other +2,799.65) |

**Reconciliation:** all 98 rows of the independent 2026-11-05 snapshot (`first80_v7_lossday_2026_11`) match the current ledger exactly
(ticker, opened time, net, contracts, exit type: 0 mismatches); 39 rows are new. No duplicate tickers; attribution EXACT for all 120 bot_1 rows;
13 NBA + 2 NCAAB exits are stop-outs (`CLOSED`), the rest settle. Flags kept in the ledger: partial/many-fill trades, fractional counts, 2 tiny
(<10 contracts) pre-V5 trades and anomalous entry prices (<70c), all excluded from discovery. **Not done:** re-derivation from raw Kalshi fills for
trades after 2026-11-05 (the ledger is the source; raw fills exist only through 11-05) and the bot WAL (true signal time) for the same period.

**Versions (not merged):** `data/strategy_versions.json` from the release repo's deployment commits. Entry rule is constant (maker bid at ask−1 following
the ask up to 81/82, abandon at ask 86, strict consumption); the exit is **hold to settlement through 2026-10-23**, **taker stop at ask ≤22 from
the V6.2 owner decision (2026-10-23)**; sizing moved 150 bps → V7 risk-based (R = 2% of HWM at the 22c stop) → V7.1–7.3 closing-line tiers and
entry-execution fixes. Discovery uses each trade's *realised* result under its own regime (24 hold, 71 stop). Raw cash and standardised
returns (c/contract, per $ at risk) are both in `out/ledger_summary_by_version.csv`.

## 3. Features at the decision (task 2–3)

`FEATURE_DICTIONARY.md` (definitions, units, source, lookback, availability, missing treatment, bins). Decision time = replay trigger (first taker
BUY print ≥ 80 after a print < 80, same team). Fill is later (median 9.6 s, p95 226 s); 7 of 103 fills precede the replay trigger, so state can
differ from the bot's by seconds. 97 of 103 NBA trades match a replay signal; 95 enter discovery. Built: F1–F16 + G1–G10 (flow, drawdown from peak,
TOV/OREB/FTA, shrunk TS%, possession counts). **Not evaluable** (no point-in-time source here, no proxies): possession, fouls/bonus, timeouts,
lineups/rest, quote age/spread/depth, sportsbook no-vig close (F1 = last Kalshi print before tip is the pregame proxy).

## 4. Discovery buckets (task 4–5)

`out/discovery_buckets.csv` (every feature × fixed basketball bin: trades/games/dates, W/L/stops, Wilson win rate, EV c and per $, avg win/loss,
retention, profit share, longest non-win streak, drawdown, coverage, date-cluster bootstrap CI), `out/chart_discovery_buckets.png`,
`out/discovery_candidates.csv` (113 filters, FWER permutation), `out/search_ledger.json` (every feature, edge, candidate). Bins were fixed in code
before splitting outcomes; no quantile is learned. Buckets with n < 20 are flagged exploratory. Example: lead > 9 → 52/60 wins, +8.1c; lead 1–5 →
4/6, −9.7c (n = 6, exploratory). Post-entry excursions were not used as features.

## 5. Frozen rules and the 2025-26 evaluation (task 5–6)

`FROZEN_MANIFEST.json` (+ `.sha256`, `rules.py` hash checked at evaluation) written before any 2025-26 outcome was joined to the rules. 6 a-priori rules
(P1 no lead, P2 shrinking lead, P3 opponent run, P4 shrink × volatility, P5 thin lead for time, P6 underdog × thin lead) and 2 discovery-ranked (D1, D2).
Bonferroni α = 0.05/8. Missing feature → not evaluable (leaves baseline and filtered). Identical execution assumptions on both sides.

**Data exposure (labelled):** 2025-26 NBA built FIRST80 and was the DEV set of the 2026-11-05 preregistered scan (0 survivors); it is **not** a holdout.
I also read that scan's top-15 DEV buckets before choosing rules (G-features and P-rule cuts were never scored on DEV, but the contamination is real).
The engine is the repo's **trade-tape replay**, not OHLC candles: `through` (taker SELL strictly below our bid) vs `touch` (at or below) brackets the passive-fill
ambiguity; stops are taken from real SELL prints with a 2 s delay and partial sells. A candle-only (bid-close) evaluation was **not** run.

Primary = stop-22 / through (baseline −1.28c, 416 fills; drawdown 1,031c cum). Paired Δ EV (c per filled contract), `out/dev_eval.csv`:

| Rule | skipped (W/L) | stop-through Δ [95% CI] | p (random skip) | stop-touch | hold-through | hold-touch | class |
|---|---|---|---|---|---|---|---|
| P1 no lead | 4 (2/2) | +0.07 [-0.18, 0.38] | 0.30 | +0.03 | +0.29 | +0.23 | UNSUPPORTED |
| P2 shrinking lead | 16 (10/6) | +0.24 [-0.43, 0.95] | 0.25 | +0.25 | +0.69 | +0.66 | UNSUPPORTED |
| P3 opponent run | 1 (0/1) | +0.10 | 0.25 | +0.09 | +0.19 | +0.18 | UNSUPPORTED (skips ~nothing) |
| P4 shrink × vol | 29 (17/12) | +0.71 [-0.25, 1.79] | 0.07 | +0.71 | +1.57 | +1.48 | UNSUPPORTED (closest) |
| P5 thin lead/time | 7 (4/3) | +0.09 [-0.28, 0.55] | 0.28 | +0.06 | +0.14 | +0.09 | UNSUPPORTED |
| P6 underdog thin | 7 (6/1) | −0.19 [-0.52, 0.17] | 0.87 | −0.16 | −0.11 | −0.09 | UNSUPPORTED |
| D1 total pace hi | 270 (195/75) | +0.70 [-3.76, 5.10] | 0.39 | −0.12 | +0.92 | −0.11 | UNSUPPORTED |
| D2 fast move | 263 (193/70) | −1.03 [-5.37, 3.30] | 0.68 | −2.18 | −2.65 | −4.00 | UNSUPPORTED |

Season-half, leave-3-best-dates-out, monthly, drawdown and profit-retained columns are in the CSVs; `out/chart_dev_delta_by_rule.png`. Skip-type
filters (P-rules) keep ≥ 93% of trades and change nothing material; the two keep-only filters retain ~35% and still do not beat baseline reliably.
Team dependence and latency beyond through/touch were not examined. Note P1/P3/P6 skip ≤ 2 live trades, so the live record gives them no support either way.

## 6. Deployment decision and prospective shadow (task 7)

All 8: **Unsupported** by the frozen criteria. None is ready for live. Rules are implemented only as `shadow_evaluator.py` (disabled unless
`FIRST80_FILTER_SHADOW=1`, no order code, not wired into any service); production is untouched.

Frozen prospective protocol (proposed; not started): log every baseline FIRST80 signal (accepted and would-skip) for **all 8 rules** with their decision-time
features, then join outcomes. Primary test P4 only; the others are logged for free. Pass = the same frozen criteria (Bonferroni across the rules kept). **Power
warning:** P4 skips ~7% of trades; random-skip noise on Δ is ≈ 0.47c at n = 413 and the plausible effect is ~0.7c, so reaching significance needs roughly
**3x the 2025-26 sample (~1,100+ signals, about 3 seasons)**. A one-season shadow can falsify a large effect, not confirm a small one.

## 7. What remains untestable / limits

NCAAB (17 live trades, no NCAAB 2025-26 pipeline here); possession/foul/bonus/lineup/timeout features; spread/quote age; sportsbook de-vigged close; candle-only
evaluation with intrabar-ambiguity modelling; true decision time from the bot WAL; raw-fill reconciliation after 11-05; sizing/exposure-limit simulation (returns
are per contract, so position-size changes cannot masquerade as signal quality, but concurrency caps were not simulated).

## 8. Reproduce

```bash
cd /Users/user/Desktop/Momento
PY=ROLLER/.venv/bin/python; S=research/first80_conditional_filters_v1
$PY $S/pull_ledger.py                       # PORTFOLIO GET only -> data/raw (needs the :3401 tunnel)
cd $S && $PY fetch_public.py                # public ESPN/Kalshi GETs, cached (~30 min, rate limited); writes cache/game_index.json
$PY build_signals.py holdout && $PY build_features.py holdout && $PY extra_features.py   # 2026-27 live-era signals + F1-F16 + G1-G10 (dev files are copied from first80_bucket_ev_v7/data)
$PY build_ledger.py                         # canonical ledger + reconciliation + decision-time join
$PY discovery.py                            # live discovery buckets + FWER permutation (seeded)
$PY freeze_manifest.py                      # FROZEN_MANIFEST.json (run BEFORE evaluate_dev.py)
$PY evaluate_dev.py                         # 2025-26 evaluation; asserts rules.py hash == manifest
/Users/user/Projects/kalshi-desk/.tools/uv/uv run --python 3.12 --with matplotlib --with pandas --with numpy --with pyarrow python make_report_assets.py
```
Seeds are fixed in each script. `cache/` links to `first80_bucket_ev_v7/cache` (git-ignored public GET cache); `*.py` files `v7common/features_lib/build_*.py/fetch_public/baseline`
are vendored from v7 with the live window extended to 2026-11-17 (`fetch_public.py` HO_LAST, `build_live.py` LAST_MS).
