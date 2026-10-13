# NBA news / injury / lineup feed (`research/nba_news`)

A continuously polling, stdlib-only news daemon for the manual NBA desk. It collects injury-status changes,
starting-lineup changes, rest and minutes-limit notes, transactions and general news from free public sources,
resolves players and teams, dedupes the same story across sources, scores urgency, and writes one JSON file that
the Momento Desk **NEWS** page (`deploy/web/news.js`, `/api/news`) reads.

This is research context only. It submits nothing and never logs in. It respects robots.txt and per-host spacing.
It keeps only a headline, an excerpt of up to 300 characters and a link, never a full article.

## Sources (`sources.json`, editable)

| id | what | cadence | notes |
|---|---|---|---|
| `nba_injury_report` | League injury report PDFs `ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MM{AM,PM}.pdf` (ET slot, every 15 min on game days) | 15 s | stdlib PDF reader (`pdf.py`). Rows are diffed against the previous report. The first report a game appears in only yields OUT/DOUBTFUL/QUESTIONABLE rows for rotation players. Preseason: no reports (403). |
| `nba_lineups` | NBA.com daily lineups JSON `stats.nba.com/js/data/leaders/00_daily_lineups_YYYYMMDD.json` | 15 s | Expected → Confirmed starters, with NBA personIds (they fill the player index's NBA ids) |
| `espn_injuries` | ESPN injury table (site API) | 15 s | Diff by athlete: new entry, status change, removal. "Day-To-Day" is refined from the comment (e.g. "won't play" → OUT). The comment often names the reporter ("per X", "X of Y reports"). |
| `espn_news` | ESPN NBA news API | 15 s | Video items skipped. ESPN athlete/team tags resolve the item directly. |
| `rotowire_lineups` | rotowire.com/basketball/nba-lineups.php (robots allows) | 25 s | Projected/confirmed starters plus the MAY NOT PLAY tags. Games that have started are ignored. |
| `rotowire_news` | RotoWire NBA RSS | 60 s | Player blurbs ("Name: summary"). RotoWire caches the feed for 300 s; `rotowirenba.bsky.social` is the fast path for the same blurbs |
| `realgm_wiretap`, `cbs_nba` | RSS | 30 s | |
| `bluesky` | 51 insider / beat / team / aggregator accounts via the public AppView (`app.bsky.feed.getAuthorFeed`, no auth) | tier 1: 15 s, tier 2: 20 s, tier 3: 25 s | Posts are kept when they name a player or team, or read as news. `shamsbot.bsky.social` is an unofficial mirror of Shams Charania's X posts; its createdAt is the mirror's repost time. |
| `x` | X API v2 user timelines of the `platform: "x"` reporters | 15 s | **Stub, disabled**: needs a bearer token (`X_BEARER_TOKEN` or `~/.momento/x_bearer_token`). Never scrapes x.com. |
| `hoopshype_rumors`, `nba_com_news`, `espn_rss` | RSS | — | Disabled: 402, 403, and an empty 202 respectively (2026-10-12) |

**Reporter list:** `sources.json` → `reporters` holds name, handle, platform, tier, teams, kind and enabled. Tier 1
is national insiders and official accounts, tier 2 is national writers and team beat writers, tier 3 is
aggregators and analysts. The installer copies `sources.json` to `~/MomentoArchive/news/sources.json`. The daemon
hot-reloads that copy when it changes, so an edit there applies without a restart. The next install overwrites
it, and the previous copy is kept as `.bak.<ts>`.

**Adding a source:** subclass `sources.base.Source`, set `TYPE` and implement `poll()`, which returns item dicts.
Import the module in `sources/__init__.py` and add an entry to `sources.json`. The source keeps its memory in
`self.state`, which is persisted after every poll, so a restart does not flood or forget.

## Pipeline

1. **Poll:** each source runs on its own cadence in a thread pool. The first poll of a source (or of a Bluesky
   account) is a silent baseline, except items published in the last 2–3 h, which are flagged `backfill`.
2. **Enrich:** players are resolved by ESPN id, by name and team, or by free text. A full name can match anywhere.
   A bare last name only matches when it is unique on a team the text already mentions. Teams come from the
   players, the text and the reporter's teams. The game is the team's next ESPN slate game (today or tomorrow ET).
   Classification is rule based (`classify.py`) and produces one of these categories: starter_out, lineup_change,
   starter_in, injury_status, minutes_restriction, rest, trade_signing, rotation, general. It also produces a
   status: OUT, DOUBTFUL, QUESTIONABLE, PROBABLE or AVAILABLE.
3. **Dedupe:** cluster keys are listed in `rank.py`. One example is (player, status) for availability news. The
   earliest `first_seen` item becomes the headline, and the others are kept as corroborations with their lag.
4. **Urgency (0–100):** category × status × (0.35 + 0.65·player importance) × source tier × time to tip, plus 0.05
   per extra source. Player importance comes from last season's ESPN minutes and a usage proxy (FGA + 0.44 FTA +
   TOV); the current season replaces it once a player has 5 or more games. The feed shows "hot" items first
   (urgency ≥ 60, first seen in the last 3 h), newest first, then everything else newest first.

