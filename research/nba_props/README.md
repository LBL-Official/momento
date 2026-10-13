# NBA player props + DFS pick'em tracker

Every 30 seconds, poll the public NBA player-prop boards: DFS pick'em, sportsbooks and exchanges. Keep each
line's history from open to now, compare the boards with each other, and grade prop-pick authors on the box
score. The output feeds the Momento Desk **Props** page (`deploy/web/props.js`, after Predictions).

This is research context. It submits nothing, places no entries or orders and links no order code. It does not
touch `momento-nba-001`, `momento-live` or the bots. It never bypasses a login, paywall or bot wall: a site that
puts one up is listed as unavailable (below).

## Run

```bash
cd research/nba_props
python3 -m nba_props.run --loop                # the daemon launchd runs (KeepAlive): boards every 30 s
python3 -m nba_props.run                       # one pass over the due sources
python3 -m nba_props.run --force               # every source now, ignoring each source's poll gap
python3 -m nba_props.run --only prizepicks,underdog
python3 -m nba_props.run --rebuild             # no polling: regrade and rewrite the page files
tools/install_launchd.sh                       # install / update com.momento.props.poll (copies code out of ~/Desktop)
```

Cadence: every board, book and exchange polls every 30 s, in parallel, and each poll takes 0.2-6.5 s. The
Action Network expert feed polls every 5 min and the articles every 30 min. The page files are rebuilt within
3 s of any change, and the desk page reloads within a second of a rebuild. A board's move therefore shows on
the desk within about 30 s. While the daemon runs it holds the data lock, so the one-off commands above skip.

## Sleep, power-off and network drops

- **Offline:** when a poll fails with a network error (DNS, no route, timeout or reset) and a direct connection
  test to two hosts also fails, polling pauses. The network is re-checked every 15 s, and every source is due
  the moment it is back. Startup without a network also waits instead of crash-looping.
- **Sleep or stop:** a loop pause over 60 s (the Mac slept, or the process was suspended) makes every source due
  at once. The last good poll per source is kept in `state/last_ok.json`, so this also covers a power-off and
  restart.
- **Gap markers:** a source unpolled for 4 polls (at least 2 min) gets a gap marker at its next good poll.
  Every line that source had live gets a `gap` row (t = last good poll, `until` = now), and an unchanged line
  gets a `resume` row. Boards and books keep no line history, so the hole is recorded and the page's movement
  chart breaks there (dashed yellow) instead of drawing through.
- **Backfill:** Kalshi keeps 1-minute candles, so its gaps are backfilled (`backfill` rows). Recent gaps are
  listed on the Sources tab.
- **Rate limits:** an HTTP 429 or 503 backs off that source only, doubling up to 15 min and honouring
  Retry-After.
- **Freshness:** `heartbeat.json` is written every 5 s, and `latest.json` is rebuilt at least every 60 s even
  when offline (it then carries `net.online = false`, and the page shows an OFFLINE banner).
  `~/MomentoArchive/ops/momento_job.py status` checks its age.
- **Open files:** the daemon asks for 4096 open files (the plist sets soft 4096 / hard 8192; launchd's default
  is 256).

Data lives in `$NBA_PROPS_DATA`, default `~/MomentoArchive/props/data`. It is kept outside `~/Desktop`
because launchd cannot read the Desktop. The installer copies this package, plus `research/nba_predictions`
(reused for team aliases and grading), to `~/MomentoArchive/props/runtime`.

| File | Contents |
|---|---|
| `series/<gameId>.jsonl` | Append-only line history: one row per change of a (player, stat, site, variant) line. `ev` is `open`, `move` (line), `price`, `pulled` or `back`. An unchanged poll writes nothing. |
| `state/current.json` | The current board: each line with its open value, first seen, last seen and number of moves. |
| `picks.jsonl` | Prop predictions (articles, expert feeds, crowd sides), appended when they change. |
| `box/<gameId>.json` | Final box scores (cdn.nba.com, keyed by personId), the grading truth. |
| `players.json` | Canonical players: NBA personId, plus every site's id or name mapped to it. Unmatched names are kept and shown. |
| `runs.jsonl` | Per-run, per-source status: lines, picks, players, unmatched, requests, ms, errors. |
| `raw/<ET date>/<source>/` | Fetched bodies, gzipped. A body is stored only when it changed; kept 21 days. Underdog's 17 MB all-sport feed is stored filtered to NBA. |
| `latest.json` | The page summary: games, off-market lines, author records, board accuracy, sources. |
| `view/<gameId>.json` | One game: players × stats × boards, movement, alternates, picks and actuals. |

## Identity

- **Game:** the NBA `gameId` from the cdn.nba.com schedule.
- **Team:** the NBA tricode. Site spellings resolve through `nba_predictions/teams.py`.
- **Player:** `nba:<personId>`. The player index is cdn.nba.com `playerIndex.json`, refreshed every 12 h; box
  scores add anyone missing from it. Each site's player id is matched once and remembered: exact name first
  (team breaks ties), then a nickname table, then last name with team and first initial. A name that cannot be
  matched is tracked as `name:<normalized>` and listed on the Sources tab. Abbreviated names in feeds and
  articles ("T.Maxey", "Mitchell") resolve against the two rosters of that game only.
