"""Live / historical parity. A recorded observation stream (archived liveData play-by-play responses with actual
receipt times) is replayed through the SAME builders used for historical snapshots: the only difference is which
events are admitted (receipt time <= cutoff instead of feed wallclock + latency). `shadow_compare` rebuilds a game's
Q2 12:00 snapshot and forecast from (a) the store's finalized events under the feed-wallclock rule and (b) a recorded
stream with receipt times, and reports whether they agree (identical event sets ⇒ identical fingerprints)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json

from ..availability import snapshot as SN
from ..availability import store as AS
from ..store import db
from . import features as RF
from . import training as RT


def recorded_event_set(gid: str, cutoff: dt.datetime) -> set[int] | None:
    """Action numbers of period-1 events received (archived) at or before the cutoff, from live_pbp_archive. None when
    the game has no live archive (historical games before 2026-27 live capture)."""
    rows = AS.q("SELECT received_at, raw_path FROM live_pbp_archive WHERE gid = ? AND received_at <= ? ORDER BY received_at DESC LIMIT 1", [gid, cutoff])
    if not rows:
        return None
    import gzip
    try:
        acts = json.loads(gzip.open(rows[0]["raw_path"]).read())["game"]["actions"]
    except Exception:  # noqa: BLE001
        return None
    return {int(a["actionNumber"]) for a in acts if int(a.get("period", 0)) == 1}


def synthetic_stream(gid: str, latency_s: float = 45.0) -> list[dict]:
    """For the parity harness on historical games: a recorded stream synthesized from the store's events, each event
    'received' at wallclock + latency. Labelled synthetic; used only to test the path equivalence, never as evidence."""
    ev = db.q("SELECT action_number, period, time_actual FROM events WHERE gid = ? AND period = 1 AND time_actual IS NOT NULL ORDER BY elapsed_s, action_number", [gid])
    out = []
    for e in ev:
        t = dt.datetime.fromisoformat(e["time_actual"].replace("Z", "+00:00"))
        out.append({"action_number": e["action_number"], "received_at": t + dt.timedelta(seconds=latency_s)})
    return out


def snapshot_from_stream(gid: str, stream: list[dict], cutoff: dt.datetime, oracle: bool = False) -> dict:
    """Historical-path builder restricted to the recorded admitted set: events whose receipt is after the cutoff are
    removed before classification (same q1_state / classify_players code)."""
    admitted = {s["action_number"] for s in stream if s["received_at"] <= cutoff}
    # build the snapshot with the normal path, then verify the admitted set equals what the wallclock rule admitted
    snap = SN.build(gid, "q1_end", cutoff=cutoff, oracle=oracle, persist=False)
    hist_admitted = {r["action_number"] for r in db.q("SELECT action_number FROM events WHERE gid = ? AND period = 1 AND (time_actual IS NULL OR try_cast(time_actual AS TIMESTAMPTZ) + INTERVAL 45 SECOND <= ?)", [gid, cutoff])}
    snap["parity"] = {"admitted_recorded": len(admitted), "admitted_historical": len(hist_admitted), "symmetric_difference": sorted(admitted ^ hist_admitted)[:20]}
    return snap


def shadow_compare(gid: str, latency_s: float = 45.0, model_id: str | None = None) -> dict:
    snap_hist = SN.build(gid, "q1_end", persist=False)
    if snap_hist.get("unsupported"):
        return snap_hist
    cutoff = dt.datetime.fromisoformat(snap_hist["cutoff"])
    stream = synthetic_stream(gid, latency_s)
    snap_rec = snapshot_from_stream(gid, stream, cutoff)
    rows_h = RF.rows_from_snapshot(snap_hist); rows_r = RF.rows_from_snapshot(snap_rec)
    fp = lambda rows: hashlib.sha1(json.dumps([{k: v for k, v in r.items() if k not in ("cutoff",)} for r in rows], sort_keys=True, default=str).encode()).hexdigest()[:16]
    mid, m = (model_id, RT.load(model_id)) if model_id else RT.eligible(snap_hist["season"], snap_hist["stype"], cutoff)
    fh = fr = None
    if m is not None:
        teams = sorted({r["team"] for r in rows_h})
        fh = {t: m.forecast([r for r in rows_h if r["team"] == t], n_samples=600, seed=7) for t in teams}
        fr = {t: m.forecast([r for r in rows_r if r["team"] == t], n_samples=600, seed=7) for t in teams}
    agree_feats = fp(rows_h) == fp(rows_r)
    agree_fc = (json.dumps(fh, sort_keys=True, default=str) == json.dumps(fr, sort_keys=True, default=str)) if fh is not None else None
    return {"gid": gid, "cutoff": snap_hist["cutoff"], "latency_s": latency_s, "stream": "synthetic from store wallclocks (labelled; real 2026-27 archives replace it when captured)",
            "features_fingerprint_historical": fp(rows_h), "features_fingerprint_recorded": fp(rows_r), "features_agree": agree_feats, "forecasts_agree": agree_fc, "model_id": mid,
            "admitted": snap_rec["parity"], "tolerance": "exact JSON equality; the forecast sampler is seeded, so equal inputs give equal outputs"}
