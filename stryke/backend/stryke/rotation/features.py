"""Per-player rotation feature rows from a KnowledgeSnapshot (cutoff-eligible information only) and the historical
per-game Q2 facts of PRIOR games (knowledge time = those games' final_at), used by the models and the baselines."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from ..availability import snapshot as SN
from ..store import db

FEATURE_VERSION = "rotation-features-1.0.2"   # 1.0.1: prior Q2 history ignores zero-length segments (ESPN break substitutions at Q2 0:00); 1.0.2: prior Q2 rates rounded to 6 dp (deterministic fingerprints)
NUMERIC = ["q1_min", "started_q1", "on_court_q1_end", "fouls", "fouls_ge3", "bench_rest_min", "stint_age_min", "prior_mpg", "prior_start_rate", "prior_played_rate", "role_rank", "elig_prior", "margin_abs", "margin_signed", "home",
           "group_A", "group_B", "group_C", "prior_q2_min", "prior_q2_entry_rate", "prior_q2_open_rate", "n_q1_participants_team"]


def prior_q2_history(team: str, season: str, before: dt.datetime, n_games: int = 10) -> dict[int, dict]:
    """Per player: Q2 minutes / entry / opener rates over the team's last n completed games before the cutoff
    (segments of period 2 of PAST games — the game's own Q2 is never read because final_at < cutoff is required)."""
    rows = db.q("""WITH gg AS (SELECT gid, home, away FROM games WHERE (home = ? OR away = ?) AND season = ? AND final AND coalesce(final_at, tip) < ? ORDER BY date DESC LIMIT ?),
                        seg AS (SELECT s.gid, s.start_s, s.end_s, CASE WHEN gg.home = ? THEN s.home_lineup ELSE s.away_lineup END AS lineup FROM segments s JOIN gg USING (gid) WHERE s.period = 2 AND s.end_s > s.start_s),
                        u AS (SELECT gid, start_s, end_s, CAST(UNNEST(string_split(lineup, '-')) AS BIGINT) AS pid FROM seg WHERE lineup <> ''),
                        pg AS (SELECT gid, pid, sum(end_s - start_s) / 60.0 AS q2_min, min(start_s) AS first_s FROM u GROUP BY 1, 2),
                        roster AS (SELECT DISTINCT p.gid, p.pid FROM player_game p JOIN gg USING (gid) WHERE p.team = ?)
                   SELECT r.pid, count(*) AS g, avg(coalesce(pg.q2_min, 0)) AS q2_min, avg(CASE WHEN pg.q2_min > 0 THEN 1.0 ELSE 0.0 END) AS entry_rate,
                          avg(CASE WHEN pg.first_s IS NOT NULL AND pg.first_s <= 720.5 THEN 1.0 ELSE 0.0 END) AS open_rate
                   FROM roster r LEFT JOIN pg ON pg.gid = r.gid AND pg.pid = r.pid GROUP BY 1""", [team, team, season, before, n_games, team, team])
    # rounded to 6 decimals: DuckDB parallel aggregation can return sums that differ in the last bit between runs, which
    # would break the live/replay fingerprint equality on identical inputs
    return {int(r["pid"]): {"g": r["g"], "q2_min": round(float(r["q2_min"] or 0), 6), "entry_rate": round(float(r["entry_rate"] or 0), 6), "open_rate": round(float(r["open_rate"] or 0), 6)} for r in rows}


def rows_from_snapshot(snap: dict) -> list[dict]:
    """One row per candidate player (groups A, B, C; D excluded as unavailable; E kept with zero priors) and team."""
    q1 = snap.get("q1") or {}
    cutoff = dt.datetime.fromisoformat(snap["cutoff"])
    tip = dt.datetime.fromisoformat(snap["tip"]) if snap.get("tip") else cutoff
    before = min(cutoff, tip)
    out = []
    for team, groups in snap["players"].items():
        hist = prior_q2_history(team, snap["season"], before)
        is_home = team == snap["home"]
        margin = (q1.get("score", {}).get("home", 0) - q1.get("score", {}).get("away", 0)) * (1 if is_home else -1)
        on_court = set(q1.get("on_court_at_horizon", {}).get(team, []))
        n_part = len(groups.get("A_confirmed_q1_participant", []))
        cands = [(g, m) for g in ("A_confirmed_q1_participant", "B_confirmed_eligible_unused", "C_plausible_unconfirmed", "E_unknown") for m in groups.get(g, [])]
        mpgs = sorted([(m.get("prior") or {}).get("mpg", 0.0) for _, m in cands], reverse=True)
        for g, m in cands:
            pr = m.get("prior") or {}
            pid = m["pid"]
            h = hist.get(pid, {})
            entry = q1.get("stint_entry_s", {}).get(str(pid)); exit_ = q1.get("last_exit_s", {}).get(str(pid))
            horizon = q1.get("horizon_s", 720.0)
            on = pid in on_court
            row = {"gid": snap["gid"], "team": team, "pid": pid, "name": m.get("name"), "group": g[0], "cutoff": snap["cutoff"], "tier": snap["tier"],
                   "q1_min": float(m.get("q1_minutes") or 0.0), "started_q1": 1.0 if (entry is not None and entry <= 0.5) else 0.0, "on_court_q1_end": 1.0 if on else 0.0,
                   "fouls": float(m.get("q1_fouls") or 0), "fouls_ge3": 1.0 if (m.get("q1_fouls") or 0) >= 3 else 0.0,
                   "bench_rest_min": ((horizon - exit_) / 60.0) if (exit_ is not None and not on) else (0.0 if on else 12.0),
                   "stint_age_min": ((horizon - entry) / 60.0) if (on and entry is not None) else 0.0,
                   "prior_mpg": float(pr.get("mpg", 0.0)), "prior_start_rate": (pr.get("starts", 0) / pr["gp"]) if pr.get("gp") else 0.0, "prior_played_rate": (pr.get("played", 0) / pr["gp"]) if pr.get("gp") else 0.0,
                   "role_rank": float(mpgs.index(pr.get("mpg", 0.0)) + 1) if mpgs else 10.0, "elig_prior": float(m.get("eligibility_prior", 1.0 if g[0] in "AB" else 0.3)),
                   "margin_abs": float(abs(margin)), "margin_signed": float(margin), "home": 1.0 if is_home else 0.0,
                   "group_A": 1.0 if g[0] == "A" else 0.0, "group_B": 1.0 if g[0] == "B" else 0.0, "group_C": 1.0 if g[0] == "C" else 0.0,
                   "prior_q2_min": h.get("q2_min", 0.0), "prior_q2_entry_rate": h.get("entry_rate", 0.0), "prior_q2_open_rate": h.get("open_rate", 0.0), "n_q1_participants_team": float(n_part),
                   "report_status": m.get("report_status")}
            out.append(row)
    return out


def training_rows(season: str, stype: str, before_date: str | None = None, limit: int | None = None, progress=None) -> tuple[list[dict], dict]:
    """Rows for every stored game with a Q1 cutoff (final games before `before_date`), with realized Q2 labels attached
    from rotation.labels (a separate table/module) — only for training/evaluation."""
    from . import labels as LB
    w, p = ["season = ?", "stype = ?", "final"], [season, stype]
    if before_date:
        w.append("date < ?"); p.append(dt.date.fromisoformat(before_date))
    gids = [r["gid"] for r in db.q(f"SELECT gid FROM games WHERE {' AND '.join(w)} ORDER BY date, gid" + (f" LIMIT {int(limit)}" if limit else ""), p)]
    rows, meta = [], {"games": 0, "skipped_no_cutoff": 0, "skipped_incomplete_q1": 0}
    for i, gid in enumerate(gids):
        snap = SN.build(gid, "q1_end", persist=False)
        if snap.get("unsupported"):
            meta["skipped_no_cutoff"] += 1; continue
        if not snap["q1"]["complete"]:
            meta["skipped_incomplete_q1"] += 1; continue
        facts = LB.q2_facts(gid)
        for r in rows_from_snapshot(snap):
            lab = facts.get(r["team"], {}).get("players", {}).get(str(r["pid"]))
            r["y_enter"] = 1.0 if (lab and lab["q2_entered"]) else 0.0
            r["y_q2_min"] = float(lab["q2_minutes"]) if lab else 0.0
            r["y_opener"] = 1.0 if (lab and lab["q2_opener"]) else 0.0
            r["actual_q2_open_lineup"] = facts.get(r["team"], {}).get("q2_open_lineup")
            rows.append(r)
        meta["games"] += 1
        if progress and i % 50 == 0:
            progress(f"{i + 1}/{len(gids)} games")
    return rows, meta
