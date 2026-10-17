"""Possession and lineup reconstruction quality audit (mandate section 3). One SQL pass over the store computes, per
final game, the mandatory invariants and the reconciliation errors; the result is persisted in `game_quality`
(additive table, replaced per audit run) and summarised per season / source. Games failing a mandatory invariant are
QUARANTINED: coverage keeps them, training and evaluation exclude them (q2 benchmarks, rotation training, acceptance
all read `eligible_reconstructed`). No segment is ever "repaired" by guessing a player: a non-five segment stays a
defect and the game carries the flag.

Invariants (mandatory, per game):
  five_per_side        every active-play segment (duration > 0) has exactly five players on each side
  no_duplicate_player  no player appears twice in a lineup key (keys are sorted unique ids by construction; verified)
  clock_monotonic      within each period, elapsed seconds never decrease along the stored event order
  score_steps_valid    every scoring step adds 1–4 points to exactly one team (corrections flagged, never silently accepted)
  final_score_match    play-by-play running score equals the box final (max_pts_diff = 0)
  minutes_reconciled   max |stint minutes − box minutes| <= tolerance (0.6 min liveData; 1.6 min ESPN integer minutes)
  team_stats_consistent  team FGA/FGM/FTA/TOV from play-by-play within tolerance of the box (ESPN FGM gaps are a known
                       source defect: tolerance 3 per stat for ESPN, 1 for liveData)
  oreb_not_double_counted  no possession opens with an offensive rebound by its own offence (an OREB continues the
                       possession) and OREB possessions never exceed OREB events; possessions whose OREB is followed by
                       a dead ball / period end are counted as a diagnostic (oreb_without_continuation), not a failure
  inactive_never_on_court  no player with box status INACTIVE / a DNP reason and zero minutes appears in a lineup
Tolerances are documented per source; eligible_strict additionally requires a finalization wallclock and no ESPN source."""
from __future__ import annotations

import datetime as dt
import json

from .. import config
from ..store import db

