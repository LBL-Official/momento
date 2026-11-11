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

**Bot `nhl-h2/`** (Rust, own Cargo workspace + lockfile, never part of the root workspace; launchd `com.momento.divergence.nhl.bot`; Kalshi DEMO host only, key
`~/.kalshi/demo-nhl.pem` + `demo-nhl.id`, 600). Rules in `nhl-h2/src/rules.rs` (13 tests): the pregame-closing-line (last prematch Pinnacle fair) UNDERDOG leads by exactly
2 goals in game minute 30-40 (period 2, 0 < clock <= 10:00 + 5 s) per the ESPN scoreboard, leader best ask in [81c, 90c) (ask < 81 or >= 90 = no entry), spread <= 4c,
Pinnacle live de-vigged fair >= Kalshi mid + 0.5pp (age <= 20 s) -> post-only GTC bid ladder at 80/81/82/83/84c, only rungs strictly below the ask, $10 per game
(uniform count then +1 from the top rung), one entry per game (persisted before sending), hard cap 25 contracts. Cancels at best ask >= 90c, 15 min, next goal + 5 s, end of
regulation or final. No exits: filled positions are held to settlement. Decisions use PRODUCTION public quotes; demo fills are API mechanics only. Controls: `--dry`, file
`~/MomentoArchive/divergence/nhl/DISARM`, `NHL_BOT_USD`. Files: `bot/state.json`, `bot/live.json` (per-game rule status), `bot/decisions.jsonl` (journal incl. 120 s quote history).
Gaps vs the h2_rules_v1 brief: the 1->2 trigger / jump gate / taker and maker variants are NOT used (owner's rule is a 2-goal state + 0.5pp divergence); the production trade-print
fetch for offline re-simulation is not implemented yet. Pregame line is lost if the bot is not running before the game (reason NO_PRE_LINE).
Older Python bot (`nhl/bot.py`, `nhl/kalshi_demo.py`) is retired (stubs; safe to delete).
