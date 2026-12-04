# True-live ESPN college PBP poller: design + minimal spec (2026-12-03)

Status: code in `live_poller/` (stdlib), unit file `deploy/momento-ncaab-live-poller.service` WRITTEN, **NOT installed**, network loop **never run**
(tests use a fake fetch). Installing needs owner approval, one step at a time; hz-1 untouched. Research only: read-only public GETs, submits nothing.

## Why
STRYKE-NCAAB polls ESPN once a day, so stored play timestamps are ESPN's own `wallclock` and receipt time is reconstructed (+60 s, `pit_basis=reconstructed`).
A live decision is only point-in-time if each play carries the time WE first received it.

## Design
* **Discovery** every 60 s: scoreboard (`/scoreboard?dates=<UTC day>&groups=50&limit=400`); games with state `in` join the poll set; a completed game gets one last poll, then is dropped.
* **Cadence** per game: 3 s while play is live, 6 s when the last play is a timeout / End Period (the decision window), process-wide ceiling 0.45 s between requests
  (same politeness constant as `stryke/http.py`, ~2.2 req/s). With n live games the per-game interval stretches to `n x 0.45 s` (20 games -> 9 s, 60 games -> 27 s): the
  cadence is the one thing that degrades with slate size, and it is logged. A TV timeout (~2 min) is therefore always sampled at least a few times; the receipt lag of a trigger
  is bounded by the game's interval (3 s alone, 9-27 s on a full slate). Need more than that -> a second source, not a faster poll.
* **Stamping**: every play first seen in a response is appended with `request_sent_ns`, `receipt_ns` (host clock on arrival, the only receipt time claimed),
  `prev_poll_ns` (the previous response that did not contain it -> the play was published in `(prev_poll_ns, receipt_ns]`) and ESPN's `wallclock_ns` (informational).
  Receipt is conservative: never earlier than the truth.
* **Edits / removals**: ESPN rewrites plays (score fixes, deletions). Same play id with changed text/score/clock -> appended `revision` row; a play that vanishes -> `removed`.
  History is never overwritten; `observations()` replays first-seen rows only, so a forecast made on a play later revised stays reproducible (and the revision is auditable).
* **Store**: `<NCAAB_LIVE_OBS>/<game_id>.jsonl`, append-only, one writer (the poller). Row fields = STRYKE `plays` columns (seq = ordinal, play_id, period, clock_seconds, type_text,
  text, team_id, athlete_id_1/2, scoring, score_value, home/away score) + the stamps above. Reload-safe (state rebuilt from the file).
* **Consumption**: `live_poller.poller.observations(path)` -> `registry.Observation` list with payload `{type,text,team_id,athlete_id_1,seq,scoring,score_value,source:"live_poller",prev_poll_ns}`;
  the L adapters need exactly these keys. Supervisor integration: have `StrykeDbProvider.observations` prefer this store when a game has a file, else fall back to the reconstructed plays.
* **Resources**: ~150 MB, 30 % CPU quota, `momento-apps.slice`, restart always. Disk: ~100 KB per game.

## Known limits / open questions
* ESPN summary latency itself (data published after the real event) is unmeasured; receipt stamping bounds OUR lag, not ESPN's. Measure by comparing `receipt_ns` with the
  broadcast-synced `wallclock` of plays over a week before trusting sub-10 s decisions.
* Clock stoppages inside the play list are coarse (ESPN clock is whole seconds at live).
* Starting lineups: the summary's box/roster `starter` flags appear around tip; the poller does not yet store them (needed by L6): add a `lineup` row from the first summary with starters.
* One IP, one process; ESPN may rate-limit or change the schema: poll failures back off 15 s and are logged to stderr, never fabricated.