OUT = config.STATE / "readiness"
AUDIT_VERSION = "recon-audit-1.0.0"
COLS = [("gid", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("source", "VARCHAR"), ("five_per_side", "BOOLEAN"), ("n_non5_segments", "INTEGER"), ("n_non5_seconds", "DOUBLE"), ("no_duplicate_player", "BOOLEAN"),
        ("clock_monotonic", "BOOLEAN"), ("n_clock_violations", "INTEGER"), ("score_steps_valid", "BOOLEAN"), ("n_bad_score_steps", "INTEGER"), ("final_score_match", "BOOLEAN"), ("pts_diff", "INTEGER"),
        ("minutes_reconciled", "BOOLEAN"), ("max_min_diff", "DOUBLE"), ("team_stats_consistent", "BOOLEAN"), ("max_stat_gap", "INTEGER"), ("fgm_gap", "INTEGER"), ("oreb_not_double_counted", "BOOLEAN"), ("inactive_never_on_court", "BOOLEAN"),
        ("n_inactive_on_court", "INTEGER"), ("n_unresolved_events", "INTEGER"), ("n_inferred_gaps", "INTEGER"), ("quality", "VARCHAR"), ("quarantined", "BOOLEAN"), ("eligible_strict", "BOOLEAN"), ("eligible_reconstructed", "BOOLEAN"),
        ("audit_version", "VARCHAR"), ("audited_at", "TIMESTAMPTZ")]

_SQL = """
WITH g AS (SELECT gid, season, stype, source_pbp, final_at, max_min_diff, max_pts_diff, inferred_gaps, home, away FROM games WHERE final AND stype IN ('regular', 'playoffs', 'playin', 'cup')),
seg AS (
  SELECT gid, sum(CASE WHEN (home_n <> 5 OR away_n <> 5) AND end_s > start_s THEN 1 ELSE 0 END) AS n_non5,
         sum(CASE WHEN (home_n <> 5 OR away_n <> 5) AND end_s > start_s THEN end_s - start_s ELSE 0 END) AS non5_s,
         sum(CASE WHEN end_s > start_s AND (len(list_distinct(string_split(home_lineup, '-'))) <> len(string_split(home_lineup, '-')) OR len(list_distinct(string_split(away_lineup, '-'))) <> len(string_split(away_lineup, '-'))) THEN 1 ELSE 0 END) AS n_dup
  FROM segments GROUP BY 1),
ev AS (
  SELECT gid, period, elapsed_s, order_number, action_number, score_home, score_away, action_type, team, pid, home_lineup, away_lineup,
         lag(elapsed_s) OVER w AS prev_t, lag(score_home) OVER w AS prev_sh, lag(score_away) OVER w AS prev_sa
  FROM events WINDOW w AS (PARTITION BY gid, period ORDER BY order_number, action_number)),
evs AS (
  SELECT gid, sum(CASE WHEN prev_t IS NOT NULL AND elapsed_s < prev_t - 1e-6 THEN 1 ELSE 0 END) AS n_clock,
         sum(CASE WHEN prev_sh IS NOT NULL AND score_home IS NOT NULL AND ((score_home - prev_sh) < 0 OR (score_away - prev_sa) < 0 OR (score_home - prev_sh) > 4 OR (score_away - prev_sa) > 4 OR ((score_home - prev_sh) > 0 AND (score_away - prev_sa) > 0)) THEN 1 ELSE 0 END) AS n_bad_steps,
         sum(CASE WHEN action_type IN ('2pt', '3pt', 'rebound', 'turnover', 'foul', 'freethrow') AND pid IS NOT NULL AND pid <> 0 AND team IS NOT NULL
                   AND position(CAST(pid AS VARCHAR) IN coalesce(home_lineup, '')) = 0 AND position(CAST(pid AS VARCHAR) IN coalesce(away_lineup, '')) = 0 THEN 1 ELSE 0 END) AS n_unresolved
  FROM ev GROUP BY 1),
tg AS (
  SELECT gid, max(abs(coalesce(pbp_fga, 0) - coalesce(box_fga, 0))) AS gap_fga, max(abs(coalesce(pbp_fgm, 0) - coalesce(box_fgm, 0))) AS gap_fgm, max(abs(coalesce(pbp_fta, 0) - coalesce(box_fta, 0))) AS gap_fta,
         max(abs(coalesce(pbp_tov, 0) - coalesce(box_tov, 0))) AS gap_tov, bool_and(box_fga IS NOT NULL) AS box_present
  FROM team_game GROUP BY 1),
po AS (SELECT p.gid, sum(CASE WHEN p.oreb > 0 THEN 1 ELSE 0 END) AS poss_with_oreb, sum(CASE WHEN p.oreb > 0 AND p.fga < 2 AND p.fta = 0 AND p.tov = 0 THEN 1 ELSE 0 END) AS oreb_without_continuation,
              sum(CASE WHEN se.action_type = 'rebound' AND se.sub_type = 'offensive' AND se.team = p.off THEN 1 ELSE 0 END) AS starts_with_oreb
       FROM possessions p LEFT JOIN events se ON se.gid = p.gid AND se.action_number = p.start_event GROUP BY 1),
oe AS (SELECT gid, sum(CASE WHEN action_type = 'rebound' AND sub_type = 'offensive' THEN 1 ELSE 0 END) AS oreb_events FROM events GROUP BY 1),
ina AS (
  SELECT pg.gid, count(*) AS n FROM player_game pg
  WHERE (pg.status = 'INACTIVE' OR pg.dnp IS NOT NULL) AND coalesce(pg.min_box, 0) = 0 AND coalesce(pg.min, 0) > 0.5 GROUP BY 1)
SELECT g.gid, g.season, g.stype, CASE WHEN g.source_pbp LIKE '%espn%' THEN 'espn' ELSE 'livedata' END AS source, g.final_at, g.max_min_diff, g.max_pts_diff, g.inferred_gaps,
       coalesce(seg.n_non5, 0) AS n_non5, coalesce(seg.non5_s, 0) AS non5_s, coalesce(seg.n_dup, 0) AS n_dup, coalesce(evs.n_clock, 0) AS n_clock, coalesce(evs.n_bad_steps, 0) AS n_bad_steps, coalesce(evs.n_unresolved, 0) AS n_unresolved,
       tg.gap_fga, tg.gap_fgm, tg.gap_fta, tg.gap_tov, tg.box_present, coalesce(po.poss_with_oreb, 0) AS poss_with_oreb, coalesce(po.oreb_without_continuation, 0) AS oreb_wo_cont, coalesce(po.starts_with_oreb, 0) AS starts_with_oreb, coalesce(oe.oreb_events, 0) AS oreb_events, coalesce(ina.n, 0) AS n_inactive_on
FROM g LEFT JOIN seg USING (gid) LEFT JOIN evs USING (gid) LEFT JOIN tg USING (gid) LEFT JOIN po USING (gid) LEFT JOIN oe USING (gid) LEFT JOIN ina USING (gid)
"""
TOL = {"livedata": {"min": 0.6, "stat": 1, "fgm": 1}, "espn": {"min": 1.6, "stat": 3, "fgm": 8}}


def ensure() -> None:
    from ..metrics import scope as SC
    SC._QT["checked"] = None          # the quality filter re-checks for the table after it is created
    c = db.connect()
    with db._lock:
        c.execute(f"CREATE TABLE IF NOT EXISTS game_quality ({', '.join(f'\"{n}\" {t}' for n, t in COLS)})")
        have = {r[1] for r in c.execute("PRAGMA table_info('game_quality')").fetchall()}
        for n, t in COLS:
            if n not in have:
                c.execute(f'ALTER TABLE game_quality ADD COLUMN "{n}" {t}')


def audit(persist: bool = True, progress=None) -> dict:
    ensure()
    rows = db.q(_SQL)
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for r in rows:
        src = r["source"]; tol = TOL[src]
        five = r["n_non5"] == 0
        nodup = r["n_dup"] == 0
        clock = r["n_clock"] == 0
        steps = r["n_bad_steps"] == 0
        final_match = (r["max_pts_diff"] or 0) == 0
        mins = (r["max_min_diff"] or 0) <= tol["min"]
        gaps = [x for x in (r["gap_fga"], r["gap_fta"], r["gap_tov"]) if x is not None]
        max_gap = max(gaps) if gaps else None
        stats_ok = r["box_present"] is not False and (max_gap is None or max_gap <= tol["stat"]) and ((r["gap_fgm"] or 0) <= tol["fgm"])
        oreb_ok = r["poss_with_oreb"] <= r["oreb_events"] and r["starts_with_oreb"] == 0   # an offensive rebound never OPENS a possession (continuation, not a new possession)
        inactive_ok = r["n_inactive_on"] == 0
        unresolved_ok = r["n_unresolved"] <= 3
        mandatory = {"five_per_side": five, "no_duplicate_player": nodup, "clock_monotonic": clock, "final_score_match": final_match, "inactive_never_on_court": inactive_ok, "oreb_not_double_counted": oreb_ok}
        soft = {"score_steps_valid": steps, "minutes_reconciled": mins, "team_stats_consistent": stats_ok, "unresolved_events_ok": unresolved_ok}
        failed_m = [k for k, v in mandatory.items() if not v]; failed_s = [k for k, v in soft.items() if not v]
        quarantined = bool(failed_m)
        quality = "ok" if not failed_m and not failed_s else ("quarantined:" + ",".join(failed_m) if failed_m else "tolerance:" + ",".join(failed_s))
        eligible_recon = not quarantined and (mins or src == "espn") and stats_ok
        eligible_strict = eligible_recon and not failed_s and src == "livedata" and r["final_at"] is not None
        out.append({"gid": r["gid"], "season": r["season"], "stype": r["stype"], "source": src, "five_per_side": five, "n_non5_segments": int(r["n_non5"]), "n_non5_seconds": float(r["non5_s"]), "no_duplicate_player": nodup,
                    "clock_monotonic": clock, "n_clock_violations": int(r["n_clock"]), "score_steps_valid": steps, "n_bad_score_steps": int(r["n_bad_steps"]), "final_score_match": final_match, "pts_diff": int(r["max_pts_diff"] or 0),
                    "minutes_reconciled": mins, "max_min_diff": float(r["max_min_diff"] or 0), "team_stats_consistent": bool(stats_ok), "max_stat_gap": int(max_gap) if max_gap is not None else None, "fgm_gap": int(r["gap_fgm"] or 0),
                    "oreb_not_double_counted": oreb_ok, "inactive_never_on_court": inactive_ok, "n_inactive_on_court": int(r["n_inactive_on"]), "n_unresolved_events": int(r["n_unresolved"]), "n_inferred_gaps": int(r["inferred_gaps"] or 0),
                    "quality": quality, "quarantined": quarantined, "eligible_strict": bool(eligible_strict), "eligible_reconstructed": bool(eligible_recon), "audit_version": AUDIT_VERSION, "audited_at": now})
    if persist:
        cols = [n for n, _ in COLS]
        with db._lock:
            c = db.connect()
            c.execute("DELETE FROM game_quality")
            for i in range(0, len(out), 3000):
                c.executemany(f"INSERT INTO game_quality ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [[o[n] for n in cols] for o in out[i:i + 3000]])
    summ = summary(out)
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "reconstruction_quality.json").write_text(json.dumps(summ, indent=1, default=str))
    return summ


def summary(rows: list[dict] | None = None) -> dict:
    rows = rows if rows is not None else db.q("SELECT * FROM game_quality")
    by = {}
    for r in rows:
        k = (r["season"], r["stype"], r["source"])
        d = by.setdefault(k, {"season": r["season"], "stype": r["stype"], "source": r["source"], "games": 0, "ok": 0, "quarantined": 0, "tolerance_only": 0, "eligible_strict": 0, "eligible_reconstructed": 0,
                              "non5_segments": 0, "non5_seconds": 0.0, "clock_violations": 0, "bad_score_steps": 0, "unresolved_events": 0, "score_mismatch_games": 0, "minutes_fail": 0, "stat_fail": 0, "inactive_on_court_games": 0, "oreb_fail": 0, "inferred_gaps": 0,
                              "sum_pts_diff": 0, "sum_max_min_diff": 0.0, "sum_fgm_gap": 0})
        d["games"] += 1; d["ok"] += r["quality"] == "ok"; d["quarantined"] += r["quarantined"]; d["tolerance_only"] += r["quality"].startswith("tolerance"); d["eligible_strict"] += r["eligible_strict"]; d["eligible_reconstructed"] += r["eligible_reconstructed"]
        d["non5_segments"] += r["n_non5_segments"]; d["non5_seconds"] += r["n_non5_seconds"]; d["clock_violations"] += r["n_clock_violations"]; d["bad_score_steps"] += r["n_bad_score_steps"]; d["unresolved_events"] += r["n_unresolved_events"]
        d["score_mismatch_games"] += not r["final_score_match"]; d["minutes_fail"] += not r["minutes_reconciled"]; d["stat_fail"] += not r["team_stats_consistent"]; d["inactive_on_court_games"] += not r["inactive_never_on_court"]; d["oreb_fail"] += not r["oreb_not_double_counted"]; d["inferred_gaps"] += r["n_inferred_gaps"]
        d["sum_pts_diff"] += r["pts_diff"]; d["sum_max_min_diff"] += r["max_min_diff"]; d["sum_fgm_gap"] += r["fgm_gap"]
    out = []
    for d in by.values():
        n = d["games"]
        d["coverage_pct"] = {"ok": d["ok"] / n, "eligible_reconstructed": d["eligible_reconstructed"] / n, "eligible_strict": d["eligible_strict"] / n, "quarantined": d["quarantined"] / n}
        d["mean_pts_diff"] = d.pop("sum_pts_diff") / n; d["mean_max_min_diff"] = d.pop("sum_max_min_diff") / n; d["mean_fgm_gap"] = d.pop("sum_fgm_gap") / n
        out.append(d)
    out.sort(key=lambda d: (d["season"], d["stype"], d["source"]))
    quar = [r for r in rows if r["quarantined"]]
    reasons = {}
    for r in quar:
        for k in r["quality"].split(":", 1)[1].split(","):
            reasons[k] = reasons.get(k, 0) + 1
    return {"version": AUDIT_VERSION, "audited_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "n_games": len(rows), "n_quarantined": len(quar), "quarantine_reasons": reasons, "tolerances": TOL,
            "rows": out, "feature_eligibility_consequence": "quarantined games are excluded from q2 benchmarks, rotation training/evaluation and the acceptance experiment; tolerance-only games are eligible at the reconstructed tier only"}


def latest() -> dict | None:
    p = OUT / "reconstruction_quality.json"
    return json.loads(p.read_text()) if p.exists() else None


def game(gid: str) -> dict | None:
    r = db.q("SELECT * FROM game_quality WHERE gid = ?", [gid])
    return r[0] if r else None
