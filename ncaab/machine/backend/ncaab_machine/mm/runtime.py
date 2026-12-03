"""Serving helpers for the M5-M8 registry adapters: a cached read-only context (history + availability layer + feature store) and per-date fit caches.
A fit is keyed by (model, ET date, spec): it trains on games dated strictly before that date (PIT) and is reused by every game of the day."""
from __future__ import annotations

import json
from pathlib import Path

from .hist import History, db_path
from . import avail as AV, dataset as D

_CTX: dict = {}
_FITS: dict = {}
MACHINE = Path(__file__).resolve().parents[3]


def context(provider=None):
    db = Path(getattr(provider, "db", None) or db_path())
    st = db.stat()
    key = (str(db), st.st_mtime_ns, st.st_size)
    if _CTX.get("key") != key:
        h = History(db=db)
        layer = AV.AvailLayer(h)
        _CTX.clear(); _CTX.update({"key": key, "hist": h, "layer": layer, "store": D.Store(h, layer)})
        _FITS.clear()
    return _CTX["hist"], _CTX["layer"], _CTX["store"]


def cached_fit(key, builder):
    if key not in _FITS:
        _FITS[key] = builder()
    return _FITS[key]


def artifact(model_dir: str, name: str) -> dict:
    p = MACHINE / model_dir / "artifacts" / name
    if not p.exists():
        raise FileNotFoundError(f"{p} missing: run tools/v1/mm_eval.py then tools/v1/mm_artifacts.py (spec is frozen from the DEV selection)")
    return json.loads(p.read_text())


def game_dict(inputs) -> dict:
    return {"gid": inputs.gid, "date": inputs.date_et, "home": inputs.home, "away": inputs.away, "neutral": bool(inputs.neutral)}
