"""Coverage monitor: which tennis markets were discovered, are being ingested, have book / trade data, have gaps, were
missed, and what share of each market's lifetime is covered.

Sources (all read-only): the registry (what the collector SHOULD subscribe), ``health/collector.json`` (the Rust collector's
own heartbeat), ``health/tennis_agent.json`` (discovery + live-state poller), sealed tape segments' SEAL ``market_index`` (which
tickers produced frames, how many, and when), and ``match_ledger.parquet`` (per-match disposition and trusted-time coverage once
a match has been processed). ``audit_missed`` compares Kalshi's own settled-event lists with what was ever registered, so a
missed discovery is counted instead of silently shrinking the sample.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import tfx  # noqa: F401
import momento_archive.tape as T

from . import config as C
from . import ledger as LG
from .discovery import _append_jsonl, fmt_utc, parse_utc


def _read_json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def sealed_index(root: Path) -> dict:
    """ticker -> {n, first_wall_ns, last_wall_ns, segments} from the SEALs of sealed kalshi segments (no frame decoding of the
    book: only the final block of each segment is read through ``read_segment``)."""
    out: dict[str, dict] = {}
    for p in T.list_segments(root / "tape" / "kalshi"):
        try:
            seg = T.read_segment(p)
        except Exception:                                          # noqa: BLE001
            continue
        s = seg.seal
        if not s:
            continue
        w0, w1 = seg.header.created_wall_ns, (seg.records[-1].wall_ns if seg.records else seg.header.created_wall_ns)
        for tk, e in (s.get("market_index") or {}).items():
            o = out.setdefault(tk, {"n": 0, "first_wall_ns": w0, "last_wall_ns": w1, "segments": 0})
            o["n"] += e["n"]
            o["last_wall_ns"] = max(o["last_wall_ns"], w1)
            o["segments"] += 1
    return out


def snapshot(root: str | Path, study_dir: str | Path | None = None, now_ns: int | None = None) -> dict:
    root = Path(root)
    now = now_ns or time.time_ns()
    reg: dict[str, dict] = {}
    for f in sorted((root / "registry" / "games").glob("*.json")):
        d = _read_json(f)
        for g in (d or {}).get("games", []):
            reg[g["game_key"]] = g
    coll = _read_json(root / "health" / "collector.json") or {}
    agent = _read_json(root / "health" / "tennis_agent.json") or {}
    idx = sealed_index(root)
    desired_now = []
    for g in reg.values():
        a, b = parse_utc(g["subscribe_from_utc"]), parse_utc(g["subscribe_until_utc"])
        if a and b and a.timestamp() * 1e9 <= now <= b.timestamp() * 1e9 and g["state"] != "cancelled":
            desired_now.append(g["game_key"])
    with_frames = {g["game_key"] for g in reg.values() if any(t in idx for t in g["tickers"])}
    ledger = {}
    if study_dir:
        ledger = {r["match_id"]: r for r in LG.read_rows(Path(study_dir) / "match_ledger.parquet")}
    cov_vals = [min(r["coverage_a"], r["coverage_b"]) for r in ledger.values()
                if r.get("coverage_a") is not None and r.get("coverage_b") is not None]
    missed = []
    ap = root / "metadata" / "audit_missed.jsonl"
    if ap.exists():
        for l in ap.read_text().splitlines():
            if l.strip():
                missed += json.loads(l).get("missed", [])
    return {
        "now": fmt_utc(now), "registered_matches": len(reg), "desired_now": len(desired_now),
        "matches_with_sealed_frames": len(with_frames), "registered_without_frames_yet": len(reg) - len(with_frames),
        "collector": {k: coll.get(k) for k in ("ws_connected", "desired_markets", "subscribed_markets", "markets_healthy",
                                               "markets_degraded", "last_event_age_s", "drops_total", "disk_free_bytes")},
        "agent": {k: agent.get(k) for k in ("tracked", "active", "active_without_milestone", "last_discovery_age_s",
                                            "last_poll_ok_age_s", "exceptions", "phase_counts")},
        "ledger": {"matches": len(ledger), "median_book_coverage": (sorted(cov_vals)[len(cov_vals) // 2] if cov_vals else None),
                   "with_gaps": sum(1 for c in cov_vals if c < 1.0)},
        "missed_discovery": sorted(set(missed)), "n_missed_discovery": len(set(missed)),
        "healthy": bool(coll.get("ws_connected")) and (agent.get("last_poll_ok_age_s") is not None and agent["last_poll_ok_age_s"] < 120),
    }


def audit_missed(root: str | Path, client, now_ns_fn=time.time_ns, series=None, pages: int = 3) -> dict:
    """Events Kalshi lists as settled (last pages, newest first) that the study never registered = MARKET_DISCOVERY_MISSED."""
    root = Path(root)
    reg = set()
    for f in (root / "registry" / "games").glob("*.json"):
        d = _read_json(f) or {}
        reg |= {g["game_key"] for g in d.get("games", [])}
    # also anything ever observed in the append-only metadata
    mm = root / "metadata" / "matches.jsonl"
    if mm.exists():
        for l in mm.read_text().splitlines():
            if l.strip():
                try:
                    reg.add(json.loads(l)["spec"]["event_ticker"])
                except (ValueError, KeyError):
                    pass
    missed = []
    now = now_ns_fn()
    since = None
    if mm.exists():
        for l in mm.read_text().splitlines():
            if l.strip():
                try:
                    t = json.loads(l)["recorded_at_ns"]
                    since = t if since is None else min(since, t)
                except (ValueError, KeyError):
                    pass
    if since is None:
        since = now
    for s in (series or C.SERIES):
        try:
            events = client.settled_events(s, max_pages=pages)
        except Exception:                                          # noqa: BLE001
            continue
        for e in events:
            et = e.get("event_ticker")
            if not et or et in reg:
                continue
            # only an event that SETTLED after our collection began can have been missed (older ones predate the study);
            # settlement time, never the placeholder close_time (Kalshi lists tennis closes ~2 weeks out)
            ts = [parse_utc(m.get("settlement_ts") or m.get("updated_time")) for m in (e.get("markets") or [])]
            ts = [x for x in ts if x]
            if ts and max(x.timestamp() * 1e9 for x in ts) >= since:
                missed.append(et)
    rec = {"at": fmt_utc(now), "ev": "MARKET_DISCOVERY_MISSED_AUDIT", "missed": sorted(set(missed)), "n_registered": len(reg)}
    _append_jsonl(root / "metadata" / "audit_missed.jsonl", rec)
    return rec


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Tennis study coverage monitor (read-only).")
    ap.add_argument("--root", default=os.environ.get("MOMENTO_TENNIS_ROOT", str(Path.home() / "MomentoArchive" / "tennis-2026-27")))
    ap.add_argument("--study-dir", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--write", action="store_true", help="also write health/coverage.json")
    a = ap.parse_args(argv)
    snap = snapshot(a.root, a.study_dir)
    print(json.dumps(snap, indent=1, sort_keys=True, default=str))
    if a.write:
        p = Path(a.root) / "health" / "coverage.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(snap, sort_keys=True, default=str))
    return 0 if snap["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
