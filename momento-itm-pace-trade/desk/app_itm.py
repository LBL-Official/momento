"""Entry point of one hosted league process.   ITM_LEAGUE=nba|ncaab ITM_PORT=<port> uvicorn app_itm:app --host 127.0.0.1 --port <port>
NBA: the desk (native quant). NCAAB: the desk plus the read-only quant engine mounted at /engine. One poller per process; shared upstream limiter; no write endpoint."""
import asyncio, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
LEAGUE = os.environ.get("ITM_LEAGUE", "nba").lower()
os.environ["MOMENTO_LEAGUE"] = LEAGUE
os.environ.setdefault("ITM_ENGINE_URL", f"http://127.0.0.1:{os.environ.get('ITM_PORT', '3772')}/engine")
sys.path.insert(0, str(HERE))
if LEAGUE == "ncaab":
    sys.path.insert(0, str(HERE.parent / "engine"))          # the engine's own house / dists / hist (NCAAB history), bound before anything else imports them
import desk_server as desk
import itm_guard
app = desk.app
if LEAGUE == "ncaab":
    import engine_server as eng
    itm_guard.shared_snapshot(eng.app, eng)
    app.mount("/engine", eng.app)
    async def _start_engine():
        for fn in eng.app.router.on_startup: await fn()
    app.router.on_startup.append(_start_engine)
itm_guard.install(app, LEAGUE)
