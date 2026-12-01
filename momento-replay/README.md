# MOMENTO REPLAY

Interactive market-maker replay of past NCAAB games: the archived Kalshi totals ladder on a scrubbable receipt-time clock, Pinnacle (pinnodds) de-vigged odds beside it, the pace-gap quantities as they evolve, and a click-to-trade price ladder whose fills are SIMULATED against the archived tape (conservative and optimistic bounds side by side). Research and rehearsal only.

**Fully static app** (`web/`): the engine runs in the browser (`web/js/engine.js`), the data is pre-built game packs (`web/data/`, 1,070 games, ~120 MB, not in git). There is no server logic, no order code and no network call apart from loading the packs. That is what makes it hostable next to STRYKE / MACHINE as plain files.

```bash
momento-replay/bin/momento-replay           # http://127.0.0.1:3781  (builds the packs first if web/data is missing)
momento-replay/bin/momento-replay export    # rebuild all packs from the archives (~10 min)
momento-replay/bin/momento-replay test      # 19 node tests (incl. parity with the Python engine) + 33 pytest
momento-replay/bin/momento-replay stop
```

## Using it
Opens on a featured game at halftime. **Play** (1x-30x) or click/drag on any chart or the timeline to jump (rewinding discards actions after that moment and re-simulates). In the **price ladder** click left of a price to post a NO bid, right of it to post an offer; at/through the touch it takes instead; click your own size to cancel. Drag an order line on the strike chart to re-price it. Hotkeys: Space, arrows (+Shift), up/down strike, 1-5 speed, B / O / X. Charts: Kalshi NO bid/ask with prints, Pinnacle fair NO at the strike, your orders and fills; Kalshi-implied total vs Pinnacle total vs observed pace; your P&L under both bounds. Right column: score, pace gap (PPA / xPA / luck), Pinnacle block, ticket, orders, P&L, score card, simulated fills, our stats (gap-band base rates, ITM NO 40-75c, study verdicts, your real fills from `mytrades`).

## Honest limits
* **L1 only**: no depth in the archive (h2pace has no sizes; the recorder has displayed size at the best level). Takers never walk the book.
* **Fills are assumptions**: resting orders fill from prints (conservative: strictly through; optimistic: at-or-through; each print used once; queue unknown). Recorder games (11-26+) have no prints: quote-cross fills, few, low fidelity. 1 s latency each way, post-only, cancel race, `calc.fee` rounding. A simulated fill is not a real fill.
* **Pinnacle** live rows exist for part of the games (132 h2 + 32 recorder games with >50 live rows); others are pregame-only or unmatched (labelled). No 1st-half totals ladder exists in the archive.
* The pack holds the whole tape; the app enforces no-look-ahead in code (tested). Forward-holdout games (2026-11-25+) are flagged rehearsal-only; nothing aggregates across games.
* Engine parity: `engine.js` is checked fill-for-fill against the Python reference `fills.py` on real packs (`tests/make_parity.py`).

## Hosting on the Hetzner box (NOT done: needs the owner's approval)
`deploy/publish.sh` rsyncs `web/` to the host; `deploy/Caddyfile.snippet` serves it behind a login. Static files only: no new process or port, ~120 MB disk. Keep it **private** (login) until Kalshi answers the data-permission request (`docs/operations/KALSHI_PERMISSIONS_REQUEST.md`): the packs contain Kalshi-derived book data and Pinnacle data. Nothing has been created, changed or copied on any server.

## Files
`web/index.html`, `web/js/{engine,charts,app}.js` (the app) · `export.py` (packs from `feed.py` / `pin.py` / `stats.py` / `catalog.py`) · `fills.py`, `clock.py`, `pace.py` (Python reference) · `serve.py` · `tests/`.
