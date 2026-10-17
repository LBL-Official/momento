"""Tests run against a temporary data dir (never the production store). Real-game tests use the sibling raw archive
when present and are skipped otherwise."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.mkdtemp(prefix="stryke-test-")
os.environ["STRYKE_DATA"] = _tmp

from stryke import config  # noqa: E402

config.DATA = Path(_tmp)
config.RAW = config.DATA / "raw"
config.IMG = config.DATA / "img"
config.DB_PATH = config.DATA / "stryke.duckdb"
config.STATE = config.DATA / "state"
config.MODELS = config.DATA / "models"
config.SCHEDULE = config.DATA / "schedule_v2.json"
config.ensure_dirs()

REAL_GIDS = ["0022500500", "0022500001", "0022500002"]


@pytest.fixture(scope="module", autouse=True)
def _isolated_module_store(request):
    """Every test module gets its own data directory (store, models, state), so modules that ingest many games or
    fit bundles cannot change what another module observes (the earlier shared session store made the 3-game
    assertions and the "no models fitted -> 404" check order-dependent)."""
    from stryke.store import db
    sub = Path(_tmp) / request.module.__name__.replace(".", "_")
    config.DATA = sub
    config.RAW = sub / "raw"
    config.IMG = sub / "img"
    config.DB_PATH = sub / "stryke.duckdb"
    config.STATE = sub / "state"
    config.MODELS = sub / "models"
    config.SCHEDULE = sub / "schedule_v2.json"
    config.ensure_dirs()
    with db._lock:
        if db._conn is not None:
            try:
                db._conn.close()
            except Exception:  # noqa: BLE001
                pass
        db._conn, db._path = None, None
    try:
        from stryke.models import service
        with service._lock:
            service._loaded.clear()
    except Exception:  # noqa: BLE001
        pass
    # additive table modules remember that they created their tables; a fresh per-module store needs them again
    import sys as _sys
    for name in ("stryke.availability.store", "stryke.q2.store", "stryke.features.store"):
        m = _sys.modules.get(name)
        if m is not None and hasattr(m, "_ready"):
            m._ready = False
    yield


def have_real(gid: str) -> bool:
    from stryke.ingest import raw
    return raw.find_raw(gid, "pbp") is not None and raw.find_raw(gid, "box") is not None


@pytest.fixture(scope="session")
def real_game():
    from stryke.ingest import raw
    gid = REAL_GIDS[0]
    if not have_real(gid):
        pytest.skip("sibling raw archive not present")
    box, acts, _ = raw.load_game(gid, fetch=False)
    return gid, box, acts


@pytest.fixture(scope="module")
def store_with_games():
    """Temp DuckDB with three real games ingested."""
    from stryke.ingest import raw
    from stryke.reconstruct import game as recon
    from stryke.store import db
    if not all(have_real(g) for g in REAL_GIDS):
        pytest.skip("sibling raw archive not present")
    results = []
    for gid in REAL_GIDS:
        box, acts, prov = raw.load_game(gid, fetch=False)
        r = recon.build(gid, acts, box)
        r["provenance"] = prov
        results.append(r)
    db.upsert_results(results)
    return db
