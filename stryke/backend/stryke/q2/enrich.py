"""Full-population enrichment of the Q2 12:00 feature frame with the rotation (rot_*) and advanced-model (adv_*)
families that benchmarks M6 / M7 need (pre-MACHINE mandate section 12: M6/M7 must be evaluated on the whole
historical population, not only on acceptance games).

Per game, from cutoff-eligible inputs only: the Q2 12:00 KnowledgeSnapshot, the newest rotation model trained before
the cutoff (rotation.training.eligible), a reduced-sample rotation forecast (seeded; 400 opener draws, 150 hazard
paths), and conditional-bundle inference for both predicted opening fives under the newest bundle eligible at the
cutoff (models.machine.infer with the cutoff enforced). Output rows go to a JSONL file; `load()` merges them into
q2_features payloads inside the API process (single writer). Workers can run as separate read-only processes over a
copy of the store (`python -m stryke.q2.enrich worker ...`) so the heavy compute survives API restarts.

rot_*:  rot_exp_scoring_rate   Σ_i E[Q2 min_i] × (season-to-date points per minute of i, games before the date)
        rot_opener_strength    12 × mean pts/min of the most likely opening five
        rot_open_entropy       entropy of the opening-five distribution (nats)
        rot_foul_trouble       # players with ≥3 Q1 fouls and P(enter) > 0.3
        rot_bench_share        expected Q2 minutes of players not on court at the buzzer / 60
        rot_top_open_p         probability of the most likely opening five
        rot_remaining_mass     opening-five probability mass outside the listed top fives
adv_*:  adv_xppp_openers       bundle xPPP of the predicted opening five vs the opponent's predicted five
        adv_usage_entropy      normalised entropy of P(shooter) over the five
        adv_xsv_openers        Σ_i P(use_i) Σ_z P(z|i)·xpts(i,z)
        adv_tov_rate_openers   bundle P(terminal = turnover)
        adv_oreb_rate          mean over the five of Σ_z P(z|i)·P(oreb | miss, z)
        adv_ft_rate_openers    bundle P(terminal = ft_trip)"""
from __future__ import annotations

import datetime as dt
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ENRICH_VERSION = "q2-enrich-1.1.0"   # 1.1.0: fitted group-C eligibility (snapshot-1.1.0), retrained rotation models, validated Q1-rule opener mixture


def _pts_per_min(season: str, date, pids: list[int]) -> dict[int, float]:
    from ..store import db
    if not pids:
        return {}
    rows = db.q("""SELECT pg.pid, sum(pg.pts) pts, sum(pg.min) m FROM player_game pg JOIN games g USING (gid)
                   WHERE g.season = ? AND g.final AND g.date < ? AND pg.pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1""", [season, date, pids])
    return {int(r["pid"]): (float(r["pts"] or 0) / float(r["m"])) if r["m"] else 0.0 for r in rows}


