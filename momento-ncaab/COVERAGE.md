# NCAAB totals (KXNCAAMBTOTAL): historical coverage, audited 2026-11-26

Only our archive host (S3) holds real totals quotes, prints and depth, from about 2026-11-03 (≈937 D-I games to 11-24, more since). Nothing before November 2026 has totals quotes. Own orders, fills and measured order/cancel latency do not exist as a dataset; every fill-based study in the repo is simulated from public prints. `S3/` = `s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/`.

| Source | Score / clock / plays / settlement | Best bid-ask across strikes | Public prints | Depth / raw book | Own orders, fills, latency |
|---|---|---|---|---|---|
| **A. `S3/normalized/*`** (archive host) | `game_state` (ESPN scoreboard, `first_seen_ns`), `espn_plays`; settlement in `S3/catalog/markets/<date>.json` | `ticker_updates` (quotes, `wall_ns` receipt), L1 sizes in `raw_msg_json` | `trades` (price, size, taker side, `wall_ns`, `src_ts_ms`) | `deltas`, `book_checkpoints` (5 min full depth), `topbook`; ~12 GB/day, filter remotely | none |
| **B. `~/MomentoArchive/ncaab/h2pace/{ext,norm,panel}`** | `panel/states.parquet` (9,046 states), `games.parquet` (962 games, `pre_total`, `final_total`) | `panel/ladder*.parquet` (all strikes at each decision state, quote age, taker ask); L1 sizes dropped | `ext/trades` | none | `fills_raw_3d.json` (51 account fills 11-22..11-24) |
| **C. `~/MomentoArchive/momento-ncaab/ladder/*.jsonl`** (this dashboard) | score/clock per snapshot, no plays/settlement | REST snapshots ~2.4 s, L1 sizes | none | none | none (paper) |
| **D. `research/ncaab_h2_pace/mto`** (fill study, cancel experiment, 16:00 A1) | inherits B | inherits B | inherits B | L1 only | none; fills simulated; cancel latency assumed 1.0 s |
| **E. `Backtesting Suite/Data/NCAAB/*`, `ROLLER/data/ncaab/2025_2026`** | ESPN pbp/summary 2024-26, **P5 only** (~800 + 849 games) | **no totals** (winner pair only) | winner pair only | winner pair only | none |

Join keys: Kalshi event `KXNCAAMBTOTAL-26NOV25UVAMARQ` ↔ `KXNCAAMBGAME-…` ↔ ESPN id via `catalog/markets/<date>.json` (`espn_game_id`) or `panel/games.parquet` (`event`, `espn_id`). Strike = ticker suffix − 0.5.
Timestamps: `wall_ns` is archive-host receipt (ours); `src_ts_ms` exchange time; ESPN scoreboard receipt lags the event ≈25 s, plays ≈59 s. S3 `date=` partitions are UTC.
Verified games: `KXNCAAMBTOTAL-26NOV03ALSTTXAM-155` (panel row ↔ raw quote), `KXNCAAMBTOTAL-26NOV25UVAMARQ` (14,734 prints; quotes/deltas/checkpoints for 19Z), `KXNCAAMBTOTAL-26NOV26MDSDSU` (ladder recorder + S3 prints).

**Missing:** own fills/orders for totals (hz-1 portfolio ledger not queried), measured order/cancel latency, local depth (only L1 in extracts; rebuildable from `deltas`+`book_checkpoints`), totals quotes before 2026-11-03, recorder coverage (one day, 4 games, L1 only).
**Reproduced:** `H3_economics.csv` "all primary" taker net DEV −3.792¢ (551 games) and EVAL −4.260¢ (242 games) from `panel/ladder_scored.parquet` (row-for-row).
**Forward boundary:** EVAL 11-18..11-23 is spent by earlier studies; 11-25 onward is the frozen forward holdout. `eval_policy.py` reads only ≤ 11-23; `replay_scalp.py` reads one 11-25 hour only as the user-requested Virginia–Marquette fixture, fits nothing.
