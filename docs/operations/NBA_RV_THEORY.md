# NBA RV Theory Bot (`nba-rv-theory-001`) — SHADOW ONLY

Strategy family `NBA_RV_THEORY`. Same-game relative value across Kalshi NBA full-game winner,
spread and total contracts. **MODE=SHADOW, LIVE_EXECUTION=false, structurally.** The service
cannot submit an order: its only order sink is `ShadowExecutionRouter` (no venue client, no
credentials), the package contains no order-endpoint symbols (`safety.forbidden_import_scan`),
the installer refuses a bundle that does, and the Kalshi credential is a dedicated research key
used only to sign the WebSocket handshake (unsigned public REST otherwise).

| item | value |
|---|---|
| package | `ROLLER/roller/nba_rv_theory/` (pure python; `websockets` + `cryptography` only) |
| tests | `ROLLER/tests/test_nba_rv_theory_{engine,leakage,safety_replay}.py` (+ `nba_rv_fixtures.py`) |
| deploy | `deploy/nba-rv-theory/` (bundle → S3 → SSM install; systemd unit `momento-nba-rv-theory.service`) |
| host | EC2 `momento-nba-rv-theory` (t4g.small, us-east-1a, **its own instance**; the 512 MiB `momento-paper` nano holding NBA-001/MLB is never touched) |
| role | `momento-nba-rv-theory-ec2`: SSM core + `GetSecretValue` on `momento/kalshi/nba-rv-theory*` + `GetObject` on `nba-rv-theory/*` only (no production secret access) |
| state | `/var/lib/momento/nba-rv-theory/{status.json,store/}` |
| desk | `GET /momento/execution/nba-rv-theory` on `:8791` (read-only SSM observe, `roller.momento.nba_rv_theory_runtime`) |
| runbook | `deploy/nba-rv-theory/nbarv-ssm.sh <instance> "<cmd>"` for journal/status reads |

## Thesis and doctrine

`M = home − away`, `T = home + away`. Winner = `M > 0`; spread "team wins by more than K" = `±M > K`
(`strike_type=greater`, half-point strikes; an integer strike pushes to NO because "more than" is
strict); total "over U" = `T > U`. Pregame information defines a prior over `(M, T)`; score, clock and
non-target market information transform it; same-game contracts must stay coherent with the
current conditional distribution. The tradable signal is the **leave-one-out** residual: the
target contract's own price never enters its fair value (`tests/test_nba_rv_theory_leakage.py`
moves the target 35→30 and asserts the fair is bit-identical while the residual grows).

Two signal types are logged and never mixed: `STRUCTURAL_RV` (target family excluded; the only
one that produces shadow trades) and `CROSS_VENUE_DIAGNOSTIC` (BetOnline same-line vs Kalshi,
logged only).

## Existing infrastructure reused (audited 2026-10-07)

* **BetOnline**: `roller.ontologic_x.betonline.{client,parse}` (public offering API, `league` +
  `get-event`, proportional no-vig). Audit: cadence floor 30 s (`cadence_for("BETONLINE")`, the
  Ontologic job runs once per day); lists only the regular-season board (no preseason games);
  spread + total priced ~2 weeks out, moneyline later; `LiveBettingID` is null and the live
  endpoints answer 403 → **in-play lines are not exposed**. The feed is therefore a pregame prior
  source polled every 60 s (30 s while games are live); whether lines move in play is measured
  (`identical_since`, `change_count`), never assumed. Raw league/event payloads are stored
  (`_global/raw_betonline_league.jsonl` on change, `raw_betonline_event.jsonl`).
* **Kalshi**: WebSocket semantics and allowlist from the archive collector
  (`research/kalshi_archive/collector/src/{protocol,ws,book,core}.rs`): channels
  `orderbook_delta|trade|ticker|market_lifecycle_v2`, commands
  `subscribe|unsubscribe|update_subscription(add_markets|delete_markets|get_snapshot)`, one sid per
  channel, `ok` consumes a seq, seq-gap → `get_snapshot` → resubscribe → reconnect. Book units
  (e4 prices, hundredth quantities, `ask = 10000 − best NO bid`) match `book.rs` and the production
  `CanonBook`. Handshake signing = `crates/kalshi/src/auth.rs` (RSA-PSS SHA-256,
  `"{ts_ms}GET/trade-api/ws/v2"`). Fees = port of `strategies/nba/src/fees.rs` (verified for
  KXNBAGAME; KXNBASPREAD/KXNBATOTAL report the same `quadratic_with_maker_fees`×1 on the series
  endpoint but are **unverified against fills**).