def game(gid: str) -> list[dict]:
    from ..availability import snapshot as SN
    from ..metrics.scope import Scope
    from ..models import machine
    from ..rotation import features as RF
    from ..rotation import training as RT
    from . import transitions as QT
    snap = SN.build(gid, "q1_end", persist=False)
    if snap.get("unsupported"):
        return [{"gid": gid, "unsupported": True, "reason": snap.get("reason")}]
    cut = dt.datetime.fromisoformat(snap["cutoff"])
    mid, m = RT.eligible(snap["season"], snap["stype"], cut)
    rows = RF.rows_from_snapshot(snap)
    date = dt.date.fromisoformat(snap["date"])
    out = {}
    fcs = {}
    for team in (snap["home"], snap["away"]):
        trows = [r for r in rows if r["team"] == team]
        feat = {}
        if m is not None and trows:
            f = m.forecast(trows, n_samples=400, seed=3, n_paths=150, opener_mix=RT.opener_mix_for(snap["season"]))
            fcs[team] = f
            rates = _pts_per_min(snap["season"], date, [p["pid"] for p in f["players"]])
            top = f["q2_opening_lineups"][0] if f["q2_opening_lineups"] else None
            feat.update(rot_exp_scoring_rate=sum(p["expected_q2_minutes"] * rates.get(p["pid"], 0.35) for p in f["players"]),
                        rot_opener_strength=(sum(rates.get(p, 0.35) for p in top["pids"]) * 12.0 / 5) if top else None, rot_open_entropy=f["opening_entropy_nats"],
                        rot_foul_trouble=float(sum(1 for p in f["players"] if p["fouls"] >= 3 and p["p_enter_q2"] > 0.3)),
                        rot_bench_share=sum(p["expected_q2_minutes"] for p in f["players"] if not p["on_court_q1_end"]) / 60.0, rot_top_open_p=top["p"] if top else None, rot_remaining_mass=f.get("remaining_probability_mass"))
        out[team] = feat
    bundle_id = None; bundle_tt = None; bundle_reason = None
    h5 = (fcs.get(snap["home"], {}).get("q2_opening_lineups") or [{}])[0].get("pids"); a5 = (fcs.get(snap["away"], {}).get("q2_opening_lineups") or [{}])[0].get("pids")
    if h5 and a5 and len(h5) == 5 and len(a5) == 5:
        sd = (snap["q1"]["score"]["home"] or 0) - (snap["q1"]["score"]["away"] or 0)
        try:
            res = machine.infer(Scope(season=snap["season"], stype=snap["stype"]), [{"id": "home_offence", "off": h5, "def": a5, "period": 2, "clock_rem": 720.0, "score_diff": sd},
                                                                                    {"id": "away_offence", "off": a5, "def": h5, "period": 2, "clock_rem": 720.0, "score_diff": -sd}], cutoff=cut.isoformat(), mode="reconstructed_intragame")
            if res and not res.get("unsupported"):
                bundle_id, bundle_tt = res["bundle_id"], res["train_through"]
                for r_ in res["results"]:
                    st = QT._typed_state(r_)
                    team = snap["home"] if r_["id"] == "home_offence" else snap["away"]
                    pl = st["players"]; ps = [p["p_use"] for p in pl if p.get("p_use")]
                    out[team].update(adv_xppp_openers=st.get("xppp"), adv_usage_entropy=(-sum(p * math.log(p) for p in ps if p > 0) / math.log(5)) if ps else None,
                                     adv_xsv_openers=sum(p["p_use"] * sum(z["p_zone"] * (z["xpts"] or 0) for z in p["zones"].values() if z.get("p_zone") is not None) for p in pl if p.get("p_use")),
                                     adv_tov_rate_openers=(st["terminal_outcome"]["p"] or {}).get("turnover"), adv_ft_rate_openers=(st["terminal_outcome"]["p"] or {}).get("ft_trip"),
                                     adv_oreb_rate=float(np.mean([sum(z["p_zone"] * (z["p_oreb_if_miss"] or 0) for z in p["zones"].values() if z.get("p_zone") is not None) for p in pl])) if pl else None)
            else:
                bundle_reason = (res or {}).get("reason", "no bundle")
        except machine.CutoffViolation as e:
            bundle_reason = f"cutoff violation: {e}"
    else:
        bundle_reason = "no predicted opening fives (no eligible rotation model)"
    res_rows = []
    for team in (snap["home"], snap["away"]):
        feat = {k: v for k, v in out[team].items() if not k.startswith("opp_")}
        res_rows.append({"gid": gid, "team": team, "features": {k: (round(float(v), 6) if isinstance(v, (int, float)) and v is not None else v) for k, v in feat.items()}, "cutoff": snap["cutoff"], "tier": snap["tier"],
                         "rotation_model_id": mid, "rotation_train_before": (m.meta.get("train_before") if m else None), "bundle_id": bundle_id, "bundle_train_through": bundle_tt, "bundle_reason": bundle_reason, "version": ENRICH_VERSION})
    return res_rows


