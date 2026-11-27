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
- NBA has no engine yet (no NBA-trained models): the desk shows the market-implied pace, ladder, exit capacity and ticket only.
- Trade view has no house model or historical distributions: those live in `momento-ncaab` (full-game NCAAB only). The market-implied pace, exit capacity and decision card are shared (`momento-ncaab/web/decision.js`).
- Keys: ↑/↓ strike, ←/→ game, F/H scope, 1/2/3 size, B stage, Enter confirm, Esc cancel.
