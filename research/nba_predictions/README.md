# NBA site / author predictions

Daily scrape of every public NBA prediction source: experts, site models, public betting splits and exchange
prices. Each author's pick is graded against the final, and each author keeps a running record with a 95%
interval. The output feeds the Momento Desk **Predictions** page (`deploy/web/predictions.js`, after
Portfolio), which you use as a consensus and context variable for manual trading.

This is research context. It submits nothing, places nothing and links no order code. It does not touch
`momento-nba-001`, `momento-live` or the bots.

## Run

```bash
cd research/nba_predictions
python3 -m nba_predictions.run                    # today + tomorrow (ET), refresh and grade the last 7 days
python3 -m nba_predictions.run --date 2026-10-12  # one slate; a past date is a retroactive (post-tip) capture
python3 -m nba_predictions.run --only kalshi,covers
python3 -m nba_predictions.run --rebuild          # regrade and rewrite latest.json without scraping
python3 -m nba_predictions.lines                  # one line poll (what the lines agent runs every 30 s)
python3 -m nba_predictions.lines --summarise      # rebuild the line summaries from stored polls, no fetching
NBA_ARTICLE_SITES=covers,si python3 -m nba_predictions.run --only articles   # articles from some sites only
tools/install_launchd.sh                          # install / update both agents (copies code out of ~/Desktop)
```

Two launchd agents, both running from `~/MomentoArchive/predictions/runtime` (logs in `../logs/`):

| Label | When | What |
|---|---|---|
| `com.momento.predictions.daily` | 07:00 11:00 14:30 15:45 18:00 23:55 PT | every pick source + the articles, grade, rebuild `latest.json` (`run.log`) |
| `com.momento.predictions.articles` | every 30 min | `run --only articles`: new prediction articles, picks parsed, graded, `latest.json` rebuilt (`articles.log`); offline -> exits quietly |
| `com.momento.predictions.lines` | every 30 s | line / volume poll, merges `lines` into `latest.json` when anything moved (`lines.log`: one line per 5 min + failures) |

Data lives in `$NBA_PREDICTIONS_DATA`, default `~/MomentoArchive/predictions/data`. It is kept outside
`~/Desktop` because launchd cannot read the Desktop.

| File | Contents |
|---|---|
| `picks.jsonl` | Every capture, append-only. This is the history the benchmarks come from. |
| `games/<date>.json` | The ESPN slate, finals, and the DraftKings close used to grade picks that state no line. |
| `runs.jsonl` | Per-run, per-source status: ok / empty / error, counts, timings. |
| `raw/<date>/<run>/` | Every fetched page, gzipped, so a parser can be re-run offline. |
| `latest.json` | What the desk page reads. |
| `benchmarks.json` | The author table. |
| `lines/<date>.jsonl` | The line polls: a row per game whenever anything changed, plus a full heartbeat row (with the Kalshi ladders) every 5 min; append-only. |
| `lines/state.json` | Last written signature per game and the heartbeat slot. |
| `lines/polls.jsonl` | Per-poll status: per-source ok / error, requests, bytes, coverage. |
| `lines/raw/<date>/<HHMMSS>/` | Every response of the 5-minute heartbeat polls, gzipped. |
| `lines/summary/<date>.json`, `lines_latest.json` | Per-game movement summaries (also `latest.json["lines"]`). |
| `articles.jsonl` | Every captured article (metadata, excerpt, parsed picks), append-only. |
| `article_runs.jsonl` | Per-run, per-site article status. |

`latest.json` has two writers (the daily rebuild and the line poller), serialised by `flock` on
`.latest.lock` and replaced atomically; the poller only swaps the `lines` section.

## Record shape

One pick is one author's prediction on one market of one game: `source`, `author`, `kind`
(expert | model | public | market), `market` (moneyline | spread | total), `side` (home | away | over |
under). It also carries:

- `line`: from the picked side's view. -4.5 means the picked team lays 4.5.
- `prob`: only when the site states one.
- `proj_home` / `proj_away`: projected score, when given.
- `weight`: the betting share, for public splits.
- `captured_at` and `capture`: `pre_tip` or `post_tip`.

Exchange prices taken from history are stamped with the price's own time. A Kalshi or Polymarket mid at tip
is therefore a genuine pre-tip prediction even when it is fetched later.

## Grading and benchmarks

- **Graded pick:** the **latest pre-tip** capture per (game, source, author, market). An author seen only
  after tip, as in a retroactive run, is graded as *retro*. Retro picks are shown but never enter the
  record or its interval.