* **Mapping / game state**: ESPN scoreboard (same endpoint/fields as `apps/nba-001/src/v1/espn.rs`),
  Kalshi↔ESPN join by explicit abbreviation alias table + date (never fuzzy), BetOnline join by an
  explicit full-name table. Team catalog mirrors `nba_teams_v1.json`.
* **Deployment**: the NBA-001 pattern (S3 bundle, sha256 check, SSM `AWS-RunShellScript` as root,
  secret fetched by `ExecStartPre` into `/dev/shm`, `Restart=always`, `WatchdogSec`, `status.json`
  heartbeat, read-only SSM observe for the desk).
* **Not reused**: FIRST78/FIRST80 signal state, thresholds, stop logic, batch/compounding, the
  NBA-001 ledger, `authorization.json`, any order path. No file feeding `momento-nba-001` or
  `momento-live` was modified.

## Architecture

`Kalshi WS` / `BetOnline` / `ESPN` → single asyncio event queue → `Engine.on_event` (one
`GameActor` per game, no shared mutable state) → `model.fit_game` (slow path, cached) →
`_evaluate` fast path (cached fair → executable residual → gates → risk → episode) →
`ShadowExecutionRouter` → `EventStore` (append-only JSONL by `date/game/stream`).

Two speeds: the slow path refits on BetOnline/game-state changes and on non-target book changes
throttled to 250 ms (≈4 ms for 11 games × 48 leave-one-out fits on the t4g.small); the fast path
reads the cached `FairValue` (median ≈70–110 µs, p99 ≈190 µs; benchmark test and `status.json
engine_latency_us`). Ordering invariant: everything due at or before an event's time (simulated
arrivals, counterfactual snapshots, timeouts) is resolved against the books **before** the event
is applied, which is what makes "book at simulated arrival" exact and replay deterministic.

## Model V1 (`NBA_RV_V1_NORMAL_LOO`)

Independent normals for `M` and `T` (ρ = 0, documented limitation).
State prior with `f` = fraction of regulation time remaining, `d` = current margin, `s` = points:
`mu_M = d + f·mu_M0`, `sigma_M = max(1.5, 13.0·√f)`; `mu_T = s + f·mu_T0`, `sigma_T = max(2, 20·√f)`.
Defaults (`sigma_margin_full=13`, `sigma_total_full=20`, line sd 1.5/2.5) are **UNCALIBRATED_PRIOR_DEFAULTS**
(documented empirical NBA ranges), flagged in every prior record; calibration from history is a
follow-up and must be chronological.
Pregame prior `(mu_M0, mu_T0)`: BetOnline spread/total when mapped and open (`BETONLINE_SPREAD/TOTAL`),
otherwise a flagged fit of the Kalshi non-target ladders (`KALSHI_NONTARGET_LADDER`). It follows
pregame information until tip-off and is then frozen.
Market update: every permitted two-sided quote with predicate `X > K` is a measurement
`K = mu − sigma·Φ⁻¹(p)`; weighted least squares (weights 1/half-spread²) gives `mu_mkt`,
`sigma_mkt` and their standard errors; the posterior `mu` is precision-weighted with the state
prior, `sigma` a configured blend. Leave-one-out rebuilds the sums from the admitted points only.
Uncertainty: delta method on `(mu, sigma)` plus `model_logit_noise` → `sd_logit`; `p_lcb/p_ucb`
at `confidence_z = 2.326` (the original 99 % bound idea).
Residual: `r = logit(p_exec) − logit(p_fair)`, `z = r / sqrt(sd_logit² + half_spread_logit²)`,
`RV_SCORE = Φ(z_mid)`. Entries use the executable side (ask for a YES buy, bid for a NO buy);
exits use the opposite side. `SAFE_EDGE = 100·p_lcb − ask − fee − 1c slippage − 1c adverse` (YES);
mirror for NO. Signal only when `|z| ≥ 2.0`, safe edge > 0.5c, the game is warm (≥ 90 % of books snapshotted OR the
subscription has been live ≥ 10 s with at least one snapshot: Kalshi sends no snapshot for an empty
book, so the fraction alone is never met in play; a reconnect resets warm) and ≥ 3 non-target points exist.

## Episodes, shadow execution, exits, locks

