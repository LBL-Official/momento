"""Historical coverage report (mandate section 2): per season and competition, expected completed NBA games vs stored,
play-in / playoff / NBA Cup, complete PBP, complete box scores, reconstructed possessions, valid lineup intervals,
unresolved intervals, final-score reconciliation, source defects, backtest eligibility (strict / reconstructed),
exclusions. Coverage (a game is stored) is reported separately from correctness (its reconstruction passes the
invariants in readiness.reconstruction). Reproducible: one SQL pass + the schedule file; nothing is typed in by hand
except the league's published game counts (EXPECTED), which are cited."""
from __future__ import annotations

import datetime as dt
import json

from .. import config
from ..store import db

OUT = config.STATE / "readiness"
COVERAGE_VERSION = "coverage-1.0.0"
# Published completed-game counts (NBA official schedule outcomes). Regular season: 1230 (30 teams x 82 / 2) except
# 2019-20 (COVID suspension: 971 pre-suspension + 88 seeding = 1059) and 2020-21 (72-game season: 1080).
# Play-in from 2020-21: 6 games. NBA Cup final (separate id) from 2023-24: 1. Playoffs: realised series lengths vary
# (the expected count is the realised number of games the league played; stored vs schedule-listed is what we check).
EXPECTED_REGULAR = {"2015-16": 1230, "2016-17": 1230, "2017-18": 1230, "2018-19": 1230, "2019-20": 1059, "2020-21": 1080, "2021-22": 1230, "2022-23": 1230, "2023-24": 1230, "2024-25": 1230, "2025-26": 1230}
EXPECTED_PLAYIN = {s: 6 for s in ("2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26")}
EXPECTED_CUP = {"2023-24": 1, "2024-25": 1, "2025-26": 1}
EXPECTED_PLAYOFFS = {"2015-16": 86, "2016-17": 79, "2017-18": 82, "2018-19": 82, "2019-20": 83, "2020-21": 85, "2021-22": 87, "2022-23": 84, "2023-24": 82, "2024-25": 84}
# 2025-26 playoffs: the stored count is reported against the schedule file; 2015-16 playoffs: 86 games were played (one 2015-16 regular game, 0021500... is absent from ESPN).


def _schedule_counts() -> dict:
    """Games listed in the official schedule file per season / competition (final status), when the file covers them."""
    try:
        d = json.loads(config.SCHEDULE.read_text())
    except (OSError, ValueError):
        return {}
    out: dict = {}
    for gd in d.get("leagueSchedule", d).get("gameDates", []):
        for g in gd.get("games", []):
            gid = g.get("gameId") or ""
            if not gid or gid[2] not in "12456":
                continue
            key = (config.season_of(gid), config.stype_of(gid))
            out.setdefault(key, {"listed": 0, "final": 0})
            out[key]["listed"] += 1
            if g.get("gameStatus") == 3:
                out[key]["final"] += 1
    return {f"{k[0]}|{k[1]}": v for k, v in out.items()}


