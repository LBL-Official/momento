# 2. Data Sources and Coverage

## Adapters

| Source | Seasons | What it provides | Adapter | Notes |
|---|---|---|---|---|
| NBA liveData play-by-play + boxscore (S3 origin mirror) | 2019-20 → current | every action with `actionNumber`, `clock`, `period`, team/person ids, `actionType`/`subType`/`descriptor`/`qualifiers`, `shotResult`, `xLegacy`/`yLegacy`, `shotDistance`, `isFieldGoal`, `scoreHome`/`scoreAway`, `possession`, `timeActual`, edits | `sources/livedata.py` | the authoritative feed; `stats.nba.com` (PlayByPlayV3 and every nba_api stats endpoint) hangs from this machine and is **not** used |
| ESPN site API scoreboard + summary | 2015-16 → 2018-19 | plays with type text, coordinates (feet), wallclock, participants, scores; box with starters | `sources/espn.py` (normalizer `espn-1.3`) | no `possession` field (inferred), no NBA area labels (zones from geometry), integer minutes, occasional missing plays, some all-zero boxes (`BOX_UNAVAILABLE`) |
| cdn.nba.com headshots / logos | — | images | `sources/images.py` | presentation only |
| local news feed (`~/MomentoArchive/news`) | 2026 → | injuries, confirmed / expected lineups | `lineup/news.py` | current season only; nothing historical |

PlayByPlayV3 field preservation: the reconstruction keeps the raw feed payload per game (`raw/<season>/<gid>_{box,pbp}.json.gz`, ESPN `_espn.json.gz`) with fetch time and engine version; events keep `action_number`, `order_number`, `sub_type`, `descriptor`, `qualifiers`, `shot_result`, scores, `edited`, `time_actual`. `actionNumber` is never used as a sole key: events are keyed by `(gid, action_number)` within the ordered reconstruction and duplicates are detected by the reconciliation checks.

## Coverage matrix

`GET /api/historical/coverage` is the live matrix (games, shots, possessions, wallclock share, box-vs-pbp field-goal gap, source, timestamp quality per season/competition). `GET /api/historical/quality?season=` lists per-team reconciliation gaps. The History → Data Coverage page renders it.

| Era | Play-by-play | Coordinates | Lineups / subs | Wallclocks | Possession field | Box |
|---|---|---|---|---|---|---|
| 2019-20 → 2026-27 | liveData | tenths of a foot, area labels | starters + substitutions | `timeActual` per event | yes | full |
| 2015-16 → 2018-19 | ESPN plays | feet (converted) | starters + substitutions | ESPN wallclock | inferred from acting team | integer minutes; some empty boxes |

## What the sources cannot provide (never fabricated)

Touches, passes, possession initiators, defender distance / contests, shot-clock readings, tracking speed / load, exact defensive matchups, historical injury reports, timestamped lineup announcements, feed publication logs. Features that would need them are implemented in their PBP-only form and say so in their limitations.
