"""Quarantine-contamination repair evidence (pre-MACHINE mandate section 4). Before features-1.1.0 the feature engine
filtered games by Scope only, so games failing mandatory reconstruction invariants still entered player features.
This module measures, on sample players per season, the feature values computed with the research override
(quality='none', the pre-repair behaviour) and with the feature-specific eligibility now enforced, and reports the
numerical impact per feature (mean / max absolute and relative change, games excluded). It also reports, for every
registered cutoff bundle, the share of its training games that the audit now quarantines (bundles fitted before the
repair are not silently re-labelled: future fits exclude them, existing ones carry the measured share)."""
from __future__ import annotations

import dataclasses
import datetime as dt
import json

import numpy as np

from .. import config
from ..metrics.scope import Scope
from ..store import db

OUT = config.STATE / "readiness"
KEYS = {  # feature -> (path into the payload, label)
    "css": ("css", "shrunk"), "oei": ("oei", ("rate_per_off_min", "fga")), "xsv": ("xsv", "xpts_per_fga_quality"), "csmr": ("csmr", "per_fga_shrunk"), "sss": ("sss", "surplus_per_fga"),
    "fgi": ("fgi", "trips_per_off_min"), "orrp": ("orrp", "player_oreb_per_reboundable_miss_on"), "tacr": ("tacr", "tacr_per_100_poss"), "sdd_n_fga": ("sdd", "n"), "ore": ("ore", "team_weighted_entropy_fga"), "orrp_team": ("orrp", "orrp_live_shrunk"),
}


def _get(payload: dict, path) -> float | None:
    b = payload.get(path[0])
    if not isinstance(b, dict) or b.get("unsupported"):
        return None
    k = path[1]
    v = b.get(k[0], {}).get(k[1]) if isinstance(k, tuple) else b.get(k)
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _players(season: str, n: int) -> list[int]:
    """Players with the most minutes in quarantined games of the season (where contamination can matter), then by total minutes."""
    rows = db.q("""SELECT pg.pid, sum(CASE WHEN q.quarantined THEN pg.min ELSE 0 END) qmin, sum(pg.min) m FROM player_game pg JOIN games g USING (gid) LEFT JOIN game_quality q USING (gid)
                   WHERE g.season = ? AND g.stype = 'regular' AND g.final AND pg.pid < 9000000000 GROUP BY 1 HAVING m >= 800 ORDER BY qmin DESC, m DESC LIMIT ?""", [season, n])
    return [int(r["pid"]) for r in rows]


def run(seasons: list[str], per_season: int = 8, persist: bool = True, progress=None) -> dict:
    from ..features import service as FS
    out = {"version": "contamination-1.0.0", "seasons": {}, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    for s in seasons:
        base = Scope(season=s, stype="regular")
        rows = []
        for pid in _players(s, per_season):
            if progress:
                progress(f"{s}: player {pid}")
            before = FS.compute(pid, dataclasses.replace(base, quality="none"), use_cache=False, persist=False)
            after = FS.compute(pid, base, use_cache=False, persist=False)
            gq = db.q("""SELECT count(DISTINCT pg.gid) n, sum(CASE WHEN q.quarantined THEN 1 ELSE 0 END) nq FROM player_game pg JOIN games g USING (gid) LEFT JOIN game_quality q USING (gid)
                         WHERE g.season = ? AND g.stype = 'regular' AND g.final AND pg.pid = ? AND pg.min > 0""", [s, pid])[0]
            rec = {"pid": pid, "games": gq["n"], "quarantined_games": int(gq["nq"] or 0), "poss_before": (before.get("exposure_all") or {}).get("team_poss"), "poss_after": (after.get("exposure_all") or {}).get("team_poss"), "features": {}}
            for name, path in KEYS.items():
                b, a = _get(before, path), _get(after, path)
                rec["features"][name] = {"before": b, "after": a, "abs_change": (abs(a - b) if (a is not None and b is not None) else None), "rel_change": (abs(a - b) / abs(b) if (a is not None and b not in (None, 0)) else None)}
            rows.append(rec)
        agg = {}
        for name in KEYS:
            ab = [r["features"][name]["abs_change"] for r in rows if r["features"][name]["abs_change"] is not None]
            rel = [r["features"][name]["rel_change"] for r in rows if r["features"][name]["rel_change"] is not None]
            agg[name] = {"n": len(ab), "mean_abs_change": float(np.mean(ab)) if ab else None, "max_abs_change": float(np.max(ab)) if ab else None, "mean_rel_change": float(np.mean(rel)) if rel else None, "max_rel_change": float(np.max(rel)) if rel else None}
        out["seasons"][s] = {"players": rows, "aggregate": agg, "quarantined_share_of_games": db.q("SELECT avg(CASE WHEN quarantined THEN 1.0 ELSE 0 END) r FROM game_quality WHERE season = ? AND stype = 'regular'", [s])[0]["r"]}
    out["bundles"] = bundle_exposure()
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "contamination.json").write_text(json.dumps(out, indent=1, default=str))
    return out


def bundle_exposure() -> list[dict]:
    """For each registered bundle: training games in its lineage window and the share now quarantined."""
    from ..learning import registry as REG
    out = []
    for b in REG.list_bundles():
        lin = b.get("lineage") or {}
        g = lin.get("games") or {}
        if not g.get("first_date") or not g.get("last_date"):
            continue
        r = db.q("""SELECT count(*) n, sum(CASE WHEN q.quarantined THEN 1 ELSE 0 END) nq FROM games gg LEFT JOIN game_quality q USING (gid)
                    WHERE gg.season = ? AND gg.stype = ? AND gg.final AND gg.date >= ? AND gg.date <= ?""", [b["season"], b["stype"], dt.date.fromisoformat(str(g["first_date"])[:10]), dt.date.fromisoformat(str(g["last_date"])[:10])])[0]
        out.append({"bundle_id": b["bundle_id"], "season": b["season"], "stype": b["stype"], "train_through": b.get("train_through"), "training_games": r["n"], "quarantined_training_games": int(r["nq"] or 0),
                    "quarantined_share": (int(r["nq"] or 0) / r["n"]) if r["n"] else None})
    return out


def latest() -> dict | None:
    p = OUT / "contamination.json"
    return json.loads(p.read_text()) if p.exists() else None
