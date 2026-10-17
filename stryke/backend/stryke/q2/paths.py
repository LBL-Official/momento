"""Q2 scoring-path research dataset (mandate section 10). For every eligible final game the complete, ordered Q2
event sequence is materialised with the state before and after each event, the on-court fives, the possession,
the time since the preceding event, the feed wallclock and a reconstruction-quality flag; plus one summary row per
game (Q1-ending score, Q2 and halftime scores, counts, invariant checks).

These rows are FUTURE LABELS relative to the Q2 12:00 cutoff: they live in label tables that predictive code never
reads (store.q_labels needs an EvaluationAccess token). Nothing here is bucketed: the full event order is preserved so
a path that falls eight and recovers stays distinct from a monotone path ending at the same score."""
from __future__ import annotations

import datetime as dt

from ..store import db
from . import store as QS

DATASET_VERSION = "q2-paths-1.0.1"   # 1.0.1: Q1-ending score = last Q1 event in (elapsed, order) — ESPN logs several end-of-Q1 events at the same elapsed second
Q2_START, Q2_END = 720.0, 1440.0

_EVENTS_SQL = """
WITH ev AS (
  SELECT e.gid, e.action_number, e.order_number, e.clock_s, e.elapsed_s, e.team, e.pid, e.action_type, e.sub_type, e.descriptor, e.shot_result,
         e.score_home, e.score_away, e.possession, e.home_lineup, e.away_lineup, e.seg_idx, e.poss_idx, e.time_actual,
         row_number() OVER (PARTITION BY e.gid ORDER BY e.elapsed_s, e.order_number, e.action_number) AS seq
  FROM events e WHERE e.gid IN (SELECT gid FROM _gids) AND e.period = 2),
q1 AS (
  SELECT gid, arg_max(score_home, row(elapsed_s, order_number, action_number)) AS sh, arg_max(score_away, row(elapsed_s, order_number, action_number)) AS sa
  FROM events WHERE gid IN (SELECT gid FROM _gids) AND period = 1 AND score_home IS NOT NULL GROUP BY 1),
f AS (
  SELECT ev.*, coalesce(ev.score_home, last_value(ev.score_home IGNORE NULLS) OVER w, q1.sh, 0) AS sh_after,
         coalesce(ev.score_away, last_value(ev.score_away IGNORE NULLS) OVER w, q1.sa, 0) AS sa_after,
         lag(ev.elapsed_s) OVER w AS prev_t,
         lag(ev.home_lineup) OVER w AS prev_hl, lag(ev.away_lineup) OVER w AS prev_al
  FROM ev LEFT JOIN q1 USING (gid)
  WINDOW w AS (PARTITION BY ev.gid ORDER BY ev.seq ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
g AS (
  SELECT f.*, lag(sh_after) OVER (PARTITION BY gid ORDER BY seq) AS sh_before0, lag(sa_after) OVER (PARTITION BY gid ORDER BY seq) AS sa_before0 FROM f)
SELECT g.gid, g.seq, g.action_number, g.order_number, g.clock_s, g.elapsed_s - 720.0 AS elapsed_q2_s,
       CASE WHEN g.prev_t IS NULL THEN 0.0 ELSE g.elapsed_s - g.prev_t END AS dt_prev_s,
       g.team, g.pid, g.action_type, g.sub_type, g.descriptor, g.shot_result,
       coalesce(g.sh_before0, q1.sh, 0) AS score_home_before, coalesce(g.sa_before0, q1.sa, 0) AS score_away_before,
       g.sh_after AS score_home_after, g.sa_after AS score_away_after, g.sh_after - g.sa_after AS margin_after,
       g.possession, g.home_lineup, g.away_lineup,
       length(g.home_lineup) - length(replace(g.home_lineup, '-', '')) + CASE WHEN g.home_lineup = '' OR g.home_lineup IS NULL THEN 0 ELSE 1 END AS home_n,
       length(g.away_lineup) - length(replace(g.away_lineup, '-', '')) + CASE WHEN g.away_lineup = '' OR g.away_lineup IS NULL THEN 0 ELSE 1 END AS away_n,
       g.seg_idx, g.poss_idx, g.action_type = 'substitution' AS is_sub,
       (g.prev_hl IS NOT NULL AND (g.prev_hl <> g.home_lineup OR g.prev_al <> g.away_lineup)) AS lineup_changed, g.time_actual
FROM g LEFT JOIN q1 USING (gid) ORDER BY g.gid, g.seq
"""