- **Moneyline:** graded on the winner.
- **Spread:** margin + line > 0 wins, = 0 pushes.
- **Total:** compared with the line.
- **Fallback line:** when a pick states no line, the DraftKings close from the ESPN game page is used.
- **Author record:** per (source, author, market) and per season type. Each record has:
  - W-L-P and hit rate, with a **Wilson 95% interval**.
  - The last 30 picks.
  - **Brier** and log loss, where a probability is stated.
  - A **shrunk** hit rate, `(W + 20) / (N + 40)`. That is a Beta(20, 20) prior centred on 50%, so an
    author needs roughly a season of picks to earn weight.
- **Consensus per game and market:**
  - The vote count.
  - A **record-weighted lean**: the sum of the log-odds of each author's shrunk hit rate. An author with no
    record contributes 0.
  - The mean model probability, set against the Kalshi, Polymarket and book prices.
  - Public splits.

## Sources (2026-10-12 test run)

| id | What | Preseason |
|---|---|---|
| `espn` | DraftKings line on the ESPN game page (close); ESPN BPI when published | line yes, BPI no |
| `actionnet` | Action Network public ticket % / money %, median moneyline of 6-7 books | yes |
| `actionnet.experts` | Action Network named experts' picks from the free `/nba/picks` page (its own `__NEXT_DATA__`; the api.* endpoints are robots-disallowed and not used), full-game ML / spread / total, stamped with each pick's own post time; 100+ experts in season (archived 1/19/26 page: 13 picks, 9 experts on 9 games). Also in the 30-minute job | 1 expert in preseason |
| `kalshi` | KXNBAGAME YES mid at tip (public candles), live mid before tip | yes |
| `polymarket` | Polymarket moneyline at tip (CLOB price history) | yes |
| `scoresandodds` | SAO public consensus (bets % / money %) | yes, closer to the day |
| `covers` | Covers analysts (named), Covers contest consensus | analysts yes; consensus regular season only |
| `teamrankings` | TeamRankings model: win prob, ATS and O/U picks with probability | regular season only |
| `cbs` | CBS Sports expert-picks grid (spread and O/U) | regular season only |
| `pickswise` | Pickswise writers' picks (named, stars) | from 10/20 |
| `dimers` | Dimers model win / cover / over probabilities and projected score | regular season only |
| `dratings` | DRatings model win prob and projected score (completed pages keep the pregame line) | see `runs.jsonl` |
| `oddsshark` | OddsShark computer pick (projected score vs line) | see `runs.jsonl` |
| `docsports` | Doc's Sports free handicapper picks | see `runs.jsonl` |
| `oddstrader` | OddsTrader picks | see `runs.jsonl` |

Paywalled pages (SportsLine, SAO premium) are not bypassed. A site that has nothing for a slate shows as
*empty* on the Sources tab. A site that breaks shows as *error*, and the other sources still run.

## Line polling (`lines.py`, every 30 seconds)

Today's and tomorrow's games (Pacific day), until each game is final. One request per source per poll where the
API returns the whole slate, 7-8 GETs a poll (~1 MB, ~2 s). A change reaches the desk page within ~30 s: the
poller merges into `latest.json` only when a row changed (or on the 5-minute heartbeat), and the page's stream
re-fetches when the file's stamp moves. Raw responses (~80 KB gzipped) are kept for the heartbeat polls only.

