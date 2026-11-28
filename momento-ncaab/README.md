# MOMENTO NCAAB — live totals dashboard (read-only, paper)

`bin/momento-ncaab` → http://127.0.0.1:3751 (launch config `momento-ncaab` in `.claude/launch.json`). Kalshi KXNCAAMBTOTAL public data + ESPN scoreboard/summary. Places no orders; no account feed (portfolio service :3401 offline) so positions are labeled MANUAL/REPLAY.

- `server.py` feeds, SSE, `/api/card/{ticker}` (identity-checked position card), `/api/hist`, `/api/live/{gid}`, `/api/house_backtest`
- `calc.py` fees (quadratic, maker/taker), bid-ladder walk, trims, required rate, neighbor fair (PAV), hold-vs-sell
- `house.py` HOUSE v0 remaining-scoring distribution + chronological benchmark (exploratory)
- `hist_build.py` → `hist/games.json` (P5-vs-P5 2024-26, per-minute paths)
- `web/identity.js` contract identity (ticker is the key; strike/game/book verified)
- Ladder recorder: `~/MomentoArchive/momento-ncaab/ladder/YYYY-MM-DD.jsonl` (live games, 2 s) for later replay
- Tests: `graphento/backend/.venv/bin/python -m pytest momento-ncaab/tests` and `node --test momento-ncaab/tests/identity.test.mjs`

## Order ticket (maker NO bids + cancel)
Off by default. `MOMENTO_NCAAB_ORDERS=1 momento-ncaab/bin/momento-ncaab` = **DRY RUN**: stage and confirm work, the exact Create-V2 body is logged
to `~/MomentoArchive/momento-ncaab/orders/*.jsonl`, nothing is sent and the exchange is never contacted. Real orders need ALL of: `MOMENTO_NCAAB_ORDERS=1`,
`MOMENTO_NCAAB_LIVE=1`, and an unexpired owner-written `~/.kalshi/ncaab-armed.json` (`{"max_contracts":5,"max_notional_usd":5,"expires_utc":"2026-11-27T04:00:00Z"}`).
`~/.kalshi/ncaab-DISARM` refuses every new order instantly (cancels stay allowed). `MOMENTO_NCAAB_ACCOUNT=1` reads resting orders/position (signed GETs).
Only post-only GTC bids with a 120 s exchange-side expiry; no taker, no sells, no IOC. Gates (orders.py `gates`, run at stage AND confirm): caps, 1¢ tick,
bid strictly below the NO ask, identity (game/strike/side), ladder ≤5 s, book ≤3 s, ESPN poll ≤10 s, score source ≤25 s outside a timeout, token+Origin, 1 order/s.
Keys: B stage, Enter confirm (10 s ticket), Esc discard. Uses `deploy/kalshi_common.py` (`man-` client ids). Tests: `tests/test_orders.py` (no network).

## Demo market maker (rule NCAAB_TOTALS_MM_V1)
`MOMENTO_NCAAB_ORDERS=1 MOMENTO_NCAAB_TARGET=demo MOMENTO_NCAAB_AUTO=1 MOMENTO_NCAAB_DEMO_MAX=300 MOMENTO_NCAAB_DEMO_NOTIONAL=300 momento-ncaab/bin/momento-ncaab`
runs `autobot.plan` every `loop_s` seconds on the DEMO exchange only: market-anchored fair value (neighbor fit + shrunk model tilt), layered NO bids/offers with
inventory skew, a selective taker (IOC), $300 per-game budget. Parameters: `auto_params.json` (edit in the dashboard BOT tab; each change = new evaluation segment).
The BOT tab renders the full write-up from the live parameters and a live worked example (`/api/auto/report`, `.md` for copy/paste); `BOT_REPORT.md` is a snapshot.
Pause: BOT tab button or `~/.kalshi/ncaab-AUTO-PAUSE`; kill: `~/.kalshi/ncaab-DISARM`. Logs: `~/MomentoArchive/momento-ncaab/auto/*.jsonl`. Tests: `tests/test_autobot.py`.

## HALFBOT (halftime pace-gap trade, DEMO exchange only)
`bin/halfbot demo|shadow|report|pause|resume`. Rules in `halfbot_rules.py`, frozen with `research/ncaab_pace_gap_reversion/FORWARD_PROTOCOL.md`: at halftime (ESPN halftime, 120 s, score unchanged) with pace gap >= +50%, rest 100 NO at the NO bid for 300 s; on a fill, maker sell at entry + 20c with no stop; at game minute 32 pull the offer and IOC-sell at the bid. Separate process from the :3751 server and its `mm1-` demo bot (own `hg1-` client ids, state in `~/MomentoArchive/momento-ncaab/halfbot/`). `demo` needs the demo target (the launcher sets it: demo caps 100 contracts / $70) and refuses otherwise; `shadow` only logs decisions and intents. Every order passes `orders.gates`; `~/.kalshi/ncaab-DISARM` or `halfbot/PAUSE` stops new orders. Demo fills are not production fills: the forward test (`forward_score.py`) remains the evidence; this bot is for execution mechanics only. Never touches production, momento-nba-001, momento-live or `auto_params.json`.
