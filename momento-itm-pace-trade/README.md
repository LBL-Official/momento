# momento-itm-pace-trade — hosted READ-ONLY "ITM Pace Trade" (NBA + NCAAB live totals desks)

Derived by `tools/derive.py` from the owner's local desks (`momento-nba/` NBA :3761 / NCAAB :3771, shared `momento-ncaab` modules, `momento-pace-public` engine); none of the originals is touched.
Live Kalshi public REST + ESPN only (no key, no WebSocket). One process per league (the house/history modules are bound per league): `momento-itm-nba` (:3762) and `momento-itm-ncaab` (:3772, with the read-only
quant engine mounted at /engine and shown in the Quant tab). Front door `portal/index.html` with an NBA / NCAAB switch; nginx routes /itm/ -> portal, /itm/nba/ and /itm/ncaab/ -> the two processes.

REMOVED for real: order ticket UI and B/Enter/Esc, `/api/order*`, `/api/orders`, token, `orders.py`, `kalshi_common`, the demo bot and Bot tab, the Maker panel (it depended on Pinnacle), Pinnacle.
`tests/test_itm.py` greps the package and the deploy tarball for order code / secrets / banned files and, per league, checks every route is GET-only, order routes 404, POST/PUT/DELETE 405, no CORS, caching, rate limits, only Kalshi + ESPN reachable.

Hosting layer (`desk/itm_guard.py`): per-class upstream token buckets (markets, live_data, order books, ESPN; 10 s cool-down on 429), slower market polls (4 s), round-robin live_data, batched order books (one request per 40 tickers),
API cache with request coalescing, per-IP 20/s and global 250/s limits, GET/HEAD only, URL length limit, no CORS.
Kalshi budget (sum of both processes about 2 req/s): NBA markets 0.5 + live 0.1 + books 0.35; NCAAB markets 0.7 + live 0.1 + books 0.35; ESPN 1.0 / 1.5. Data ages show in the page banners.
Measured locally: NBA 45 MB / about 1% CPU; NCAAB 78 MB / about 5% CPU; Kalshi about 1.5 req/s combined.
Not in the hosted build: the NBA/NCAAB Maker tab, Pinnacle columns, anything that orders.

Local run: `tools/run_local.sh nba 3762` and `tools/run_local.sh ncaab 3772`. Tests: `uv run --python 3.12 --with pytest --with fastapi --with uvicorn --with httpx --with numpy --with pyarrow python -m pytest tests -q`.
hz-1: `deploy/install.sh` (pre-check, user `itmpace`, /opt/momento-itm, venv, two units in momento-apps.slice with CPUQuota 40% and MemoryMax 350M / 450M, nginx snippet, public-port verification, auto-rollback) and `deploy/rollback.sh`.
Site: `deploy/site_patch.py <site/strykemachine>` adds the "ITM Pace Trade" button left of "Pace spread" and the /itm-pace-trade rewrites.
