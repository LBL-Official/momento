# SwissTony forensic study (Polymarket)

Empirical reconstruction of the Polymarket wallet `swisstony`
(`0x204f72f35326db932158cba6adff0b9a1da95e14`): every fill, merge and
redemption, with deep analysis of the 2026 World Cup, NFL and NBA markets.

**Research only.** Nothing here places orders, holds keys, or touches any
Momento bot. It studies public market activity, not the wallet operator's
identity.

Start with [`reports/executive_summary.md`](reports/executive_summary.md), then
[`reports/final_strategy_reconstruction.md`](reports/final_strategy_reconstruction.md),
which answers the 15 mandatory questions and lists every detailed report.

## What was downloaded (all public, no keys)

| Source | What | Rows |
|---|---|---|
| Data API v2 `/v2/trades?user=&taker_only=false` | every wallet fill (maker + taker), day partitions | 6,060,177 |
| Data API v2 `/v2/trades?user=&taker_only=true` | taker-side subset (gives each fill's role) | 3,482,046 |
| Data API v2 `/v2/activity` | MERGE, REDEEM, rebates, rewards, deposits, withdrawals | 208,315 |
| Data API v2 `/v2/positions` | Polymarket's own per-token ledger (reconciliation target) | 340,891 |
| Data API v2 `/v2/user-pnl`, `/user-stats`, `/user-volume`, `/leaderboard` | wallet aggregates, daily fees | — |
| Gamma `/events`, `/markets` | market metadata, resolutions, fee schedules (target leagues + all 203k traded markets) | 69,462 + 203,295 |
| Data API v2 `/v2/trades?condition=` | full public taker tape of every target-league market he traded | see data_completeness |
| ESPN site API | World Cup keyEvents and NFL plays with wall clock | 3,921 + 51,519 |
| NBA liveData play-by-play (local archive, read-only) | 2025-26 actions with `timeActual` | 780,137 |

Raw responses are stored verbatim (gzipped JSONL, one file per partition) in
`data/raw/` and never edited; every table in `data/normalized/` is rebuilt
from them. Data directories are gitignored (several GB, fully reproducible).

## Rebuild

```bash
cd research/swisstony_forensics
python3 src/wallet_discovery.py
python3 src/fill_downloader.py --mode all
python3 src/fill_downloader.py --mode taker
python3 src/activity_downloader.py
uv run --python 3.12 --with-requirements requirements.txt python src/market_discovery.py positions
uv run --python 3.12 --with-requirements requirements.txt python src/normalize.py fills
uv run --python 3.12 --with-requirements requirements.txt python src/market_discovery.py events
uv run --python 3.12 --with-requirements requirements.txt python src/market_discovery.py all-markets
python3 src/volume_validation.py wallet-fetch
python3 src/game_state.py espn-wc && python3 src/game_state.py espn-nfl
python3 src/market_tape_downloader.py --conditions data/markets/scope_conditions.txt --mode taker
python3 src/market_tape_downloader.py --conditions data/markets/identity_sample.txt --mode all
uv run --python 3.12 --with-requirements requirements.txt python src/run_pipeline.py
uv run --python 3.12 --with-requirements requirements.txt python -m pytest tests -q
```

Downloads are resumable: a partition is written to `.part` and renamed only
when its cursor walk completes. The Data API v2 cursor carries only the
`(block_timestamp, sequence_id)` anchor; every filter must be restated on each
page (a cursor sent with `user` alone silently drops the time window).

## Trade explorer

```bash
python3 -m http.server 5199 --bind 127.0.0.1 --directory dashboards
```

Open http://127.0.0.1:5199. You can pick a league and a game, then:

- see each market's YES/NO inventory, pair cost, resolution and net P&L
- plot the trade-implied mid against every fill (taker vs maker), with score events
- view the outcome-0 inventory path
- page through every fill with its inferred explanation

The configuration is also in `.claude/launch.json` as `swisstony-explorer`.
`src/dashboard_export.py` writes the data.

## Layout

```
src/        downloaders, normalizer, accounting engine, analyses (one module per question),
            strategy_replicas.py (Phase X), run_pipeline.py (rebuild everything)
tests/      accounting invariants (synthetic + checks on the real ledger)
notebooks/  empty: every analysis is a script; query data/normalized/*.parquet with DuckDB
data/raw/   immutable API responses        data/normalized/  parquet tables + result JSON
data/games/ game_summary.parquet           dashboards/       trade explorer
reports/    findings (markdown) + game_by_game.csv
```

## Ground rules this study follows

- A fill time is the block timestamp (1 s, ~2 s blocks), not order placement.
  Cancels, quotes and latency are not observable.
- No historical order book exists publicly. Every "bid/ask/mid" here is
  trade-implied and labelled as such; book microprice is not testable.
- Hindsight quantities (later prices, resolution) are used only to measure
  information, never as a tradable rule.
- WiseQuant / Algovibes figures are treated as claims to verify. The lab
  (`lab.wisequant.app` -> a paid Skool community) publishes no code or data,
  and none was accessed.