| Source | Request | Stored per game |
|---|---|---|
| ESPN scoreboard | 1 per date | DraftKings line ESPN shows: spread / total / moneyline, current and open; game status |
| Action Network scoreboard | 1 per date | every book's moneyline, spread, total with prices (DraftKings, FanDuel, BetMGM, Caesars, bet365, BetRivers, Fanatics, HardRock, theScore, Unibet, Bally, Parx, BetVictor, TonyBet as they appear), Action's consensus and **Open** line, public ticket % / money % (ML home, ATS home, over), number of bets |
| Kalshi `KXNBAGAME` / `KXNBASPREAD` / `KXNBATOTAL` | 1 per series | home YES bid / ask / mid / last, volume, open interest, 24 h volume; the spread and total ladders (each quoted rung) and the **fair line** where the two-sided ladder mids cross 50% |
| Polymarket gamma, series 10345 | 1 | moneyline best bid / ask / last for the home team (gamma's CLOB top of book), volume, liquidity; the spread and total line priced nearest 50/50 |

Summary per game (`lines_latest.json`, the page's strip):

- **Open → now**: books consensus = median of the real books (Action's consensus, Open and the exchanges excluded);
  open = Action Network's Open line, else the first poll. Exchanges: first poll → now.
- **Steam**: pre-tip only, a move of ≥ 1 pt consensus spread, ≥ 2 pt consensus total, ≥ 3¢ Kalshi or Polymarket mid,
  ≥ 1.5 / 3 pt Kalshi fair spread / total (ladders with ≥ 4 two-sided rungs), against the value in effect at any time in the previous 15 minutes (a
  value holds until the next written row). A consensus spread / total flag also needs the books themselves to
  move (at least half of the books quoted at both ends, and at least 2), so a book joining or leaving the median
  is not steam. Not repeated in the same
  direction within 15 minutes.
- **Public drift**: latest minus first poll, ticket % and money %.
- **Volume**: Kalshi volume now, +15 min, +1 h, since first poll, open interest; ladder volumes; Polymarket volume and liquidity.
- **Series** (≤ 240 points): Kalshi mid, consensus spread / total, Polymarket mid, Kalshi volume, Kalshi fair lines.

### Sleep, power-off, Wi-Fi drops

- **Offline**: each run first checks it can reach Kalshi / ESPN (DNS + TCP, 3 s). If not, it logs one
  `offline` line (state `_offline_since`), exits 0, and logs `back online after N min` when the network returns.
  Requests time out after 10 s; failing sources are logged when the set of failures changes, not every poll.
- **Gap**: `lines/state.json["_last_ok"]` is the last poll that reached ESPN. If the next poll comes more than 75 s
  later (> 2 intervals; launchd starts runs ~32 s apart), it backfills `[last_ok, now]` (at most 36 h) before
  writing its own rows:
  - Kalshi: 1-minute candlesticks of every game's home YES market in **one** batch request
    (`/markets/candlesticks?market_tickers=...`): yes bid / ask close, trade price, volume (added up from the last
    real row before the gap), open interest.
  - Polymarket: CLOB `prices-history` of the home token, fidelity 1 minute, one request per game.
  - These rows carry `"backfilled": true`.
  - Every game seen before the gap gets a **gap row** `{"gap": {"from", "to", "minutes", "backfilled": [...],
    "missing": ["actionnet", "espn", "kalshi_ladders", ...]}}`: books, public splits, the ESPN line and the Kalshi
    spread / total ladders have no history, so nothing is invented for them.
- Steam is never measured across a gap for a source without history. The page shades each gap on the sparklines,
  breaks the lines that have no history there, and shows a gap note on the card.

## Articles (`articles/`, in the daily run)

The `articles` source runs in the daily run and, on its own, every 30 minutes (`com.momento.predictions.articles`;
listings are fetched fresh, article pages are cached for 2 h in `article_cache/`, so a run costs about one request per
site plus the new articles). It runs every site module in `nba_predictions/articles/` (one per site, `find(f, date, games)`).
Each site lists its NBA preview / prediction articles (sitemap, RSS, listing page or the JSON its pages use),
keeps those about a game on the slate date (both teams named in the slug / title), and fetches each article once.
Per article it stores title, byline, URL, published / modified time, the game, the page's **own meta description**
cut to 280 characters (never the body), the sentences the picks were read from, and the picks.

Picks are parsed from the article's stated pick (`Pick:`, `Best bet:`, `Prediction:`, `Our pick:` ...; a structured
pick box where the site has one) into the normal pick record: `source = "<site>.art"`, `kind = expert`,
`author` = the byline, one pick per market. A final-score prediction ("Prediction: Knicks 112, Raptors 105",
"Projected score: Knicks 118-109") is a moneyline pick on the projected winner carrying `proj_home` / `proj_away`. Props, halves / quarters, parlays and projected scores are not picks.
An article without a byline is shown but its picks keep no record. Paywalled, login or bot-walled pages
(401 / 403 / 429 or a challenge page) are skipped, never bypassed. Doc's Sports article picks are already captured
by the `docsports` source, so its article records carry metadata only.

| Site | Listing (1 request) | Yield (2026-10-12/13 test runs) |
|---|---|---|
| `covers` | editorial sitemap (~7 days) | single-game previews ("best bet:") + daily roundups split per game; 10/11 preseason roundup: 4 articles, 4 ML picks; nothing yet for 10/12-13 |
| `actionnet` | monthly post sitemap | per-game previews, daily roundups split per game; 10/12: 2 articles, 2 picks; PRO content never fetched |
| `bettingpros` | articles sitemap (latest 100, so retro > ~3 days finds nothing) | daily roundups + single-game pages; 10/11: 3 games / 5 picks, 10/12: 3 games / 4 picks |
| `si` | news sitemap | 10/12: 4 previews; betting articles declare themselves subscriber content, so metadata only, no picks |
| `yahoo` | NBA RSS feed (~18 h) | 10/12: 1 preview; copies syndicated from sites with their own module are skipped |
| `cbs` | news + betting news sitemaps (~48 h) | no preseason articles; "Pick:" lines (expert) and SportsLine model's free total lean / best-bets headings (kind=model); SportsLine-gated picks not fetched |
| `fanduel` | monthly article sitemap | no NBA preseason articles; built on 2025-26 formats (Data Skrive previews with numberFire win %, expert roundups) |
| `dimers` | news sitemap (~2 days) | no preseason articles; built on 2025-26 per-game pick box (spread / ML / total with probabilities) and daily best bets |
| `pickswise` | NBA news sitemap | newest NBA article is from June; last season's per-game articles were SGP / props (stored, no picks) |
| `docsports` | free-picks listing | no preseason articles; metadata only (picks come from the `docsports` source) |
| `oddsshark` | sitemap (410 Gone) | folded into Covers; returns nothing |
| `sportingnews` | news sitemap (~48 h) | "Pick:" / "Best Bet:" lines; writer Alex Payton; proven on 1/29 and 3/9/26 pages |
| `picksandparlays` | news sitemap | labelled and prose picks, final-score predictions; Eddie Kline, Kim Smith, Jeremy O'Quinn, Ricky Mackenzie, Kyle Kargel; 4/3/26: 4 picks |
| `pickdawgz` | news sitemap | city-only picks ("Dallas +8.5") expanded; Randy Chambers, Peter Tran; 3/4/26: 3 picks |
| `thelines` | news sitemap | "Our Prediction:", "the best bet ... is", projected scores; Chris Kubala, John Carlo Villaruel |
| `nbcsports` | news-articles sitemap | game previews whose full-game picks are the Rotoworld Bet **model** (kind=model); a writer's own full-game bet is kind=expert |
| `wagertalk` | free-picks page (1 request holds every free pick) | named handicappers (Jimmy Adams ...); live 10/21: 1 pick |
| `sportschatplace` | news sitemap | Randy Chambers, Peter Tran; 4/5-4/6/26: 1 pick each |
| `winnerswhiners` | free-picks listing (newest 15) | 10 writers (Kyle Kargel, Cameron Ross, Eddie Kline ...); 2-3 picks per article |
| `vsin` | news sitemap | Zachary Cohen's daily best bets; trend/system plays skipped |
| `sbr` | NBA picks hub (~570 KB; its sitemaps stopped in Aug 2026) | Corey Scott, LJ Blut; live 10/20: 3 picks |
| `sportsbookwire` | *not registered* | module exists, but the site answers automated clients with 402 "Access Restricted" (works only with a browser UA) |

Not added: Forbes (403 captcha), ESPN (AWS bot challenge), Bleacher Report (no per-game NBA picks), Oddstrader writers
(a handful of playoff pieces; its model is the `oddstrader` source).

## Desk page

`deploy/web/predictions.js` + `predictions.css`, served from `/api/predictions` (no new desk endpoints, no desk
restart needed: the line poller merges into `latest.json`, whose stamp drives the page refresh):

- **date bar** (slate and articles): ‹ / › (or the ← → keys) and a date picker over the last 14 days and tomorrow.
  It follows the *live slate*: the Pacific day until all its games are final, then the next day with games. The
  30-second poller keeps `games/<date>.json` current from the ESPN scoreboard and rebuilds `latest.json` when a game
  ends or a new slate appears, so finals are graded and the page moves on within ~30 s.
- **slate**: each game card has a line strip (Kalshi mid, consensus spread and total sparklines with the tip marked,
  open → now, Kalshi fair and Polymarket lines, volume, public % with drift) and STEAM badges; expanding a card
  shows every book's line, the steam list and the game's articles.
- **articles**: articles per game (upcoming or past, filter by site) with their parsed picks, each pick's result
  and the author's record, plus the per-site status table.
- **sources**: also the last line poll's per-source status and coverage.

Tests: `python -m pytest research/nba_predictions/tests`.
