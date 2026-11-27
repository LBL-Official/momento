# MOMENTO NBA / NCAAB live desk

One screen for trading the totals ladders live: full game and 1st half, for NBA (`:3761`) and NCAAB (`:3771`).
Same code, one switch (`MOMENTO_LEAGUE`). Public GETs (Kalshi markets and order books, ESPN, Kalshi live_data) only; orders go through
`../momento-ncaab/orders.py` (DRY unless you arm it; maker NO bids + cancel, two-step confirm, caps, freshness gates).

```bash
MOMENTO_NCAAB_ORDERS=1 momento-nba/bin/momento-nba          # http://127.0.0.1:3761   (DRY: builds the order, sends nothing)
MOMENTO_NCAAB_ORDERS=1 momento-nba/bin/momento-ncaab-desk   # http://127.0.0.1:3771
```
Add `MOMENTO_NCAAB_TARGET=demo` for the demo exchange. LIVE needs the owner's arming file (see `momento-ncaab/orders.py`). Tests: `uv run --python 3.12 --with pytest --with numpy --with fastapi --with httpx pytest tests`.

- Pace now = points per minute since tip. Market implies = (50% line − score) / minutes left, from the ladder's mid prices. Gap compares them (hidden in the last 2 minutes of the window).
- Scope: Full game (NBA 48, NCAAB 40) or 1st half (NBA 24, NCAAB 20). 1st-half markets close at halftime.
- NCAAB desk: **Trade | Quant | Bot** tabs. Quant and Bot embed the engine on `:3751` (house model, historical comparable, neighbor-implied fair, strike selection, evidence, halftime signals, 3PA/FT/bonus, position card, demo bot), themed to match; selection follows the desk. Quant is full-game only. If the engine is down the tabs disappear. `?classic=1` on :3751 restores the old look.
- NBA desk: **Trade | Quant** tabs. Quant is native (`nba_quant.py`, `web/quant.html`, read-only `/api/q/{ladder,dists,validation,evidence}`): house-v0, historical comparable, pregame-line anchor and the Kalshi ladder's own distribution, strike table with edges, and a Validation page. Models are trained on NBA history (`hist/games.json`, rebuilt by `hist_build.py` from the rotations play-by-play; `validate_nba.py` re-runs the validation). Result: no model beats the pregame-line anchor, see `VALIDATION.md`. Full game only; no Bot tab.
- Trade view has no house model or historical distributions: those live in `momento-ncaab` (full-game NCAAB only). The market-implied pace, exit capacity and decision card are shared (`momento-ncaab/web/decision.js`).
- Size: default is dynamic, about $750 of contracts per game at the selected strike's NO price (re-sized when you change game or strike; 4 key); 100/400/800 or a typed number switch to a fixed quantity. Sizing only; orders stay DRY/gated.
- Keys: ↑/↓ strike, ←/→ game, F/H scope, 1/2/3 size, B stage, Enter confirm, Esc cancel.

- Per game: **⛶ Full screen** (key Z) enlarges the game view; **⧉ Pop out** opens the game alone in its own window (`/?solo=1#/g/<espn id>/<full|h1>`), so each game can have its own screen. The URL hash follows the selected game and scope.
- O/U edges in the ladder (`/api/edges`, `edges.py`): House and Hist edge (NCAAB full game, from the engine, taker all-in cost at your size) and Market edge (neighbor-implied UNDER probability minus top-of-book cost; every league and scope). Show as ¢ per contract, $ at size, or return. Edges are model estimates, not fills.
