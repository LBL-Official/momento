# MOMENTO NCAAB — live totals dashboard (read-only, paper)

`bin/momento-ncaab` → http://127.0.0.1:3751 (launch config `momento-ncaab` in `.claude/launch.json`). Kalshi KXNCAAMBTOTAL public data + ESPN scoreboard/summary. Places no orders; no account feed (portfolio service :3401 offline) so positions are labeled MANUAL/REPLAY.

- `server.py` feeds, SSE, `/api/card/{ticker}` (identity-checked position card), `/api/hist`, `/api/live/{gid}`, `/api/house_backtest`
- `calc.py` fees (quadratic, maker/taker), bid-ladder walk, trims, required rate, neighbor fair (PAV), hold-vs-sell
- `house.py` HOUSE v0 remaining-scoring distribution + chronological benchmark (exploratory)
- `hist_build.py` → `hist/games.json` (P5-vs-P5 2024-26, per-minute paths)
- `web/identity.js` contract identity (ticker is the key; strike/game/book verified)
- Ladder recorder: `~/MomentoArchive/momento-ncaab/ladder/YYYY-MM-DD.jsonl` (live games, 2 s) for later replay
- Tests: `graphento/backend/.venv/bin/python -m pytest momento-ncaab/tests` and `node --test momento-ncaab/tests/identity.test.mjs`
