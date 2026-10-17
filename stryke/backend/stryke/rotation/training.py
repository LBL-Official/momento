"""Training, persistence and forecasting for the rotation model. Models are keyed `season_stype@train_before` and
stored immutably under MODELS/rotation/; `eligible(scope cutoff)` returns the newest model whose training date
precedes the cutoff (a model trained on later games is never served for an earlier cutoff)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
from collections import defaultdict

from .. import config
from ..availability import snapshot as SN
from ..availability import store as AS
from ..store import db
from . import features as RF
from . import model as RM

DIR = config.MODELS / "rotation"
_lock = threading.Lock()
_cache: dict[str, RM.RotationModel] = {}


def q2_segments_for(gids: list[str]) -> list[dict]:
    """Per game × team: Q2 segments (start, end, on-court set), fouls at the end of Q1, Q1-end margin, role ranks
    (prior mpg rank within the team at the time — approximated by season-to-date mpg of PRIOR games via snapshot rows
    is expensive; here rank by Q1 minutes within the game, which is cutoff-eligible at Q2 12:00)."""
    out = []
    if not gids:
        return out
    ph = ",".join("?" * len(gids))
    segs = db.q(f"SELECT gid, start_s, end_s, home_lineup, away_lineup FROM segments WHERE gid IN ({ph}) AND period = 2 ORDER BY gid, start_s", gids)
    fouls = db.q(f"SELECT gid, pid, count(*) n FROM events WHERE gid IN ({ph}) AND period = 1 AND action_type = 'foul' AND pid IS NOT NULL GROUP BY 1, 2", gids)
    q1min = db.q(f"""SELECT gid, pid, sum(d) m FROM (SELECT s.gid, UNNEST(string_split(s.home_lineup || '-' || s.away_lineup, '-')) AS pid_s, (s.end_s - s.start_s) AS d FROM segments s WHERE s.gid IN ({ph}) AND s.period = 1) t
                     CROSS JOIN LATERAL (SELECT TRY_CAST(pid_s AS BIGINT) AS pid) c WHERE pid IS NOT NULL GROUP BY 1, 2""", gids)
    scores = db.q(f"SELECT gid, arg_max(score_home, elapsed_s) sh, arg_max(score_away, elapsed_s) sa FROM events WHERE gid IN ({ph}) AND period = 1 AND score_home IS NOT NULL GROUP BY 1", gids)
    games = {r["gid"]: r for r in db.q(f"SELECT gid, home, away FROM games WHERE gid IN ({ph})", gids)}
    F = defaultdict(dict); M = defaultdict(dict); S = {r["gid"]: (r["sh"] or 0) - (r["sa"] or 0) for r in scores}
    for r in fouls:
        F[r["gid"]][int(r["pid"])] = r["n"]
    for r in q1min:
        M[r["gid"]][int(r["pid"])] = r["m"]
    by = defaultdict(lambda: {"home": [], "away": []})
    for s in segs:
        for side in ("home", "away"):
            on = {int(p) for p in (s[f"{side}_lineup"] or "").split("-") if p}
            if on:
                by[s["gid"]][side].append((s["start_s"], s["end_s"], on))
    for gid, sides in by.items():
        g = games.get(gid)
        if not g:
            continue
        for side in ("home", "away"):
            team_pids = {p for _, _, on in sides[side] for p in on}
            ranked = sorted(team_pids, key=lambda p: -M[gid].get(p, 0))
            out.append({"gid": gid, "team": g[side], "segs": sides[side], "fouls": F[gid], "margin": S.get(gid, 0) * (1 if side == "home" else -1), "rank": {p: i + 1 for i, p in enumerate(ranked)}})
    return out


def key_of(season: str, stype: str, before: str | None) -> str:
    return f"{season}_{stype}@{before or 'all'}"


def train(season: str, stype: str = "regular", before_date: str | None = None, limit: int | None = None, progress=None) -> dict:
    rows, meta = RF.training_rows(season, stype, before_date, limit, progress)
    if len(rows) < 200:
        return {"unsupported": True, "reason": f"only {len(rows)} training rows", **meta}
    gids = sorted({r["gid"] for r in rows})
    segs = q2_segments_for(gids)
    m = RM.RotationModel()
    m.fit(rows, segs, train_through=before_date)
    key = key_of(season, stype, before_date)
    mid = f"{key.replace('@', '_at_')}-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{hashlib.sha1(json.dumps(m.meta, sort_keys=True, default=str).encode()).hexdigest()[:8]}"
    d = m.to_dict(); d["meta"].update(model_id=mid, key=key, season=season, stype=stype, train_before=before_date, feature_version=RF.FEATURE_VERSION, fitted_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **meta)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"{mid}.json").write_text(json.dumps(d))
    reg = registry(); reg[key] = mid; (DIR / "registry.json").write_text(json.dumps(reg, indent=1))
    with _lock:
        _cache[mid] = m
    return d["meta"]


def registry() -> dict:
    p = DIR / "registry.json"
    return json.loads(p.read_text()) if p.exists() else {}


def load(model_id: str) -> RM.RotationModel | None:
    with _lock:
        if model_id in _cache:
            return _cache[model_id]
    p = DIR / f"{model_id}.json"
    if not p.exists():
        return None
    m = RM.RotationModel.from_dict(json.loads(p.read_text()))
    with _lock:
        _cache[model_id] = m
    return m


def eligible(season: str, stype: str, cutoff: dt.datetime) -> tuple[str | None, RM.RotationModel | None]:
    """Newest model for the season whose train_before date is <= the cutoff date (its games all ended before the
    training date, hence before the cutoff). Full-season models (before=None) are never eligible for a dated cutoff.
    Early in a season, with no in-season model yet, the previous season's newest dated model is used (its training date
    is necessarily before the cutoff) and the forecast says so through model_id."""
    def cands_for(s: str):
        out = []
        for key, mid in registry().items():
            ks, rest = key.split("_", 1)
            if ks != s or not rest.startswith(stype + "@"):
                continue
            before = rest.split("@", 1)[1]
            if before != "all" and dt.date.fromisoformat(before) <= cutoff.date():
                out.append((before, mid))
        return out
    cands = cands_for(season)
    if not cands:
        y = int(season[:4])
        cands = cands_for(f"{y - 1}-{str(y)[-2:]}")
    if not cands:
        return None, None
    before, mid = max(cands)
    return mid, load(mid)


def opener_mix_for(season: str) -> dict | None:
    """Model weight of the Q1-rule opener mixture for `season`, estimated on the PREVIOUS season's held-out games
    (readiness.rotation_openers). None (pure model) when no estimate exists."""
    p = DIR / "opener_mix.json"
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text()).get(season)
    except ValueError:
        return None
    return {"w": d["w"], "source": f"estimated on {d['estimated_on']} held-out games (n={d['n']})"} if d else None


def forecast_game(gid: str, cutoff: dt.datetime | None = None, model_id: str | None = None, oracle: bool = False, persist: bool = True, include_baselines: bool = True) -> dict:
    snap = SN.build(gid, "q1_end", cutoff=cutoff, oracle=oracle, persist=persist and not oracle)
    if snap.get("unsupported"):
        return snap
    cut = dt.datetime.fromisoformat(snap["cutoff"])
    mid, m = (model_id, load(model_id)) if model_id else eligible(snap["season"], snap["stype"], cut)
    rows = RF.rows_from_snapshot(snap)
    out = {"gid": gid, "cutoff": snap["cutoff"], "cutoff_kind": "q1_end", "tier": snap["tier"], "mode": snap["mode"], "limitations": list(snap["limitations"]), "snapshot_id": snap["snapshot_id"], "teams": {}, "model_id": mid, "feature_version": RF.FEATURE_VERSION}
    if m is None:
        out["unsupported"] = True; out["reason"] = f"no rotation model trained before {cut.date()} for {snap['season']} {snap['stype']} (train one: POST /api/rotation/train)"
    for team in (snap["home"], snap["away"]):
        trows = [r for r in rows if r["team"] == team]
        if not trows:
            continue
        entry = {"candidates": len(trows), "groups": {g: len(v) for g, v in snap["players"][team].items()}}
        if m is not None:
            entry["forecast"] = m.forecast(trows, opener_mix=opener_mix_for(snap["season"]))
            entry["forecast"]["train_through"] = m.meta.get("train_before"); entry["forecast"]["model_id"] = mid
        if include_baselines:
            entry["baselines"] = {"last10": RM.baseline_last10(trows), "q1_rule": RM.baseline_q1rule(trows)}
        out["teams"][team] = entry
    if m is not None and persist and not oracle:
        fid = hashlib.sha1(json.dumps({"gid": gid, "cutoff": snap["cutoff"], "mid": mid}, sort_keys=True).encode()).hexdigest()[:16]
        try:
            AS.delete_where("rotation_forecasts_asof", "forecast_id = ?", [fid])
            AS.insert_rows("rotation_forecasts_asof", [{"forecast_id": fid, "gid": gid, "team": None, "cutoff": cut, "cutoff_kind": "q1_end", "tier": snap["tier"], "mode": snap["mode"], "model_version": RM.MODEL_VERSION, "feature_version": RF.FEATURE_VERSION,
                                                        "train_through": m.meta.get("train_before"), "payload": json.dumps({t: v.get("forecast") for t, v in out["teams"].items()}, default=str), "snapshot_id": snap["snapshot_id"], "created_at": AS.now(),
                                                        "fingerprint": hashlib.sha1(json.dumps({t: v.get("forecast") for t, v in out["teams"].items()}, sort_keys=True, default=str).encode()).hexdigest()[:16]}])
            out["forecast_id"] = fid
        except Exception as e:  # noqa: BLE001
            out["persist_error"] = f"{type(e).__name__}: {e}"
    out["snapshot"] = snap
    return out
