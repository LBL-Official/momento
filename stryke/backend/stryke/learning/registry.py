"""Immutable versioned inference bundles and the champion registry.

Layout (under MODELS):
    bundles/<bundle_id>/{usage,selection,make,possession,defense,baselines,meta}.json   immutable once written
    published.json                      {key: bundle_id} atomic pointer (tmp + rename) — what the app and Machine serve
    registry.json                       per key: champion, history of events (trained / promoted / rejected / rolled_back)
bundle_id = "<season>_<stype>-<fitted_at compact>-<8-char hash of meta>"
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import threading
from pathlib import Path

from .. import config

_lock = threading.RLock()


def bundles_dir() -> Path:
    return config.MODELS / "bundles"


def _published_path() -> Path:
    return config.MODELS / "published.json"


def _registry_path() -> Path:
    return config.MODELS / "registry.json"


def _read(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def _atomic_write(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(p)


def bundle_id_for(meta: dict) -> str:
    h = hashlib.sha1(json.dumps({k: meta.get(k) for k in ("key", "fitted_at", "n_shots", "n_poss", "prior_strength", "serve_levels", "hp")}, sort_keys=True, default=str).encode()).hexdigest()[:8]
    stamp = (meta.get("fitted_at") or "")[:19].replace("-", "").replace(":", "").replace("T", "-")
    return f"{meta['key'].replace('@', '_at_')}-{stamp}-{h}"


def store_bundle(src_dir: Path, meta: dict) -> str:
    """Copy a freshly fitted bundle directory into the immutable store; returns its bundle_id."""
    bid = bundle_id_for(meta)
    dst = bundles_dir() / bid
    with _lock:
        if dst.exists():
            return bid
        dst.mkdir(parents=True)
        for f in src_dir.glob("*.json"):
            shutil.copy2(f, dst / f.name)
        m = dict(meta)
        m["bundle_id"] = bid
        m["immutable"] = True
        _atomic_write(dst / "meta.json", m)
    return bid


def bundle_dir(bid: str) -> Path | None:
    d = bundles_dir() / bid
    return d if (d / "meta.json").exists() else None


def list_bundles(key: str | None = None) -> list[dict]:
    out = []
    if bundles_dir().exists():
        for d in sorted(bundles_dir().iterdir()):
            m = _read(d / "meta.json", None)
            if m and (key is None or m.get("key") == key):
                out.append({k: m.get(k) for k in ("bundle_id", "key", "season", "stype", "fitted_at", "train_through", "calibration_train_through", "model_version", "engine_version", "n_shots", "n_poss", "serve_levels", "prior_strength", "hp", "seconds", "lineage")})
    return out


def published() -> dict:
    return _read(_published_path(), {})


def published_for(key: str) -> str | None:
    return published().get(key)


def publish(key: str, bid: str, reason: str, evaluation: dict | None = None, actor: str = "supervisor") -> dict:
    """Atomically point `key` at bundle `bid`; records the previous champion for rollback."""
    with _lock:
        pub = published()
        prev = pub.get(key)
        pub[key] = bid
        _atomic_write(_published_path(), pub)
        ev = {"at": _now(), "event": "promoted", "key": key, "bundle_id": bid, "previous": prev, "reason": reason, "evaluation": evaluation, "actor": actor}
        _append(key, ev)
        reg = _read(_registry_path(), {})
        reg.setdefault(key, {})["champion"] = bid
        reg[key]["previous"] = prev
        reg[key]["promoted_at"] = ev["at"]
        _atomic_write(_registry_path(), reg)
        return ev


def reject(key: str, bid: str, reason: str, evaluation: dict | None = None) -> dict:
    ev = {"at": _now(), "event": "rejected", "key": key, "bundle_id": bid, "reason": reason, "evaluation": evaluation, "actor": "supervisor"}
    _append(key, ev)
    return ev


def rollback(key: str, reason: str, to: str | None = None, actor: str = "supervisor") -> dict | None:
    with _lock:
        reg = _read(_registry_path(), {})
        cur = reg.get(key, {})
        target = to or cur.get("previous")
        if not target or bundle_dir(target) is None:
            return None
        pub = published()
        prev = pub.get(key)
        pub[key] = target
        _atomic_write(_published_path(), pub)
        reg.setdefault(key, {})["champion"] = target
        reg[key]["previous"] = prev
        reg[key]["rolled_back_at"] = _now()
        _atomic_write(_registry_path(), reg)
        ev = {"at": _now(), "event": "rolled_back", "key": key, "bundle_id": target, "previous": prev, "reason": reason, "actor": actor}
        _append(key, ev)
        return ev


def record(key: str, event: str, **kw) -> dict:
    ev = {"at": _now(), "event": event, "key": key, **kw}
    _append(key, ev)
    return ev


def history(key: str | None = None, limit: int = 200) -> list[dict]:
    p = config.MODELS / "registry_events.jsonl"
    out = []
    if p.exists():
        for line in p.read_text().splitlines()[-5000:]:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if key is None or ev.get("key") == key:
                out.append(ev)
    return out[-limit:]


def registry() -> dict:
    return _read(_registry_path(), {})


def _append(key: str, ev: dict) -> None:
    p = config.MODELS / "registry_events.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps(ev, default=str) + "\n")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
