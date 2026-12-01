"""momento-pace-public: the hosted variant is READ-ONLY: no order code, no secret, no write endpoint, bounded upstream traffic."""
import re, subprocess, sys, tarfile
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FORBIDDEN = [r"orders", r"send_order", r"kalshi_common", r"(~|/|\")\.kalshi", r"/api/order", r"X-Ticket-Token", r"autobot", r"ticket", r"pinnacle", r"KALSHI_API_KEY", r"PRIVATE KEY",
             r"Path\.home\(\)", r"expanduser", r"MomentoArchive", r"/api/auto"]
POS_FORBIDDEN = [r"(?i)managing", r"MANAGING POSITION", r"(?i)position card", r"manualInventory", r"mn_pos", r"mn_dmode", r"mn_m\b", r"\bheld\b", r"basisC", r"basis_c", r"entry_basis", r"(?i)entry basis",
                 r"avg ¢", r"no_held", r"/api/orders", r"\.position\b", r"[\"']position[\"']", r"\bORD\b", r"\bacct\b", r"(?i)account", r"(?i)mytrades", r"(?i)portfolio", r"hqty", r"(?i)fills? (and|&) cancels"]
BANNED_FILES = ["orders.py", "autobot.py", "exits.py", "lots.py", "autoreport.py", "pin.py", "scalp.py", "halfbot.py", "kalshi_common.py", "web/ticket.js", "auto_params.json"]
FORBIDDEN = FORBIDDEN + POS_FORBIDDEN                                                    # no position / account / holdings feature in a public build


def _texts(base: Path):
    for p in base.rglob("*"):
        if p.is_file() and p.suffix in {".py", ".js", ".html", ".sh", ".txt", ".conf", ".service"} and "tests" not in p.parts and "deploy" not in p.parts and "__pycache__" not in p.parts and "dist" not in p.parts:
            yield p, p.read_text(errors="ignore")


def test_package_has_no_order_code_or_secret():
    for p, t in _texts(ROOT):
        if p.name in ("test_public.py",) or p.parts[-2:] in (("tools", "derive.py"), ("tools", "strip_positions.py")): continue
        for pat in FORBIDDEN:
            assert not re.search(pat, t, re.I if pat.islower() else 0), (p.relative_to(ROOT), pat)
    for f in BANNED_FILES:
        assert not (ROOT / f).exists(), f


def test_tarball_has_no_order_code_or_secret(tmp_path):
    subprocess.run(["bash", str(ROOT / "tools/package.sh")], check=True, capture_output=True)
    names = []
    with tarfile.open(ROOT / "dist/momento-pace-public.tar.gz") as tf:
        for m in tf.getmembers():
            names.append(m.name)
            if m.isfile() and m.name.rsplit(".", 1)[-1] in {"py", "js", "html", "txt"}:
                t = tf.extractfile(m).read().decode(errors="ignore")
                for pat in FORBIDDEN:
                    assert not re.search(pat, t, re.I if pat.islower() else 0), (m.name, pat)
    assert not any(n.split("/")[-1] in BANNED_FILES for n in names)
    assert "server.py" in names and "guard.py" in names and "hist/games.json" in names


@pytest.fixture(scope="module")
def app():
    pytest.importorskip("fastapi"); pytest.importorskip("httpx")
    import app_public
    return app_public.app


def test_every_route_is_a_get(app):
    for r in app.routes:
        methods = getattr(r, "methods", None)
        if methods: assert methods <= {"GET", "HEAD"}, (r.path, methods)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any("order" in p or "auto" in p for p in paths), paths


def test_write_methods_and_unknown_routes_are_refused(app):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    for m in ("post", "put", "delete", "patch"):
        assert getattr(c, m)("/api/state").status_code == 405
    assert c.get("/api/order/status").status_code == 404 and c.get("/api/auto").status_code == 404
    assert "access-control-allow-origin" not in {k.lower() for k in c.get("/api/validation").headers}      # no CORS


def test_cache_coalesces_and_rate_limit_applies(app):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    a = c.get("/api/validation", headers={"x-forwarded-for": "9.9.9.1"}); b = c.get("/api/validation", headers={"x-forwarded-for": "9.9.9.1"})
    assert a.status_code == 200 and b.headers.get("x-cache") == "hit"
    codes = [c.get("/static/logo.png", headers={"x-forwarded-for": "9.9.9.2"}).status_code for _ in range(120)]
    assert 429 in codes and codes[0] == 200                                                               # per-IP limit
    assert c.get("/static/logo.png", headers={"x-forwarded-for": "9.9.9.3"}).status_code == 200         # another viewer is unaffected


def test_only_kalshi_public_and_espn_are_reachable(app):
    import asyncio, server
    with pytest.raises(RuntimeError):
        asyncio.run(server.get("https://example.com/x"))
    src = (ROOT / "server.py").read_text()
    assert set(re.findall(r'https://([a-z.]+)/', src)) <= {"api.elections.kalshi.com", "site.api.espn.com", "www.w3.org"}


def test_upstream_bucket_caps_rate():
    import asyncio, time, guard
    b = guard.Bucket(2.0, 2.0)
    async def run():
        t = time.monotonic()
        for _ in range(6): await b.acquire()
        return time.monotonic() - t
    assert asyncio.run(run()) >= 1.8                                                                       # 6 requests at 2/s with a burst of 2: about 2 s
