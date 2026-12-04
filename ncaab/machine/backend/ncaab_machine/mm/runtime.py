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


def load_model_module(m: str):
    """Import ncaab/machine/<m>/model.py by path (same package naming as registry.discover), for cross-model team-level derivations."""
    import importlib, importlib.util, sys
    name = f"ncaab_ext_{m}"
    if name not in sys.modules:
        d = MACHINE / m
        spec = importlib.util.spec_from_file_location(name, d / "__init__.py", submodule_search_locations=[str(d)])
        pm = importlib.util.module_from_spec(spec); sys.modules[name] = pm; spec.loader.exec_module(pm)
    return importlib.import_module(f"{name}.model")


def m5_team_level(hist, date: str, g: dict):
    """-> (spec, M5 Fit as of `date`, dict of team-level total / pace for the live contract). Shared per-date cache with M5 itself."""
    m5 = load_model_module("m5")
    d = artifact("m5", "spec.json"); d.pop("selection", None)
    spec = m5.Spec(**d)
    fit = cached_fit(("M5", date, spec.fingerprint()), lambda: m5.Fit(hist.before(date), date, spec))
    mm_, mv, tm, tv = fit.contrast(g["home"], g["away"], g["neutral"])
    import math
    return spec, fit, {"total_mean": float(tm), "total_sd": math.sqrt(max(tv, 0.0) + spec.sigma_t ** 2), "margin_base": float(mm_)}


def live_fields(hist, inputs_date: str, g: dict) -> dict:
    """Derived total / pace (and the document stub the live contract reads) for a model that has no total / pace of its own."""
    from . import derive as DV
    pace, pinfo = DV.expected_pace(hist, g["home"], g["away"], inputs_date)
    try:
        spec, fit, tl = m5_team_level(hist, inputs_date, g)
    except Exception as e:  # noqa: BLE001  (no M5 fit possible: say so, no total)
        return {"spec": None, "pace": pace, "pace_info": pinfo, "total": None, "reason": f"M5 team-level total unavailable: {str(e)[:80]}"}
    return {"spec": spec, "pace": pace, "pace_info": pinfo, "total": tl, "reason": None}


def pace_document(pace: float, info: dict) -> dict:
    return {"provenance": {"pace_estimate": {"target_team_possessions_per_regulation": float(pace), "basis": info.get("basis", "league_fallback"), "flags": info.get("flags", [])}}}
