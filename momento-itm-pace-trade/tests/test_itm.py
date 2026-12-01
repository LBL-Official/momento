"""momento-itm-pace-trade: the hosted desks are READ-ONLY: no order code, no secret, no write endpoint, bounded upstream traffic."""
import json, re, subprocess, sys, tarfile, textwrap
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = [r"orders", r"send_order", r"kalshi_common", r"(~|/|\")\.kalshi", r"/api/order", r"X-Ticket-Token", r"autobot", r"api/auto", r"pinnacle", r"KALSHI_API_KEY", r"PRIVATE KEY",
             r"Path\.home\(\)", r"expanduser", r"MomentoArchive", r"confirmOrder", r"stage_id", r"id=conf\b", r"id=stage\b", r"f-bot", r"maker\.html"]
POS_FORBIDDEN = [r"(?i)managing", r"MANAGING POSITION", r"(?i)position card", r"manualInventory", r"mn_pos", r"mn_dmode", r"mn_m\b", r"\bheld\b", r"basisC", r"basis_c", r"entry_basis", r"(?i)entry basis",
                 r"avg ¢", r"no_held", r"/api/orders", r"\.position\b", r"[\"']position[\"']", r"\bORD\b", r"\bacct\b", r"(?i)account", r"(?i)mytrades", r"(?i)portfolio", r"hqty", r"(?i)fills? (and|&) cancels"]
BANNED = ["orders.py", "autobot.py", "exits.py", "lots.py", "pin.py", "scalp.py", "maker.py", "kalshi_common.py", "ticket.js", "maker.html"]
FORBIDDEN = FORBIDDEN + POS_FORBIDDEN                                                    # no position / account / holdings feature in a public build


def _scan(files, base):
    for p in files:
        t = p.read_text(errors="ignore")
        for pat in FORBIDDEN:
            assert not re.search(pat, t, re.I if pat.islower() else 0), (str(p.relative_to(base)), pat)


def _code_files():
    return [p for p in ROOT.rglob("*") if p.is_file() and p.suffix in {".py", ".js", ".html", ".conf", ".service"} and not {"tests", "tools", "deploy", "__pycache__", "dist"} & set(p.relative_to(ROOT).parts)]


def test_package_has_no_order_code_secret_or_banned_file():
    _scan(_code_files(), ROOT)
    names = {p.name for p in ROOT.rglob("*") if p.is_file()}
    assert not (set(BANNED) & names), set(BANNED) & names


def test_tarball_has_no_order_code_or_secret():
    subprocess.run(["bash", str(ROOT / "tools/package.sh")], check=True, capture_output=True)
    with tarfile.open(ROOT / "dist/momento-itm-pace-trade.tar.gz") as tf:
        names = [m.name for m in tf.getmembers()]
        for m in tf.getmembers():
            if m.isfile() and m.name.rsplit(".", 1)[-1] in {"py", "js", "html"}:
                t = tf.extractfile(m).read().decode(errors="ignore")
                for pat in FORBIDDEN: assert not re.search(pat, t, re.I if pat.islower() else 0), (m.name, pat)
    assert not (set(BANNED) & {n.split("/")[-1] for n in names}) and "desk/desk_server.py" in names and "engine/engine_server.py" in names


LEAGUE_CHECK = textwrap.dedent("""
    import os, sys, json
    os.environ["ITM_LEAGUE"] = sys.argv[2]; os.environ["ITM_PORT"] = "3999"
    sys.path.insert(0, sys.argv[1]); os.chdir(sys.argv[1])
    import app_itm
    from fastapi.testclient import TestClient
    app = app_itm.app
    def walk(a, prefix=""):
        for r in a.routes:
            sub = getattr(r, "app", None)
            if sub is not None and hasattr(sub, "routes"): yield from walk(sub, prefix + getattr(r, "path", ""))
            else: yield prefix + getattr(r, "path", ""), getattr(r, "methods", None)
    routes = list(walk(app))
    assert all(m is None or m <= {"GET", "HEAD"} for _, m in routes), [x for x in routes if x[1] and not x[1] <= {"GET", "HEAD"}]
    assert not any("order" in p or "auto" in p or "maker" in p for p, _ in routes), routes
    c = TestClient(app)
    for m in ("post", "put", "delete", "patch"): assert getattr(c, m)("/api/state").status_code == 405
    assert c.get("/api/order/status").status_code == 404 and c.get("/api/orders").status_code == 404
    assert "access-control-allow-origin" not in {k.lower() for k in c.get("/api/state").headers}
    a = c.get("/api/state", headers={"x-forwarded-for": "9.9.9.1"}); b = c.get("/api/state", headers={"x-forwarded-for": "9.9.9.1"})
    assert a.status_code == 200 and b.headers.get("x-cache") == "hit"
    codes = [c.get("/static/logo.png", headers={"x-forwarded-for": "9.9.9.2"}).status_code for _ in range(120)]
    assert 429 in codes and codes[0] == 200
    import itm_guard, asyncio
    try: asyncio.run(app_itm.desk.get("https://example.com/x")); raise SystemExit("foreign host allowed")
    except RuntimeError: pass
    print("OK", sys.argv[2], len(routes), "routes")
""")


def _league(league):
    r = subprocess.run([sys.executable, "-c", LEAGUE_CHECK, str(ROOT / "desk"), league], capture_output=True, text=True)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr


def test_nba_process_is_read_only(): _league("nba")
def test_ncaab_process_is_read_only(): _league("ncaab")


def test_bucket_caps_rate():
    sys.path.insert(0, str(ROOT / "desk"))
    import asyncio, time, itm_guard
    b = itm_guard.Bucket(2.0, 2.0)
    async def run():
        t = time.monotonic()
        for _ in range(6): await b.acquire()
        return time.monotonic() - t
    assert asyncio.run(run()) >= 1.8
    assert itm_guard._klass("https://api.elections.kalshi.com/trade-api/v2/markets/X/orderbook") == "books"
    assert itm_guard._klass("https://evil.example.com/x") is None
