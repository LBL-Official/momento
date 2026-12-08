# NCAAB live observation feed (ESPN college PBP + scoreboard)

Status 2026-12-04: code in `ncaab/machine/live_poller/` (stdlib only), unit `deploy/momento-ncaab-live-poller.service` and plist
`deploy/com.momento.ncaab.live.poller.plist` WRITTEN, **NOT installed anywhere** (owner approval, one step at a time). Tested locally against four live
games (below) and with unit tests (`live_tests/test_poller_matrix.py`, `live_tests/test_poller_stamps.py`: 10 pass). Research only: read-only public GETs, submits nothing.

Why it exists: STRYKE-NCAAB polls ESPN once a day, so stored plays carry ESPN's own `wallclock` and receipt is reconstructed. The Kalshi archive on hz-1 polls
the NCAAB summary every 60 s (measured: median `first_seen - prev_poll` = 60.3 s), so its `first_seen_ns` is exact only to a minute. A live forecast is point-in-time
only if every observation carries the time WE received it. `Observation.received_ns` is that time and the only clock a live adapter may use.

## What is stamped (per request, per play)
| field | meaning |
|---|---|
| `request_sent_ns` | host CLOCK_REALTIME ns taken immediately before the socket write |
| `receipt_ns` / `first_receipt_ns` (play rows) | ns when the full response body had arrived; for a play = the response in which it FIRST appeared. This is `Observation.received_ns` |
| `prev_poll_ns` | receipt of the previous response (changed or not, failed polls excluded). The play was published in `(prev_poll_ns, receipt_ns]`; the true receipt lag is bounded by that width |
| `provider_event_ns` / `wallclock_ns` | ESPN's own play `wallclock` (provider event time, informational, never a decision clock) |
| `raw` | the verbatim provider play object, on every `play` and `revision` row |
| poll row (`<gid>.polls.jsonl`) | one row per response: sent / receipt / HTTP status / bytes / `plays_sha` / `n_plays` / `changed` / `new_plays` / game state, period, display clock / `Date`, `Age`, `Cache-Control` headers; failures are rows too (`error`, null receipt), so an outage is visible and widens `prev_poll_ns` honestly |

## Files (append-only, one writer per store)
`$NCAAB_LIVE_OBS/<gid>.jsonl` rows: `play` (first sight), `revision` (same play id, any change in text / score / clock / type / period / raw; carries `rev`, `changed` field list,
`prev_poll_ns`), `removed` (id vanished from the list), `restored` (it came back). `<gid>.polls.jsonl` as above. `<gid>.first.json.gz` is the full raw summary the first time the game is
seen (box score, rosters, starters) and `<gid>.final.json.gz` the full raw summary at the final; neither is ever overwritten. History is never rewritten; a reload rebuilds state from the files.
Cost: ~20 KB gzipped per request on the wire, ~100-300 KB per game on disk (full per-poll bodies are NOT stored: 190 KB x ~1 800 polls per game would be ~340 MB; the play objects
and the per-poll sha256 are the lossless record of what changed, `first`/`final` snapshots the rest).

## Cadence, politeness, conditional GETs
* Discovery every 60 s: `scoreboard?dates=<d>&groups=50&limit=400` for UTC yesterday, today and tomorrow. **Bug fixed from the first draft:** ESPN's `dates` is a US-evening day, not UTC:
  at 03:55Z on 12-04 every live game was listed under `20261203`, so a "today UTC" query would have found none of them. A game is watched when `state=in`, or `pre` within 10 min of tip
  (so the first plays are stamped), and gets one final poll when `completed`.
* Per game 4 s while play is live, 6 s on a stoppage (timeout / End Period / halftime), 20 s pregame. Process-wide ceiling 0.45 s between any two requests (same as `stryke/http.py`,
  ~2.2 req/s); with n games live the interval stretches to `n x 0.45 s` (20 games -> 9 s) and the receipt-lag bound with it. Failures back off 15 s. Single process, one IP.
* ESPN's summary is served from a shared cache: `Cache-Control: max-age=N` with N between 1 and 10 and varying request to request (the remaining TTL), so polling faster than ~4 s re-reads
  identical bytes. 4 s is the floor, not 3.