* Episodes per (ticker, side) with hysteresis: open at `|z| ≥ z_entry=2.0`, close at `|z| ≤ z_exit=0.75`
  or sign flip, re-arm only after `|z| < z_reset=1.0` and 2 s. One persistent dislocation = one
  episode (tested under 200 oscillating requotes).
* Shadow taker entry: 10 contracts at the executable price, limit +2c, resolved against the recorded
  book at `decision + L` for `L ∈ {0,50,100,150,250,500,1000} ms`; positions/exits/P&L are carried
  for scenarios 0 and **100 ms** (primary). Maker alternative: joins the near side; credited only
  when qualifying prints exceed queue-ahead + size (never assumed).
* Exits: residual convergence (executable-side `|z| ≤ z_exit`), thesis invalidation (fair moved ≥ 3c
  toward the entry and raw edge ≤ 0), timeout (600 s), settlement (ESPN final), lock.
* Locks: exact winner complement (`A + B + fees < 100`) on every evaluation; one-extra-leg
  separable superhedge over payoff vectors on ticks; the hedge leg is simulated like any order and
  the package closed `LOCKED` with the guaranteed profit.
* Counterfactuals: every signal schedules snapshots at 10 ms…5 min recording bid/ask, fair,
  residual, z, safe edge, still-exists, hypothetical executable P&L, converged, fair-moved.
* Risk (shadow): ≤ 2 positions per game, ≤ 8 total, direction exposure per (game, variable),
  notional cap, one position per (ticker, side), ≤ 24 active episodes.
* Gates (every reject logged with reasons): `STALE_KALSHI` (connection liveness), `RESYNCING` /
  `BOOK_SEQUENCE_GAP`, `GAME_STATE_UNCERTAIN` (age / clock-or-score backwards), `MARKET_SUSPENDED`,
  `QUOTE_TOO_WIDE`, `NO_DEPTH`, `MODEL_UNCERTAIN`, `INSUFFICIENT_INFORMATION`,
  `LIKELY_STALE_EXTERNAL_QUOTE`, `STALE_EXTERNAL` (only when `external_required_for_entry`),
  `GAME_FINAL`, risk reasons.

## Event warehouse and replay

`<state>/store/<YYYY-MM-DD>/<game_key or _global>/<stream>.jsonl`, append-only, never rewritten.
Raw streams: `ws_frames` (verbatim), `raw_kalshi` (parsed per game), `raw_espn`,
`raw_betonline*`, `raw_markets`, `raw_conn`, `ticks`. Derived: `norm_market`, `norm_state`,
`norm_external`, `prior`, `model`, `fair` (≤ 1 Hz per game), `signals`, `episodes`,
`shadow_orders`, `shadow_fills`, `positions`, `exits`, `counterfactual`, `locks`, `settlement`,
`rejects`, `health`. Replay: `python -m roller.nba_rv_theory replay --root <store> --day <date>`
re-runs the raw streams through a fresh engine and compares digests of every deterministic
stream (exit 0 == identical). Parquet projections are produced on the research host, not on the
service.

## Operations

```bash
# observe (read-only)
deploy/nba-rv-theory/nbarv-ssm.sh i-0959befcd2afcd7f3 "systemctl status momento-nba-rv-theory --no-pager | head -5; journalctl -u momento-nba-rv-theory -n 20 -o cat"
# or via the desk API
curl -s http://127.0.0.1:8791/momento/execution/nba-rv-theory | python3 -m json.tool | head -40
# upgrade: commit, then
BUILD_ID="$(date -u +%Y%m%dT%H%M%SZ)-$(git rev-parse --short HEAD)"; deploy/nba-rv-theory/nbarv-bundle.sh "$BUILD_ID"
deploy/nba-rv-theory/nbarv-ssm.sh i-0959befcd2afcd7f3 "aws s3 cp s3://momento-paper-artifacts-895492487332/nba-rv-theory/build/$BUILD_ID/nbarv-install.sh /tmp/i.sh --region us-east-1 && chmod +x /tmp/i.sh && /tmp/i.sh s3://momento-paper-artifacts-895492487332/nba-rv-theory/build/$BUILD_ID $BUILD_ID <sha256>" 900
# pull the store for research (read-only on the host)
aws ssm ... "tar -czf - -C /var/lib/momento/nba-rv-theory store" is too large for SSM; use the archive job (follow-up) or S3 PutObject under nba-rv-theory/archive/.
```