## Sleep, power-off, Wi-Fi drops

The daemon picks up where it left off:

- **Offline:** when a source hits a network error, the loop probes connectivity (TCP to ESPN, Bluesky,
  1.1.1.1). If the probe fails, polling pauses, `network down` is logged once, and the probe repeats every 15 s.
- **Sleep:** a jump of more than 20 s in the loop clock means the Mac slept or the process was stopped.
- **Resume:** after an outage or a sleep, every source is polled immediately in catch-up mode:
  - Bluesky pages back with its cursor (up to 8 × 25 posts per account) to the account's last successful poll.
  - The injury report walks every missed 15-minute slot oldest first (at most 96) and diffs each report in order,
    so each change keeps its own report time.
  - ESPN news reads 100 deep.
  - RSS feeds, the ESPN injury table and the lineups diff against their saved state.
- **Catch-up items:** they carry `extra.catchup`. `first_seen` is when the feed actually saw the item and
  `published_at` is the source's own time. The latency stats count them separately (`n_catchup`) and keep them
  out of the live median.
- **Restart:** launchd KeepAlive restarts a dead process. Per-source state is on disk, so a restart behaves like a
  resume.
- **Heartbeat:** `data/state/heartbeat.json` is rewritten every loop cycle (about 1 s). It holds pid, cycle,
  online / offline_since, last_resume {reason, gap_s}, last_item_at, catchup_pending and polling. A fresh
  heartbeat with no new items means "alive but quiet".

## Run / data

```bash
research/nba_news/tools/install_launchd.sh
```

The installer creates launchd agent `com.momento.news.feed` (KeepAlive). It runs from `~/MomentoArchive/news/runtime`
because launchd cannot read `~/Desktop`. The log is `~/MomentoArchive/news/logs/run.log`.

```bash
PYTHONPATH=~/MomentoArchive/news/runtime NBA_NEWS_DATA=~/MomentoArchive/news/data /opt/homebrew/bin/python3 -m nba_news.run --status
```

Data lives in `~/MomentoArchive/news/data/`:

- `items/YYYY-MM-DD.jsonl`: every enriched item, append-only
- `raw/<date>/<source>/`: raw bodies, kept when they change
- `state/<source>.json`
- `ref/players.json`: player index, refreshed every 12 h
- `latest.json`: the page's input, rewritten when new items land and at least every 20 s

Tests:

```bash
ROLLER/.venv/bin/python -m pytest research/nba_news/tests -q
```

## Latency

Target: news shows on the desk within 30 s of the source publishing it. Every fast source polls every 25 s or
less. latest.json is rewritten within 1 s of a new item. The desk stream pushes the file stamp every second, and
the page re-fetches.


Latency is measured as `first_seen − published_at`. Backfill is excluded. The NEWS page's sources tab shows it
per source: median, how often the source was first on stories that more than one source carried, and its lag
when it was late. Bluesky is bounded by its tier cadence plus about 1 s of AppView indexing. The injury report is
bounded by the slot time plus publishing delay plus up to 60 s.