def worker(out_path: str, seasons: list[str], shard: int = 0, n_shards: int = 1, db_path: str | None = None) -> None:
    """Read-only worker: process eligible final games of the seasons (gid hash % n_shards == shard), append JSONL."""
    import duckdb
    from .. import config
    from ..store import db
    from ..availability import store as AS
    from . import store as QS
    if db_path:
        config.DB_PATH = Path(db_path)
    db._conn = duckdb.connect(str(config.DB_PATH), read_only=True); db._path = config.DB_PATH
    AS._ready = True; QS._ready = True
    done = set()
    p = Path(out_path)
    if p.exists():
        for line in p.read_text().splitlines():
            try:
                done.add(json.loads(line)["gid"])
            except ValueError:
                pass
    gids = [r["gid"] for r in db.q("""SELECT g.gid FROM games g LEFT JOIN game_quality q USING (gid) WHERE g.final AND g.stype IN ('regular','playoffs','playin','cup') AND g.season IN (SELECT UNNEST(?::VARCHAR[]))
                                      AND coalesce(q.eligible_reconstructed, TRUE) ORDER BY g.date, g.gid""", [seasons])]
    gids = [g for i, g in enumerate(gids) if i % n_shards == shard and g not in done]
    t0 = time.time()
    with p.open("a") as fh:
        for i, gid in enumerate(gids):
            try:
                rows = game(gid)
            except Exception as e:  # noqa: BLE001
                rows = [{"gid": gid, "error": f"{type(e).__name__}: {e}"}]
            for r in rows:
                fh.write(json.dumps(r, default=str) + "\n")
            fh.flush()
            if i % 100 == 0:
                print(f"shard {shard}: {i + 1}/{len(gids)} {time.time() - t0:.0f}s", flush=True)
    print(f"shard {shard} DONE {len(gids)} games {time.time() - t0:.0f}s", flush=True)


def load(paths: list[str]) -> dict:
    """Merge worker output into q2_features (API process). Returns counts."""
    from ..store import db
    from . import features as QF
    from . import store as QS
    QS.ensure()
    rows = {}
    for p in paths:
        for line in Path(p).read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("team"):
                rows[(r["gid"], r["team"])] = r
    cur = {(r["gid"], r["team"]): r["payload"] for r in db.q("SELECT gid, team, payload FROM q2_features")}
    upd = []
    for k, r in rows.items():
        if k not in cur:
            continue
        pl = json.loads(cur[k])
        pl["features"] = {kk: vv for kk, vv in pl["features"].items() if not (kk.startswith("rot_") or kk.startswith("adv_"))}
        pl["features"].update({kk: vv for kk, vv in r["features"].items() if vv is not None})
        pl["enrichment"] = {kk: r.get(kk) for kk in ("version", "rotation_model_id", "rotation_train_before", "bundle_id", "bundle_train_through", "bundle_reason", "cutoff", "tier")}
        upd.append((QS.dumps(pl), k[0], k[1]))
    with db._lock:
        c = db.connect()
        c.execute("BEGIN")
        try:
            c.executemany("UPDATE q2_features SET payload = ? WHERE gid = ? AND team = ?", upd)
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    return {"rows_in_files": len(rows), "updated": len(upd), "with_rot": sum(1 for r in rows.values() if any(k.startswith("rot_") and v is not None for k, v in r["features"].items())),
            "with_adv": sum(1 for r in rows.values() if any(k.startswith("adv_") and v is not None for k, v in r["features"].items())), "version": ENRICH_VERSION}


if __name__ == "__main__":
    # python -m stryke.q2.enrich worker OUT.jsonl 2018-19,2019-20 SHARD N_SHARDS DB_PATH
    if sys.argv[1] == "worker":
        worker(sys.argv[2], sys.argv[3].split(","), int(sys.argv[4]), int(sys.argv[5]), sys.argv[6] if len(sys.argv) > 6 else None)