* **Conditional GETs:** the endpoint sends no `ETag` and no `Last-Modified` (checked 2026-12-04), so a server-side 304 is impossible today. The client sends `Accept-Encoding: gzip`
  (190 KB -> 21 KB), sends `If-None-Match` / `If-Modified-Since` automatically if the server ever starts to supply validators (unit-tested, a 304 is a poll row), and de-duplicates
  client-side: the sha256 of the `plays` array decides whether anything is parsed or written (unchanged polls cost one poll row).

## Observation interface
`live_poller.poller.observations(path)` -> `registry.Observation` list in receipt order: `received_ns = first_receipt_ns`, `source_event_ns = provider wallclock`, `kind` = `timeout` /
`final` / `score_state`, payload `{type, text, team_id, athlete_id_1, seq, play_id, scoring, score_value, source:"live_poller", prev_poll_ns, request_sent_ns}`. Revisions are NOT re-emitted
(a forecast made on a play later revised must stay reproducible); they are auditable in the file. `LiveObsProvider(root, fallback)` implements `Provider.observations(gid, since_ns)`:
the live store when the game has a file, otherwise the fallback (`StrykeDbProvider`, reconstructed). No edit to `supervisor.py` was made (owner of that file: wire it with
`provider = LiveObsProvider(fallback=StrykeDbProvider())`).

## Local test, 2026-12-03 ~19:58-20:02 PT (four live games, ~4 min)
`python -m live_poller.run --max-games 3 --stop-after-s 240` -> 130 polls, 100 % HTTP 200, median request latency 120-160 ms, poll spacing 4.3-4.9 s (6.3-6.8 s for the two games at halftime /
End Period), 1 452 plays stamped, 2 `removed` rows (a real ESPN deletion in game 401917379), the observations replay without error.
* **ESPN's list changes in bursts:** only 1-5 of the 7-56 polls per game returned a changed `plays` array; mid-game changes arrived 5, 31, 163 and 30 s apart carrying 1-3 plays each.
  Hammering faster than ~4 s gains nothing.
* **Publication lag is the real latency.** Receipt minus ESPN's own play `wallclock` for the 8 plays first seen live: 35-46 s (median ~38 s). The archive's 60-s poll shows median 59 s
  (p10 35 s, p90 84 s; n = 85 364 plays since 11-29). So the new poller removes ~20-25 s of our own lag; the ~35-40 s ESPN publication delay stays. It is unmeasured how much of
  it is the TV-sync `wallclock` itself being early; the test sample (n = 8) is small. Do not trust sub-40 s decisions off this feed; a second source (league API) would be needed.

## Install (NOT done)
hz-1: copy the repo `ncaab/machine/{live_poller,backend/ncaab_machine/registry.py}` to `/opt/momento/ncaab-src/ncaab/machine/...`, `cp deploy/momento-ncaab-live-poller.service /etc/systemd/system/`,
`systemctl daemon-reload && systemctl enable --now momento-ncaab-live-poller` (memory 150 MB / CPU 30 %, `/var/lib/momento/ncaab/machine/live_obs`). Mac fallback: the plist (its header lists the
copy-out-of-`~/Desktop` command). Run exactly one writer per store. The test store `~/MomentoArchive/ncaab/machine/live_obs_test/` is disposable.

## Open items
* Starting lineups: done. First sight of box-score `starter` flags appends one immutable `lineup` row per team (`team_id`, `starters`, `request_sent_ns`, `receipt_ns`) to `<gid>.jsonl`; read with `poller.lineups(path)`. Not emitted as an `Observation` (registry kinds have no `lineup`; registry.py untouched). Starters appear in the summary only around tip, so a game first seen late may have none until they show; none is fabricated.
* ESPN may rate-limit or change the schema: a schema change shows as `error` poll rows, never as fabricated data.
* Poll cadence vs slate size: on a 60-game evening the per-game interval is ~27 s; the 0.45 s ceiling is the constraint, raising it is an owner decision (ESPN's public API has no documented limit).