def eligible_gids(seasons: list[str] | None = None, stypes: tuple[str, ...] = ("regular", "playoffs", "playin", "cup")) -> list[str]:
    w, p = ["g.final", f"g.stype IN ({','.join('?' * len(stypes))})"], list(stypes)
    if seasons:
        w.append(f"g.season IN ({','.join('?' * len(seasons))})"); p += seasons
    return [r["gid"] for r in db.q(f"SELECT gid FROM games g WHERE {' AND '.join(w)} ORDER BY date, gid", p)]


def _summary_rows(gids: list[str], ev_rows: list[dict]) -> list[dict]:
    import pyarrow as pa
    by: dict[str, list[dict]] = {}
    for r in ev_rows:
        by.setdefault(r["gid"], []).append(r)
    meta = {r["gid"]: r for r in db.q(f"SELECT gid, season, stype, date, home, away, source_pbp, engine_version FROM games WHERE gid IN (SELECT UNNEST(?::VARCHAR[]))", [gids])}
    box = {}
    for r in db.q("SELECT gid, team, q_pts FROM team_game WHERE gid IN (SELECT UNNEST(?::VARCHAR[]))", [gids]):
        box.setdefault(r["gid"], {})[r["team"]] = r["q_pts"]
    segs = {}
    for r in db.q("SELECT gid, count(*) n, sum(CASE WHEN (home_n <> 5 OR away_n <> 5) AND end_s > start_s THEN 1 ELSE 0 END) bad FROM segments WHERE period = 2 AND gid IN (SELECT UNNEST(?::VARCHAR[])) GROUP BY 1", [gids]):
        segs[r["gid"]] = r
    out = []
    now = QS.now()
    for gid in gids:
        rows = by.get(gid, [])
        m = meta.get(gid)
        if not m:
            continue
        if not rows:
            out.append({"gid": gid, "season": m["season"], "stype": m["stype"], "date": m["date"], "home": m["home"], "away": m["away"], "n_events": 0, "quality": "no_q2_events", "source_pbp": m["source_pbp"], "engine_version": m["engine_version"], "dataset_version": DATASET_VERSION, "built_at": now})
            continue
        q1h, q1a = rows[0]["score_home_before"], rows[0]["score_away_before"]
        hh, ha = rows[-1]["score_home_after"], rows[-1]["score_away_after"]
        mono = all(rows[i]["clock_s"] >= rows[i + 1]["clock_s"] - 1e-9 for i in range(len(rows) - 1))
        steps_ok = True
        for i in range(len(rows)):
            dh = rows[i]["score_home_after"] - rows[i]["score_home_before"]; da = rows[i]["score_away_after"] - rows[i]["score_away_before"]
            if dh < 0 or da < 0 or dh > 4 or da > 4 or (dh > 0 and da > 0):
                steps_ok = False
                break
        q2h, q2a = hh - q1h, ha - q1a
        bq = box.get(gid, {})
        def _q2_box(team):
            try:
                return int(str(bq.get(team) or "").split(",")[1])
            except (IndexError, ValueError):
                return None
        bh, ba = _q2_box(m["home"]), _q2_box(m["away"])
        vs_box = None if (bh is None or ba is None) else abs(q2h - bh) + abs(q2a - ba)
        ph = len({r["poss_idx"] for r in rows if r["poss_idx"] is not None and r["possession"] == m["home"]})
        pa_ = len({r["poss_idx"] for r in rows if r["poss_idx"] is not None and r["possession"] == m["away"]})
        sg = segs.get(gid, {"n": 0, "bad": 0})
        problems = []
        if not mono:
            problems.append("clock_not_monotonic")
        if not steps_ok:
            problems.append("invalid_score_step")
        if sg["bad"]:
            problems.append("non5_segment")
        if vs_box not in (None, 0):
            problems.append("q2_points_vs_box")
        if rows[-1]["clock_s"] > 1.0 and rows[-1]["action_type"] != "period":
            problems.append("q2_end_not_observed")
        quality = "ok" if not problems else ",".join(problems)
        out.append({"gid": gid, "season": m["season"], "stype": m["stype"], "date": m["date"], "home": m["home"], "away": m["away"], "q1_home": q1h, "q1_away": q1a, "q2_home": q2h, "q2_away": q2a, "half_home": hh, "half_away": ha,
                    "n_events": len(rows), "n_subs": sum(1 for r in rows if r["is_sub"]), "n_poss_home": ph, "n_poss_away": pa_, "n_segments": sg["n"], "non5_segments": sg["bad"], "clock_monotonic": mono, "score_steps_valid": steps_ok,
                    "q2_pts_vs_box": vs_box, "quality": quality, "source_pbp": m["source_pbp"], "engine_version": m["engine_version"], "dataset_version": DATASET_VERSION, "built_at": now})
    return out


