# 2. Pregame Injury Sources

| Source | Status | Coverage | Timestamps | Adapter |
|---|---|---|---|---|
| Official NBA injury report PDFs (`ak-static.cms.nba.com/referee/injury/Injury-Report_<date>_<slot>.pdf`) | **integrated** | 2019-11 → present (probed); hourly slots (01/05/06/08 PM ET) through late 2025, 15-minute slots from the 2025-26 season; no files on preseason days | publication time = the slot in the filename (ET); first-observed and ingestion times recorded | `availability/injury_reports.py` |
| NBA.com daily lineups JSON (`stats.nba.com/js/data/leaders/00_daily_lineups_<date>.json`) | blocked | — | — | stats.nba.com hangs from this machine (every endpoint, incl. PlayByPlayV3, boxscoretraditionalv3, GameRotation) |
| liveData box score (`status`, `notPlayingReason`, `notPlayingDescription`, `starter`, `oncourt`, `played`, `minutes`) | **live only** | archived with receipt time during live games (`live/archive.py`); the finalized historical file is Tier D (labels / reconciliation) | receipt time | `live/archive.py` |
| Team announcements, beat-reporter feeds, ESPN injuries | not integrated (the news daemon in `research/nba_news` exists for the Desk; it is not a STRYKE input) | — | — | — |
| Paid aggregators (SportsDataIO, Sportradar, …) | **excluded by mandate** | — | — | — |

Parsed per report row: game date / time / matchup, team, player, current status (OUT / DOUBTFUL / QUESTIONABLE / PROBABLE / AVAILABLE), reason text → category (injury / illness / G League / rest / suspension / personal / not with team / return to competition / trade pending / other) and body part when disclosed; NOT YET SUBMITTED rows are kept as team-level observations and never read as "everyone available". Original status labels are preserved (`status_raw`); unknown never becomes available.

Matching: player name (diacritics stripped) + team within the season's player_game names (match confidence 1.0 exact, 0.8 last-name + initial, 0.6 unique cross-team); game by date + team. Match rate on 2025-11-15: 96% before diacritics handling, 100% after.
