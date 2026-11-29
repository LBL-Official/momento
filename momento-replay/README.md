# MOMENTO REPLAY

Interactive market-maker replay of a past NCAAB game: the archived Kalshi totals ladder on a scrubbable clock, Pinnacle (pinnodds) fair odds beside it, the pace-gap quantities as they evolve, and a post-only / take ticket whose fills are SIMULATED against the archived tape. Research and rehearsal only.

**Launch** (read-only on every archive; no order code, no Kalshi credentials, no network calls):

```bash
momento-replay/bin/momento-replay          # http://127.0.0.1:3781
momento-replay/bin/momento-replay test     # pytest (38 tests)
momento-replay/bin/momento-replay stop
```

Deep link: `http://127.0.0.1:3781/?game=h2:26NOV16CLMBNW`. First start builds a Pinnacle index (~6 s) and, once, a catalog of the recorder games (~40 s, cached under `~/MomentoArchive/momento-replay/`). Game packs are cached there too (`packs/`); nothing is written inside any archive.

## What you get
* **Clock** (`clock.py`): receipt-time replay. Play / pause, 1x-30x, step +-5 s / +-30 s, scrub bar with marks, jump to tip, half, next timeout, next score, final. Nothing after `t` is shown or used (ESPN state by `first_seen_ns`, quotes and prints by our collectors' receipt stamps, Pinnacle by `rt`). Seeking backwards discards later actions and re-simulates (deterministic).
* **Book**: strikes with NO bid / ask (+ displayed size when the source has it), spread, last print, Pinnacle fair NO at the same strike and the gap in pp, your position under both fill bounds, open orders. Selected strike: 15-minute NO bid/ask history, prints, top of book, your orders and simulated fills.
* **Game**: score, clock, events (scores, timeouts, period ends), moneyline L1, Kalshi-implied total (50% crossing), observed vs market-implied pace, gap = (I-S)/left / (S/elapsed) - 1 (equals I/S - 2 at the half), PPA / xPA / shooting luck from the play-by-play so far (league priors from `games_1h.parquet`).
* **Pinnacle**: de-vigged (power method) total line at 50%, Kalshi-implied minus Pinnacle in points, home win fair vs Kalshi home mid in pp, home margin line, row age; plain notes for "no Pinnacle coverage", "pregame line only" and "stale".
* **Game**: simulated post-only bids / offers (NO side, any strike, size, price), cancel, takers. Inventory, average cost, realized (gross), unrealized (mark-to-bid), fees, total, max drawdown, time underwater, settlement and a score card at the end (conservative total, optimistic total, hold-the-entries baseline).
* **Our stats by it**: gap-band base rates (games, under-I rate, final minus I, shooting luck), ITM NO at 40-75c held to settlement per band (all from `research/ncaab_1h_pace_gap_notebook/data`), this game's frozen half-time row (shown only once the half has been reached; the final total is hidden), the verdict line of each study (`ncaab_pace_gap_ladder_v2`, `ncaab_2h_acceleration_v1`, `ncaab_ga_oos_v1`, the notebook), and your REAL fills on the game from `~/MomentoArchive/momento-ncaab/mytrades/*.json` (read-only, shown only up to the replay time).

## Data, and what it cannot tell you
| Source | Games | Book | Prints | Play-by-play |
|---|---|---|---|---|
| `h2` = `~/MomentoArchive/ncaab/h2pace` | 2026-11-02..24 (953 with a final) | L1 snapshots ~1 Hz, **no sizes**, totals + moneyline | yes (block trades excluded) | yes (ESPN) |
| `ld` = `~/MomentoArchive/momento-ncaab/ladder` | 2026-11-26..28 (147 events) | L1 ~2 s **with displayed sizes**, totals only | **none** | none (scores derived from score changes) |

* **Books are top-of-book only.** The archive has no depth: every depth view is L1 and says so. Takers never walk the book.
* **Fills are assumptions** (`fills.py` header). Resting orders fill from prints: conservative = strictly through your price, optimistic = at-or-through, each print used once; queue position is unknown, so the two bounds bracket the assumption, not reality. Recorder games have no prints: QUOTE-CROSS fills (ask through your bid, sized by displayed size), few fills, low fidelity. Latency 1 s each way, post-only checked at entry and arrival, cancel race (cons bound still fills 1 s after an effective cancel), fees `calc.fee` (maker 0.0175 p(1-p), taker 0.07 p(1-p), ceil to the cent per fill). Engine time is quantized to 1 s so the result does not depend on the browser's tick rate.
* **Pinnacle coverage is partial**: recordings start 2026-11-11 12:00Z, live in-play rows exist for part of the games (132 of the h2 games and 32 of the ld games have >50 live rows), the rest are pregame only (labelled) or unmatched (labelled). Matching is by team names (h2) or event-code letters (recorder games) within +-5 h of the tip: the matched names are printed so you can check. Pinnacle values are fair probabilities, not prices. Clock skew between the hz-1 recorder and the Mac collectors is not corrected.
* **Full-game totals and the moneyline only.** The archive has no 1st-half totals ladder and no depth, so a halftime book is the full-game ladder at the half.
* **Holdout**: `replay_mm`'s frozen forward holdout (2026-11-25+) is respected: those games (the recorder set) are flagged "rehearsal only"; nothing here aggregates results across games or feeds any study.
* The stats panel is research context. The studies found no repeatable edge; the panel shows base rates, not a signal.

## Files
`server.py` FastAPI :3781 (static page + JSON API) · `session.py` one replay (clock + two engines + frame) · `fills.py` fill engine (pure) · `clock.py` · `feed.py` game packs from the archives · `pin.py` Pinnacle index/alignment · `pace.py` pace-gap quantities · `stats.py` our stats · `catalog.py` game list · `web/index.html` the page · `tests/`.
No order endpoint exists in this code. It never touches `momento-ncaab/auto_params.json`, the demo bot, `momento-nba-001` or `momento-live`.