def build(gids: list[str] | None = None, seasons: list[str] | None = None, batch: int = 400, progress=None) -> dict:
    """Materialise q2_path_events + q2_path_summary for the games (default: every eligible final game). Idempotent per
    game (rows replaced). Returns counts."""
    import pyarrow as pa
    QS.ensure()
    gids = gids or eligible_gids(seasons)
    done = 0; n_ev = 0; bad = 0
    c = db.connect()
    for i in range(0, len(gids), batch):
        chunk = gids[i:i + batch]
        with db._lock:
            c.register("_gids", pa.table({"gid": pa.array(chunk, pa.string())}))
            cur = c.execute(_EVENTS_SQL)
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            c.unregister("_gids")
        for r in rows:
            r["quality"] = "ok" if (r["home_n"] == 5 and r["away_n"] == 5) else "non5_lineup"
            r["dataset_version"] = DATASET_VERSION
        summ = _summary_rows(chunk, rows)
        with db._lock:
            c.execute("BEGIN")
            try:
                c.register("_gids", pa.table({"gid": pa.array(chunk, pa.string())}))
                c.execute("DELETE FROM q2_path_events WHERE gid IN (SELECT gid FROM _gids)")
                c.execute("DELETE FROM q2_path_summary WHERE gid IN (SELECT gid FROM _gids)")
                if rows:
                    ecols = [n for n, _ in QS.TABLES["q2_path_events"]]
                    tbl = pa.table({n: [r.get(n) for r in rows] for n in ecols})
                    c.register("_ev", tbl)
                    c.execute(f"INSERT INTO q2_path_events ({', '.join(ecols)}) SELECT {', '.join(ecols)} FROM _ev")
                    c.unregister("_ev")
                if summ:
                    scols = [n for n, _ in QS.TABLES["q2_path_summary"]]
                    c.executemany(f"INSERT INTO q2_path_summary ({', '.join(scols)}) VALUES ({', '.join('?' * len(scols))})", [[s.get(n) for n in scols] for s in summ])
                c.unregister("_gids")
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
        done += len(chunk); n_ev += len(rows); bad += sum(1 for s in summ if s["quality"] != "ok")
        if progress:
            progress(f"q2 paths {done}/{len(gids)} games, {n_ev} events")
    return {"games": done, "events": n_ev, "games_with_problems": bad, "dataset_version": DATASET_VERSION}


def game_path(access: QS.EvaluationAccess, gid: str) -> dict:
    """Full Q2 path of one game (evaluation access required)."""
    ev = QS.q_labels(access, "SELECT * FROM q2_path_events WHERE gid = ? ORDER BY seq", [gid])
    s = QS.q_labels(access, "SELECT * FROM q2_path_summary WHERE gid = ?", [gid])
    return {"gid": gid, "summary": s[0] if s else None, "events": ev, "dataset_version": DATASET_VERSION, "access_reason": access.reason}


def coverage() -> list[dict]:
    """Per season/competition dataset coverage (counts only: no path content leaves the label tables here)."""
    QS.ensure()
    return db.q("""SELECT season, stype, count(*) games, sum(CASE WHEN quality = 'ok' THEN 1 ELSE 0 END) ok, sum(n_events) events, sum(n_subs) subs,
                          sum(CASE WHEN quality LIKE '%non5%' THEN 1 ELSE 0 END) non5, sum(CASE WHEN quality LIKE '%score%' THEN 1 ELSE 0 END) score_issues,
                          sum(CASE WHEN quality LIKE '%clock%' THEN 1 ELSE 0 END) clock_issues, sum(CASE WHEN quality LIKE '%box%' THEN 1 ELSE 0 END) box_mismatch,
                          max(dataset_version) dataset_version
                   FROM q2_path_summary GROUP BY 1, 2 ORDER BY 1, 2""")
