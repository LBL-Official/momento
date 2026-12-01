# momento-pace-public — read-only live pace-spread dashboard (NCAAB totals)

Derived from `momento-ncaab/` (untouched) by `tools/derive.py`. Pulls Kalshi PUBLIC REST (markets every 2 s, order books, live_data) and the ESPN scoreboard / summary; no key, no WebSocket.
REMOVED for real: the order path (`orders.py`, `/api/order*`, `/api/orders`, ticket UI, token), the demo bot (`autobot`, `exits`, `lots`, `/api/auto*`, BOT tab), Pinnacle, disk logging, account reads, `~/.kalshi`.
`tests/test_public.py` greps the package AND the deploy tarball for order code / secrets and checks every route is GET-only.

Public hosting layer (`guard.py`): ONE poller; shared snapshot (one computation per second for every viewer, SSE capped at 300); upstream token buckets (Kalshi <= 2 req/s, ESPN <= 1 req/s, 10 s cool-down on 429,
only those two hosts reachable); API cache with request coalescing; per-IP (20/s) and global (250/s) limits; GET/HEAD only; URL length limit; no CORS; static 5 min, index no-store.

Run locally: `uv run --python 3.12 --with fastapi --with uvicorn --with httpx --with numpy --with pyarrow uvicorn app_public:app --host 127.0.0.1 --port 3752`
Tests: `uv run --python 3.12 --with pytest --with fastapi --with uvicorn --with httpx --with numpy --with pyarrow python -m pytest tests -q`

hz-1 kit (`deploy/`): `install.sh` (pre-check, user `pacelive`, /opt/momento-pace-live, venv, `momento-pace-live.service` in `momento-apps.slice` with CPUQuota 50% / MemoryMax 450M / hardening, nginx route
`/live/` on the existing 8082 server, public-port verification, auto-rollback on failure) and `rollback.sh`. Measured locally: idle about 9% of one core / 80 MB; 25 SSE viewers plus ladder polling about 5% / 113 MB;
upstream traffic stays at the limiter rates regardless of viewers.