- **cdn.nba.com:** it 403s a bare client. It is sent the ordinary browser fetch headers nba.com itself sends
  (the same headers as `apps/nba-data`); no challenge is solved.

## Lines, consensus, discrepancies

- **Variants:** each site's standard line is `main`. Alternates are kept but never enter the consensus:
  PrizePicks goblin and demon lines, other Underdog line types, and Kalshi rungs. For Kalshi, the rung whose
  YES mid is nearest 50% is treated as `main`.
- **Consensus:** the median of every site's main line. Each book, DFS board and exchange counts once.
- **Book median:** the median of the book lines, plus `book_p_over`, the books' mean de-vigged over
  probability at that line.
- **Off-market flag:** shown on the Edges tab.
  - A board or exchange is flagged when it sits at least 1 point off the book median (0.5 on stats under 10).
    With no books on the stat, it is compared with the median of the other boards instead (needs two).
  - A book is compared with the other books (needs two).
  - `soft_side` names the side the off line favours. A gap is not an edge after the payout structure.

## Grading

- **Box score:** cdn.nba.com `boxscore_<gameId>.json`. It is fetched 2.5 h after tip until it reads final,
  then kept.
- **Picks:** graded with research/nba_predictions/grade.py's functions (`benchmarks`, `wilson`). Only the
  latest pre-tip pick per (game, source, author, player, stat) counts.
  - Over wins when actual > line; equal is a push.
  - A player who did not play voids the pick (V), as the books do.
  - A pick first seen after tip is graded as retro and kept out of the record.
- **Records:** per author and stat, plus an "all" row. Each has W-L-P, a Wilson 95% interval, Brier where a
  probability is stated, and the Beta(20, 20) shrunk hit rate.
- **Board accuracy:** each site's last pre-tip main line on every player stat against the actual. It reports
  the over-hit rate with its Wilson interval, the bias (mean of actual minus line) and the MAE.
- **Crowd sides as authors:** Sleeper users' majority side (`sleeper-users`) and Action Network's prop ticket
  majority (`actionnet-public`) are graded too.

## Sources (2026-10-12 probe, NBA preseason)

| id | What | Preseason now |
|---|---|---|
| `prizepicks` | PrizePicks board, public partner API (`partner-api.prizepicks.com`); standard / goblin / demon | opening-night (10/20–21) lines only |
| `underdog` | Underdog pick'em (`api.underdogfantasy.com/v1/over_under_lines`), each side priced | opening-night lines only |
| `sleeper` | Sleeper Picks lines (payout multipliers); players and schedule from Sleeper's public API; user pick counts become `sleeper-users` | opening-night lines only |
| `dabble` | Dabble pick'em (`api.dabble.com` competitions → fixtures → DFS props) | **preseason lines yes** |
| `fanduel` | FanDuel Sportsbook (public sbapi, the site's own `_ak` app key), player tabs, events within 36 h | none for preseason |
| `pinnacle` | Pinnacle guest API, player props with prices (sharp reference) | opening-night props |
| `actionnet` | Action Network multi-book props: DraftKings, BetMGM, Caesars, bet365, BetRivers; prop ticket % | empty until close to games |
| `kalshi` | Kalshi KXNBAPTS / REB / AST / 3PT / PRA / ... ladders, YES mid | open on game day only |
| `polymarket` | Polymarket player props (`sportsMarketType` points / rebounds / assists) | none on preseason events |
| `an_picks` | Action Network expert picks feed (free picks, expert name, line, odds) | no prop picks yet |
| `articles` | Covers (news sitemap; "computer picks" graded as the model `covers-computer`), Sportsbook Review, Pickswise, FanDuel Research | none yet; parsers tested on last season's articles |

**Unavailable (not bypassed):**

- **Bot walls:** PrizePicks' main API (DataDome), ParlayPlay, Thrive and HotStreak (Cloudflare), and
  DraftKings, BetMGM, Caesars and BetOnline direct. DraftKings, BetMGM and Caesars come through Action Network
  instead.
- **Login or app only:** Betr Picks (GraphQL needs a login), Boom (JWT), Chalkboard, OwnersBox, Fliff and
  Vivid Picks.
- **Paywalled or keyed:**
  - BettingPros' prop model and projections. The site has a public key, but the projections are premium
    content, so they are not used.
  - Dimers prop articles (marked `paid_article`).
  - Rotowire and RotoGrinders projections, SportsLine, and Lineups.com (Cloudflare).
- **Not polled:** ESPN propBets (a DraftKings line without prices; 404 for NBA in preseason) and Bovada (no
  NBA player props posted yet).

Tests: `ROLLER/.venv/bin/python -m pytest research/nba_props/tests`.