Startup prints `MODE=SHADOW`, `LIVE_EXECUTION=false`, the safety self-test, storage probe,
credential purpose, mapping summary, BetOnline and Kalshi REST checks, then begins capture.


## V2 (2026-10-08): calibrated sigma, real BetOnline board, mechanism classification

**Model `NBA_RV_V2_CALIBRATED_SIGMA`** (calibration `NBA_RV_SIGMA_V2_2024-25DEV_2025-26VAL`, file
`research/nba_rv_theory/calibration/CALIBRATION_V2.json`, script `calibrate_sigma.py`, tables
`CALIBRATION_V2.md`). Chronological splits: DEV = 2024-25 possession-level state (1,315 games,
275k rows), VAL = 2025-26 games tipping before 2026-02-01 (766 games), HOLDOUT = 2025-26 from
2026-02-01 (586 games, touched once). Residuals `R_M = M_final − d`, `R_T = T_final − s − f·mu_T0`.
Findings and the chosen form:

* `sigma_M(f) = 15.24 · f^0.467` (V1: `13·√f`). The exponent is close to ½ (sqrt-time survives in
  shape) but V1's level was ~25 % low in every time bin. The level is the DEV no-line level
  (16.01) times a with-line factor 0.952 estimated on VAL with the Kalshi pregame moneyline as the
  only historical line; HOLDOUT check sd ratio 0.992, 90 % coverage 0.902, 99 % coverage 0.988.
* Late-game heteroskedasticity is real: in the last 4 minutes tied games (|d| ≤ 3) have 1.47× the
  power-law sd, blowouts 0.87–0.93×. V2 applies these Q4-late multipliers; all other time × margin
  cells are within ±5 % of 1.
* `sigma_T(f) = 18.55 · f^0.350` (V1: `20·√f`), conditioned on the DEV season-mean total because no
  historical sportsbook total exists; VAL/HOLDOUT sd ratio 1.06/1.01, 90 % coverage 0.91. A pace
  projection fit was rejected (a power law does not fit it). With a real pregame total the early
  sd is somewhat smaller than modelled: flag `TOTAL_SIGMA_NO_HISTORICAL_LINE`.
* `rho(R_M, R_T | state)`: within ±0.03 overall in every time bin; conditional on who leads it is
  −0.25 (home leading, Q4 mid) / +0.19 (home trailing, Q4 late). V2 keeps ρ = 0 for valuation; a
  leader-conditional dependence model is the next ablation, not a deployment.
* Ablation stream `fair_ablation` logs `PRIOR_ONLY` (state + pregame prior, no ladder) and
  `NO_SAME_FAMILY` (spread target ← winner points only; total target ← prior only; winner target ≡
  baseline) beside the baseline so the calibration report compares Brier/log loss per model id
  prospectively. Under ρ = 0 total information cannot change winner/spread fair values by
  construction, so the "spread+total" winner variant is identical to the baseline and is not logged.

Every fair value, signal and model record now carries `model_version`, `model_id`,
`calibration_version`, `calibration_hash`, `config_fingerprint` and `code_commit`. V1 records
(2026-10-07, `NBA_RV_V1_NORMAL_LOO`) are immutable; a V2 replay of that day is labelled
`RETROSPECTIVE_REPLAY_V2_2026-10-07` under `/var/lib/momento/nba-rv-theory/retro/`.

**BetOnline (corrected).** The same public offering API serves the preseason board under league
key `Preseason` (and the regular-season board under `NBA`); the league payload carries spread,
moneyline and total, so one request per key per poll covers every game. V2 polls both keys with a
time-to-tip cadence (60 s > 6 h, 30 s > 1 h, 10 s > 10 min, 5 s to tip, 10 s for 30 min after,
then 60 s; floor 5 s; exponential backoff on failures/blocks) and tracks per-board freshness
(`BETONLINE_FRESH / UNCHANGED / STALE / SUSPENDED / MISSING / ERROR / POSTTIP_ACTIVE /
POSTTIP_FROZEN`; STALE needs elapsed time AND other boards moving). Raw league payloads are stored
on change, every poll's timing in `betonline_polls`, de-vig by proportional and power methods with
raw odds preserved (`devig.py`). The prior follows the board until tip and freezes with a
`PREGAME_PRIOR_VERSION` (`prior_id`); post-tip observations go to `live_external`, never to the
prior. Measured 2026-10-07/08: games leave the board at tip (POSTTIP_FROZEN), so no in-play lines
exist through this path; the live-external ablation stays dormant until a permitted post-tip source
appears.

