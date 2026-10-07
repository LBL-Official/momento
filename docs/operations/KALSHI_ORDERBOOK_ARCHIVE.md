# Kalshi order-book archive (2026-27)

Research and data retention only. Submits nothing. Does not touch `momento-nba-001` or
`momento-live`. Spec of record: `research/kalshi_archive/schemas/`. Agent rule:
`.cursor/rules/25-kalshi-archive.mdc`.

## Why this exists

Kalshi exposes historical markets, candles and trades, but **no historical order book**
(`/historical/*` has no depth endpoint). Book depth for a game exists only if it is recorded
while the game is live. This archive records raw WebSocket frames, REST responses and ESPN
responses as immutable tapes, so a new execution model can be replayed against the 2026-27
season later without asking Kalshi for old depth.

Games that finished before capture started can only ever be `CANDLES_AND_TRADES_ONLY`.

## Layout

| What | Where |
|---|---|
| Code | `research/kalshi_archive/` (`collector/` Rust, `python/momento_archive/` Python) |
| CLI | `bin/momento-data` |
| Archive root | `~/MomentoArchive/2026-27/` (`MOMENTO_ARCHIVE_ROOT` overrides) |
| Installed runtime | `~/MomentoArchive/runtime/{bin,venv,config,schemas}` |
| Logs | `~/MomentoArchive/logs/` |
| Specs | `research/kalshi_archive/schemas/` (tape, replay, registry, tables, manifest, validation) |

The data root and runtime are deliberately **outside `~/Desktop`**. macOS privacy blocks any
process started by launchd from reading files under `~/Desktop` (that is why the
`com.momento.auto-roller.*` agents have exited 126 every night since Sep 12). Nothing the
archive services exec or read lives in the repo checkout.

Archive root contents:

```
tape/{kalshi,espn,rest}/YYYY-MM-DD/seg_NNNNNNNN.mkt   immutable raw tapes (Tier 0 / Tier 1)
registry/games/YYYY-MM-DD.json                         discovered games (agent writes, collector reads)
registry/mappings.jsonl                                mapping history
health/{collector,agent,jobs}.json                     heartbeats
alerts/{alerts.jsonl,active.json}                      durable alerts
games/{NBA,NCAAB}/YYYY-MM-DD/<event>/                  compacted per-game archive
index/season_index.{parquet,csv}                       one row per game
```

## Components (two launchd agents)

| Label | Program | Runs |
|---|---|---|
| `com.momento.archive.collector` | `runtime/bin/momento-tape run` (Rust) | only while `~/.kalshi/archiver.json` exists (launchd `KeepAlive/PathState`), restarted if it dies |
| `com.momento.archive.agent` | `runtime/venv/bin/python -m momento_archive.agent` | always: discovery, ESPN capture, heartbeat, periodic jobs |

The collector records Kalshi WebSocket frames (`orderbook_delta`, `trade`, `ticker`,
`market_lifecycle_v2`) verbatim into the `kalshi` tape. It contains no order code: its wire
commands are limited to `subscribe`, `unsubscribe` and `update_subscription`
(`add_markets`/`delete_markets`/`get_snapshot`), enforced by an allowlist and by tests.

## One-time setup: the dedicated Kalshi key

Live order-book capture needs a signed WebSocket handshake. Use a **dedicated** key, not the
production key, so connection and rate limits are not shared with the production bot.

1. Create an API key for the archiver in the Kalshi account settings.
2. Write `~/.kalshi/archiver.json` with exactly this shape (values are yours; never commit it):

   ```json
   {"environment": "production", "api_key_id": "<key id>", "private_key_pem": "<PEM, newlines as \n>"}
   ```

3. `chmod 600 ~/.kalshi/archiver.json`

launchd starts the collector within seconds of the file appearing. Confirm:

```bash
bin/momento-data archive status
tail -f ~/MomentoArchive/logs/collector.log
```

## Install and operate

```bash
# build the collector, create the runtime venv, copy package/config/schemas (offline)
bin/momento-data archive install-runtime
# write both launchd plists and load them (omit --apply for a dry run)
bin/momento-data archive install-launchd --apply
bin/momento-data archive launchd-status
bin/momento-data archive status            # the health answer: running, games, markets, disk, gaps
bin/momento-data archive discover-once     # dry-run discovery against the public endpoints
bin/momento-data archive uninstall-launchd --apply
```

After changing code, re-run `install-runtime` then `install-launchd --apply` (the installer
replaces binaries by copy-then-rename).

## Tape and recovery (summary)

* Format `MKTAPE01` (`schemas/tape_v1.md`, frozen): zstd blocks, per-record CRC32, SHA-256 hash
  chain across segments, a SEAL record with a per-market index. Nothing is ever deleted or
  rewritten.
* A process crash loses at most the in-memory block (target <= 250 ms); an OS crash or power
  loss at most ~1.25 s. The next start truncates a torn tail, records `TORN_TAIL_TRUNCATED`,
  `UNSEALED_RECOVERED` and `PROCESS_RESTART`, seals the old segment and starts a new
  `conn_gen`. Replay never treats a book as continuous across that boundary.
* Sleep gaps are detected from the wall-vs-monotonic clock jump and recorded
  (`HOST_SLEEP_GAP`).

## What was verified against the real Kalshi exchange

On 2026-10-06 the collector was run against the Kalshi **demo** exchange (`momento-tape run --demo`, a demo credential; the
same API as production, no production rate limits). A real recording is kept as a golden fixture
(`research/kalshi_archive/schemas/fixtures/demo_real/`). It verified, and the code now relies on:

| Behaviour | Result |
|---|---|
| TLS + signed handshake, heartbeat (a ping about every 10 s), clean seal on SIGTERM | works |
| One subscription (sid) **per channel per connection**; a second `subscribe` returns `ok` on the existing sid | per-game subscriptions cannot exist on the real venue (the collector refuses `per_game` against a real host) |
| `ok` replies to `update_subscription` carry `sid` + `seq` and **consume a sequence number** | collector and replay both sequence them (ignoring them produced a phantom gap after every acknowledgement) |
| `add_markets` / `delete_markets` | work: an `ok`, then snapshots for added markets |
| In-place `get_snapshot` | works: answered by `orderbook_snapshot` frames carrying the command `id`, **no `ok`** (waiting for an `ok` forced a reconnect after 10 s; fixed) |

Still **unverified** against real traffic (the demo markets were static): delta frames, `trade` and `ticker` payloads,
behaviour after a long idle, the real connection and market caps. Raw frames are stored verbatim, so a surprise there
costs parsing time, not data.

## Known limitations

* **Laptop host.** The archive runs on a MacBook Air. A closed lid on battery sleeps the machine regardless of `caffeinate`,
  and user launchd agents do not start after a reboot until GUI login. Every such interval is recorded as a gap, never
  repaired. A dedicated always-on host is the real fix; the runtime is host-agnostic.
* Games whose subscribe window passed before the key existed have **no WebSocket book**. As of 2026-10-06 that is every
  game played so far (9); they are archived from candles, trades, settlement and ESPN.
* **Isolation is logical, not physical.** All markets on a connection share one sid and one sequence, so one gap puts
  every market on that connection into a new generation until each is re-snapshotted in place (usually without a
  reconnect). Physical per-game isolation would need several connections.
* The shared Kalshi account rate limit: archiver REST is unsigned, public and capped at 2 req/s.
