# DIVERGENCE terminal

Pinnacle (pinnodds) vs FanDuel vs Kalshi, de-vigged fair values. Read-only: odds + public Kalshi data, submits nothing.
Terminal `http://127.0.0.1:3901` (FastAPI serving one static page). Launcher: `bin/divergence start|stop|status|ingest|test`.

| Tab | Shows |
|---|---|
| LIVE | Pinnacle fair (ML, main spread/total) next to the Kalshi winner-market bid/ask/last (public REST, 5 s cache), gap in pp, live score; Pinnacle SSE drops feed |
| FANDUEL | recorded FanDuel fair vs Pinnacle fair per game: ML chart, click-to-set time, spread/total ladders and gaps (FD content time = fetch ts - CDN age) |
| KALSHI TAPE | same chart with the Kalshi trades of that game from the cloud archive (`s3://.../kalshi-archive/2026-27/normalized/trades`, cached under `~/MomentoArchive/divergence/cache`) + trade table |

## Ingestion (24/7)
`backend/divergence/ingest.py` (stdlib): REST board `/kit/v1/markets?sport_id=3` live every 1 s, prematch every 30 s (~1.1 req/s of the 10 req/s
Pro limit), SSE `/odds-drop` + `/odds-drop-prematch`, NBA + NCAA only. Writes hourly gzip JSONL in the devGroup recording format to
`~/MomentoArchive/divergence/data/{pinnacle_basketball,pinnodds_drops}/` plus `run/board.json` + `run/ingest_status.json` for the terminal.
**Runs on momento-hz-1** since 2026-11-11 (`momento-divergence-ingest.service`, code `/opt/momento/divergence`, data `/var/lib/momento/divergence`, key `/etc/momento/pinnodds.env` root:momento 0640). The Mac launchd ingestor is uninstalled; the Mac mirrors hz-1 into `~/MomentoArchive/divergence/hz` (launchd `com.momento.divergence.sync`, `deploy/launchd/sync.sh`) and the terminal reads that. Key: `~/.momento/pinnodds.env` (0600), never in the repo.
**One ingestor per key**: a second SSE client evicts the first.

## Data and limits
- Recordings: `~/MomentoArchive/divergence/recordings/odds_20261111` (copy of the 2026-11-11 devGroup export; Pinnacle stops 2026-11-10 22:39Z, FanDuel recorder is not ours). FanDuel is recorded-only: there is no live FanDuel feed here.
- FanDuel values are de-vigged fair probabilities, not offered prices; Pinnacle de-vig = power method. Gaps are fair-vs-fair.
- Kalshi comparison is NBA winner markets only (NCAAB has no Kalshi column). S3 tape trails live by ~15 min + hourly parts.

## NHL (since 2026-11-11) - all local, NBA ingest is OFF
Owner 2026-11-11: the pinnodds key records **NHL** (Pinnacle `sport_id=4`, league `NHL`, folder `pinnacle_hockey`) **on the Mac** (launchd `com.momento.divergence.nhl.ingest`,
data `~/MomentoArchive/divergence/nhl/ingest`). The hz-1 units `momento-divergence-ingest` (NBA) and `momento-divergence-ingest-nhl` (NHL, ran ~2 h on 2026-11-11) are both
stopped + disabled (one SSE client per key: never run two). The NBA terminal/website goes stale until NBA ingest is re-enabled. `ingest.py` picks the sport from env
(`DIVERGENCE_SPORT_ID`, `DIVERGENCE_LEAGUES`, `DIVERGENCE_FOLDER`); `DIVERGENCE_NO_SSE=1` = REST only (local tests must use it).
Install / remove the local stack: `deploy/launchd/nhl.sh [uninstall]` (copies the binary + ingestor to `~/MomentoArchive/apps/divergence_nhl`).
Terminal `http://127.0.0.1:3902` (`bin/divergence-nhl start|stop|status|test`): Pinnacle ML fair vs Kalshi production quotes, ESPN game state, bot status + journal.

**FASTPUCK Goal Shock V1 (latest): see `research/fastpuck_goal_shock_v1/README.md` (modules fees/policy/rules, shadow default, demo orders opt-in, stage machine, A/B/C quote policies, passive exit policies, ledger, terminal timeline/replay). The paragraph below is the first version of the same engine.**
**Bot `nhl-h2/`** (Rust, own Cargo workspace + lockfile, never part of the root workspace; launchd `com.momento.divergence.nhl.bot`; Kalshi DEMO host only, key
`~/.kalshi/demo-nhl.pem` + `demo-nhl.id`, 600). **Goal Shock V1** (protocol: `research/nhl_goal_shock_v1/hypothesis_and_protocol.md`; rules + 12 tests in `nhl-h2/src/rules.rs`):
Pinnacle (fast) leads, ESPN (slow) confirms. When Pinnacle's live de-vigged fair for the pregame-closing-line UNDERDOG jumps >= 6pp inside 20 s while the last ESPN score
(<= 15 s old) shows the underdog up exactly one goal (period 2, minute 30-40), and Kalshi's NO mid on the OPPONENT is >= 2pp below Pinnacle fair (fresh production book),
the bot rests a post-only BUY NO on the opponent at `min(floor(fair) - 2c, NO ask - 1c)`, $10, one per game (persisted first). Cancels on unexpected score, no ESPN
confirmation in 90 s, stale Pinnacle, divergence < 0.5pp, 5 min TTL, end of regulation/final. After a fill it rests a passive reduce-only exit toward fair (never taker, no stops).
It ALWAYS records, even with `--dry`: 1 Hz tape (`bot/tape/`), every Pinnacle shock (the control sample), every ESPN score change with its category, markouts at
1/5/10/30/60/180 s, simulated fills/exits from production prints. Analysis: `research/nhl_goal_shock_v1/analyze.py`. The ingestor writes `board.json` right after each poll (live
every 0.5 s via `DIVERGENCE_LIVE_EVERY`). Controls: `--dry`, file `~/MomentoArchive/divergence/nhl/DISARM`, `NHL_BOT_USD`.
Limits: Kalshi book is public REST at 1 s (no WebSocket), so sub-second reaction and queue position are unobservable; the exit order's reduce-only acceptance on demo is untested.
The earlier underdog-up-2 ladder rule and the Python bot are superseded (the Python files are retired stubs, safe to delete).