**Fees.** No fills exist for KXNBASPREAD/KXNBATOTAL anywhere (the winner series itself is verified by
analogy to WNBA/MLB fills). Both ladders are `FEE_UNVERIFIED`: an extra 1c buffer enters SAFE_EDGE,
the service checks `/series/{ticker}` fee metadata at startup and every 50 REST calls, and a
mismatch blocks that family (`FEE_MISMATCH`).

**Reports** (`python -m roller.nba_rv_theory report --root <store> [--days …] --label …`; the host
runs it after the daily archive and exposes `report_summary.json` through the desk endpoint):
MODEL_CALIBRATION (Brier, log loss, reliability, game-block bootstrap, baseline vs PRIOR_ONLY),
MICROSTRUCTURE (|z| buckets 2–2.5/2.5–3/3–4/4+, survival at 50…1000 ms, convergence decomposition
TARGET_PRICE / FAIR_VALUE / MIXED with `delta_market`/`delta_fair`, mechanism classification
ASYNC_KALSHI_REPRICING / PERSISTENT_STRUCTURAL_RV / FAIR_VALUE_MOVED / GAME_STATE_FEED_ORDERING /
EXTERNAL_PRIOR_DRIVEN / STALE_EXTERNAL_ARTIFACT / UNKNOWN with confidence+reason, family lead/lag at
10 ms…2 s, 100 ms accessibility = safe edge > 0 AND depth ≥ order size at simulated arrival) and
EXECUTION (fill rate by latency, decision-vs-arrival gap, fees, realised P&L by scenario/reason).
The season aggregate (`--label season` over every day, deterministic) adds breakdowns of signals,
entries, 100 ms accessibility, target-price convergence and realised 100 ms P&L by family, game
period, liquidity tercile (depth at decision), mechanism and season, plus per-period lead/lag.
Preseason/regular/postseason are tagged from ESPN `season_type` and never pooled by default. On the
host only the per-day report runs (memory-capped, after the daily archive); the season aggregate
runs on the research host from the S3 archive (`nba-rv-theory/archive/`).
Thresholds (`z_entry/z_exit/z_reset`, buffers, timeout) are unchanged from V1 and must not be tuned
on the prospective stream.

**Store robustness (2026-10-08 incident).** A restart mid-write left a corrupt gzip tail; the
uncaught error made every append raise and the WebSocket consumer reconnect in a loop (no frames
for 1.7 h). Since b2a3f51 a gzip stream whose tail is unreadable is never appended to (writing
continues in `stream.segNNNN.jsonl.gz`; readers merge plain, gzip and segments in order), appends
never raise into the engine (`store.errors` in status.json), and the WebSocket loop isolates
consumer errors (`consumer_errors`). After every deploy check both counters are zero and frames
are increasing. A mid-game service start restores the earliest informative frozen prior from the
store (`prior_restore` event) or uses an explicit wide `MIDGAME_START_NO_PRIOR`; it never builds a
prior from in-game ladders.

## Known weaknesses (honest list)

* **BetOnline latency / coverage**: pregame only through this scraper; no preseason board; no
  in-play lines → in-game location comes from Kalshi non-target ladders + state; the cross-venue
  diagnostic is pregame only until a live source exists.
* **Model under-identification**: one central line does not identify the shape; V2 sigmas are
  calibrated but the total lacks a historical line (`TOTAL_SIGMA_NO_HISTORICAL_LINE`); ρ(M, T) = 0
  although a leader-conditional dependence exists late; overtime handled crudely.
* **Calibration sample**: historical 2024-25/2025-26 for sigma only; everything else prospective; thresholds are conservative defaults,
  not optimized, and must not be tuned on the prospective outcomes and then reported as OOS.
* **Kalshi liquidity**: ladders are thin pregame (many one-sided quotes); `QUOTE_TOO_WIDE`/`NO_DEPTH`
  will dominate early rejects; preseason volumes are not regular-season volumes.
* **Fill uncertainty**: taker fills assume the recorded book is executable at arrival and ignore
  hidden/iceberg behaviour and self-impact; maker credit is deliberately pessimistic;
  spread/total fee parameters unverified against real fills.
* **Store growth**: ≈ 1 GB/day uncompressed when 250 markets are live (30 GB volume; compress or
  archive days to S3 — follow-up).