def report(persist: bool = True) -> dict:
    sched = _schedule_counts()
    rows = db.q("""
      WITH q AS (SELECT gid, quality AS recon_quality, eligible_strict, eligible_reconstructed, quarantined FROM game_quality)
      SELECT g.season, g.stype, count(*) AS stored, sum(CASE WHEN g.final THEN 1 ELSE 0 END) AS final,
             sum(CASE WHEN g.n_events >= 300 AND g.periods >= 4 THEN 1 ELSE 0 END) AS pbp_complete,
             sum(CASE WHEN bx.box_ok THEN 1 ELSE 0 END) AS box_complete,
             sum(CASE WHEN g.n_possessions >= 150 THEN 1 ELSE 0 END) AS possessions_reconstructed,
             sum(CASE WHEN g.segments_not_5v5 = 0 THEN 1 ELSE 0 END) AS lineups_valid,
             sum(CASE WHEN g.segments_not_5v5 > 0 THEN 1 ELSE 0 END) AS lineups_unresolved,
             sum(CASE WHEN g.max_pts_diff = 0 THEN 1 ELSE 0 END) AS score_reconciled,
             sum(CASE WHEN g.max_pts_diff > 0 THEN 1 ELSE 0 END) AS score_mismatch,
             sum(CASE WHEN g.source_pbp LIKE '%espn%' THEN 1 ELSE 0 END) AS espn_sourced,
             sum(CASE WHEN g.inferred_gaps > 0 THEN 1 ELSE 0 END) AS with_inferred_lineup_gaps,
             sum(CASE WHEN g.final_at IS NOT NULL THEN 1 ELSE 0 END) AS with_finalization_time,
             sum(CASE WHEN q.eligible_strict THEN 1 ELSE 0 END) AS eligible_strict,
             sum(CASE WHEN q.eligible_reconstructed THEN 1 ELSE 0 END) AS eligible_reconstructed,
             sum(CASE WHEN q.quarantined THEN 1 ELSE 0 END) AS quarantined,
             sum(CASE WHEN q.gid IS NULL THEN 1 ELSE 0 END) AS not_audited,
             min(g.date) AS first_date, max(g.date) AS last_date, max(g.engine_version) AS engine_version
      FROM games g
      LEFT JOIN (SELECT gid, bool_and(box_pts IS NOT NULL AND box_fga IS NOT NULL) AS box_ok FROM team_game GROUP BY 1) bx USING (gid)
      LEFT JOIN q USING (gid)
      WHERE g.stype IN ('regular', 'playoffs', 'playin', 'cup')
      GROUP BY 1, 2 ORDER BY 1, 2""")
    box_missing = {(r["season"], r["stype"]): r for r in db.q("""SELECT g.season, g.stype, count(*) AS team_rows_box_missing, count(DISTINCT g.gid) AS games_box_missing FROM team_game t JOIN games g USING (gid)
                                                                WHERE g.stype IN ('regular','playoffs','playin','cup') AND (t.box_pts IS NULL OR t.box_fga IS NULL) GROUP BY 1, 2""")}
    prog = {}
    try:
        prog = json.loads((config.STATE / "historical_progress.json").read_text())
    except (OSError, ValueError):
        pass
    out = []
    for r in rows:
        s, st = r["season"], r["stype"]
        exp = {"regular": EXPECTED_REGULAR, "playin": EXPECTED_PLAYIN, "cup": EXPECTED_CUP, "playoffs": EXPECTED_PLAYOFFS}[st].get(s)
        sc = sched.get(f"{s}|{st}") or {}
        p = prog.get(s) or {}
        bm = box_missing.get((s, st), {})
        rec = {k: (int(v) if isinstance(v, (int, float)) and k not in ("first_date", "last_date") else v) for k, v in r.items()}
        rec.update(expected_completed=exp, schedule_listed=sc.get("listed"), schedule_final=sc.get("final"), coverage_gap=(exp - rec["final"]) if exp is not None else None,
                   games_box_missing=int(bm.get("games_box_missing") or 0), team_rows_box_missing=int(bm.get("team_rows_box_missing") or 0),
                   source_defects={"absent_ids": p.get("absent"), "failed": p.get("failed"), "not_final_ids": p.get("not_final"), "unsupported_feed": p.get("unsupported_feed"), "pbp_unavailable": p.get("pbp_unavailable"), "espn_filled": p.get("espn_fill")} if st == "regular" else None,
                   excluded_from_evaluation=rec["final"] - rec["eligible_reconstructed"] if rec["eligible_reconstructed"] is not None else None,
                   first_date=str(rec["first_date"]), last_date=str(rec["last_date"]))
        out.append(rec)
    res = {"version": COVERAGE_VERSION, "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "rows": out,
           "definitions": {"stored": "distinct game ids in the store", "final": "stored and final", "pbp_complete": ">= 300 events and >= 4 periods", "box_complete": "every team row has box points and FGA (ESPN 2015-18 rows with missing box stats are NULL, never zero)",
                           "possessions_reconstructed": ">= 150 possessions", "lineups_valid": "no segment with a non-five lineup (segments_not_5v5 = 0)", "lineups_unresolved": "at least one non-five segment", "score_reconciled": "play-by-play running score equals the box final (max_pts_diff = 0)",
                           "eligible_strict": "passes every mandatory invariant in readiness.reconstruction with a finalization wallclock (strict replay tier)", "eligible_reconstructed": "passes the invariants within documented tolerances (reconstructed tier)",
                           "quarantined": "fails a mandatory invariant: excluded from training and evaluation", "expected_completed": "league-published completed-game count (regular: 1230; 2019-20: 1059; 2020-21: 1080; play-in 6; Cup final 1; playoffs: realised series lengths)",
                           "coverage_gap": "expected_completed - final (negative = more stored than expected: duplicates or misclassified ids)"},
           "notes": ["coverage != correctness: a stored game counts as covered even when its reconstruction is quarantined", "preseason is excluded from the coverage report (never pooled with regular-season evidence)",
                     "2015-16 regular: 1229 stored of 1230 — one game is served by neither ESPN nor the mirror", "2019-20: 345 regular + 10 playoff games come from the ESPN fill (mirror 403 / legacy feed)",
                     "ESPN seasons (2015-16 → 2018-19): no NBA area labels, integer box minutes, synthetic ids for players outside the cross-reference; FGM gaps reported per season in /api/historical/coverage"]}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "coverage.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "coverage.json"
    return json.loads(p.read_text()) if p.exists() else None
