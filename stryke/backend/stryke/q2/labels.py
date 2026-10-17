"""Q2 path statistical labels (mandate section 11): descriptive labels of the realised second-quarter scoring
trajectory, derived from the ordered q2_path_events rows. These are FUTURE LABELS for MACHINE path validation and
never inputs to a Q1-ending forecast (readers must hold an EvaluationAccess token).

Conventions: margin = home − away; "margin change" = margin − Q1-ending margin (so a label is symmetric in who leads);
excursions are the running maximum / minimum of that change over the quarter; thresholds are crossings of the change
at ±3, ±5, ±8, ±10, ±12, ±15; first-passage ordering = the sequence in which thresholds were first reached (ties by
magnitude). Runs are consecutive points by one team without the other scoring; droughts are seconds between a team's
scoring events (from Q2 12:00 and to Q2 0:00 included). No win probability is fabricated here: the halftime outcome is a
score, and `wp_boundary` only documents what a future dynamic win-probability model would need."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

from . import store as QS

LABEL_VERSION = "q2-labels-1.1.0"   # 1.1.0: first-passage pair records (upper/lower/neither, time, overshoot, crossing event) and multiscale window targets
THRESHOLDS = (3, 5, 8, 10, 12, 15)
FP_PAIRS = ((3, -3), (5, -5), (8, -8), (10, -10), (5, -3), (3, -5), (8, -5), (5, -8))
RESOLUTIONS = (15, 30, 60, 120, 180)


def first_passage_pairs(traj: list[dict]) -> list[dict]:
    """For margin-change thresholds (upper > 0 > lower), which is reached first, when, the overshoot and the event that
    crossed. traj = scoring events in exact order with 't', 'change', 'pts', 'team', 'kind'."""
    out = []
    for up, lo in FP_PAIRS:
        rec = {"upper": up, "lower": lo, "first": "neither", "t_s": None, "overshoot": None, "crossing_event": None}
        for x in traj:
            if x["change"] >= up or x["change"] <= lo:
                hit_up = x["change"] >= up
                rec.update(first="upper" if hit_up else "lower", t_s=round(x["t"], 1), overshoot=(x["change"] - up) if hit_up else (lo - x["change"]),
                           crossing_event={"kind": x["kind"], "pts": x["pts"], "team": x["team"]})
                break
        out.append(rec)
    return out


def multiscale(ev: list[dict], home: str, away: str, poss_rows: list[dict] | None) -> dict:
    """Per elapsed-game-clock window of each resolution: points, FGA, turnovers, personal fouls, possession starts per
    team, and the home margin change at the window end; plus cumulative points at every minute mark. Exact event
    times are the source; the windows are evaluation targets, not the mechanism."""
    out = {}
    for res in RESOLUTIONS:
        W = int(720 // res)
        agg = {t: {k: [0] * W for k in ("pts", "fga", "tov", "pf", "poss")} for t in (home, away)}
        for e in ev:
            w = min(W - 1, int(e["elapsed_q2_s"] // res)); tm = e["team"]
            dh = e["score_home_after"] - e["score_home_before"]; da = e["score_away_after"] - e["score_away_before"]
            if dh > 0:
                agg[home]["pts"][w] += dh
            if da > 0:
                agg[away]["pts"][w] += da
            if tm in agg:
                at = e["action_type"]
                if at in ("2pt", "3pt"):
                    agg[tm]["fga"][w] += 1
                elif at == "turnover":
                    agg[tm]["tov"][w] += 1
                elif at == "foul" and (e.get("sub_type") or "") not in ("technical",):
                    agg[tm]["pf"][w] += 1
        # carry the cumulative margin forward through windows without scoring
        run = 0; cum = []
        for i in range(W):
            hp = agg[home]["pts"][i]; ap = agg[away]["pts"][i]; run += hp - ap; cum.append(run)
        for p_ in poss_rows or []:
            w = min(W - 1, int(max(0.0, (p_["start_s"] or 720.0) - 720.0) // res))
            if p_["off"] in agg:
                agg[p_["off"]]["poss"][w] += 1
        out[str(res)] = {"windows": W, "teams": agg, "margin_change_cum": cum}
    minute = {t: [] for t in (home, away)}
    for mk in range(1, 13):
        cut = 60.0 * mk
        minute[home].append(sum(max(0, e["score_home_after"] - e["score_home_before"]) for e in ev if e["elapsed_q2_s"] <= cut))
        minute[away].append(sum(max(0, e["score_away_after"] - e["score_away_before"]) for e in ev if e["elapsed_q2_s"] <= cut))
    out["cumulative_points_at_minute"] = minute
    return out


def _scoring_events(ev: list[dict], home: str, away: str) -> list[dict]:
    out = []
    for e in ev:
        dh = e["score_home_after"] - e["score_home_before"]; da = e["score_away_after"] - e["score_away_before"]
        if dh > 0 or da > 0:
            out.append({"t": e["elapsed_q2_s"], "team": home if dh > 0 else away, "pts": dh if dh > 0 else da, "margin_after": e["margin_after"], "seq": e["seq"], "pid": e["pid"], "kind": e["action_type"]})
    return out


def compute(ev: list[dict], summary: dict, poss_rows: list[dict] | None = None) -> dict:
    """Labels for one game from its ordered Q2 events, summary row and (optionally) its Q2 possession rows
    (poss_idx, off, start_s, end_s from the reconstruction — the possession grain, for durations)."""
    home, away = summary["home"], summary["away"]
    q1m = (summary["q1_home"] or 0) - (summary["q1_away"] or 0)
    sc = _scoring_events(ev, home, away)
    q2h, q2a = summary["q2_home"], summary["q2_away"]
    # margin-change trajectory (complete, event-ordered)
    traj = [{"t": s["t"], "change": s["margin_after"] - q1m, "margin": s["margin_after"], "pts": s["pts"], "team": s["team"], "kind": s["kind"]} for s in sc]
    changes = [0] + [x["change"] for x in traj]
    mfe = max(changes); mae = min(changes)           # from the home perspective: favourable = home gains
    margins = [q1m] + [x["margin"] for x in traj]
    max_lead_home = max(margins); max_lead_away = -min(margins)
    # lead changes and lead durations (time-weighted by elapsed Q2 seconds)
    lead_state = lambda m: "home" if m > 0 else "away" if m < 0 else "tie"
    cur = lead_state(q1m); t_prev = 0.0; durations = Counter(); n_changes = 0; first_change = None; change_times = []
    last_leader = cur if cur != "tie" else None
    for x in traj:
        durations[cur] += x["t"] - t_prev; t_prev = x["t"]
        new = lead_state(x["margin"])
        if new != "tie" and last_leader is not None and new != last_leader:
            n_changes += 1; change_times.append(x["t"])
            if first_change is None:
                first_change = x["t"]
        if new != "tie":
            last_leader = new
        cur = new
    durations[cur] += 720.0 - t_prev
    ties = sum(1 for x in traj if x["margin"] == 0)
    # runs: consecutive points by one team
    runs = {home: 0, away: 0}; run_team = None; run_pts = 0; run_list = []
    for s in sc:
        if s["team"] == run_team:
            run_pts += s["pts"]
        else:
            if run_team is not None:
                run_list.append((run_team, run_pts))
            run_team, run_pts = s["team"], s["pts"]
    if run_team is not None:
        run_list.append((run_team, run_pts))
    for tm, p in run_list:
        runs[tm] = max(runs[tm], p)
    # droughts per team
    droughts = {}
    for tm in (home, away):
        ts = [0.0] + [s["t"] for s in sc if s["team"] == tm] + [720.0]
        droughts[tm] = max(b - a for a, b in zip(ts, ts[1:]))
    # thresholds: first time |change| crosses k in each direction, and first-passage ordering
    first_hit = {}
    for x in traj:
        for k in THRESHOLDS:
            if x["change"] >= k and f"+{k}" not in first_hit:
                first_hit[f"+{k}"] = x["t"]
            if x["change"] <= -k and f"-{k}" not in first_hit:
                first_hit[f"-{k}"] = x["t"]
    ordering = [k for k, _ in sorted(first_hit.items(), key=lambda kv: (kv[1], abs(int(kv[0]))))]
    # interarrival of scoring events
    ts = [s["t"] for s in sc]
    inter = [b - a for a, b in zip([0.0] + ts, ts + [720.0])]
    # possessions and durations
    poss = {}
    for e in ev:
        if e["poss_idx"] is None:
            continue
        p = poss.setdefault(e["poss_idx"], {"off": e["possession"], "t0": e["elapsed_q2_s"], "t1": e["elapsed_q2_s"]})
        p["t1"] = max(p["t1"], e["elapsed_q2_s"])
    if poss_rows:
        pdur = sorted(max(0.0, (p["end_s"] or 0) - (p["start_s"] or 0)) for p in poss_rows)
        n_poss = {home: sum(1 for p in poss_rows if p["off"] == home), away: sum(1 for p in poss_rows if p["off"] == away)}
    else:
        pdur = sorted(max(0.0, p["t1"] - p["t0"]) for p in poss.values())
        n_poss = {home: sum(1 for p in poss.values() if p["off"] == home), away: sum(1 for p in poss.values() if p["off"] == away)}
    # shooting
    shoot = {tm: Counter() for tm in (home, away)}
    for e in ev:
        tm = e["team"]
        if tm not in shoot:
            continue
        at = e["action_type"]
        if at in ("2pt", "3pt"):
            shoot[tm]["fga"] += 1; shoot[tm]["fgm"] += 1 if e["shot_result"] == "Made" else 0
            if at == "3pt":
                shoot[tm]["fg3a"] += 1; shoot[tm]["fg3m"] += 1 if e["shot_result"] == "Made" else 0
        elif at == "freethrow":
            shoot[tm]["fta"] += 1; shoot[tm]["ftm"] += 1 if e["shot_result"] == "Made" else 0
        elif at == "turnover":
            shoot[tm]["tov"] += 1
        elif at == "rebound":
            shoot[tm]["oreb" if e["sub_type"] == "offensive" else "dreb"] += 1
        elif at == "foul" and (e["sub_type"] or "") != "technical":
            shoot[tm]["pf"] += 1
    # substitutions and lineup occupancy (seconds per five)
    subs = {home: 0, away: 0}
    occ = {home: defaultdict(float), away: defaultdict(float)}
    last_t = 0.0; last_h = None; last_a = None
    for e in ev:
        if e["is_sub"] and e["team"] in subs:
            subs[e["team"]] += 1
        t = e["elapsed_q2_s"]
        if last_h is not None:
            occ[home][last_h] += t - last_t; occ[away][last_a] += t - last_t
        last_t, last_h, last_a = t, e["home_lineup"], e["away_lineup"]
    if last_h is not None:
        occ[home][last_h] += 720.0 - last_t; occ[away][last_a] += 720.0 - last_t
    occupancy = {tm: [{"lineup": k, "seconds": round(v, 1)} for k, v in sorted(occ[tm].items(), key=lambda kv: -kv[1])[:8]] for tm in (home, away)}
    # team foul progression per minute marker (fouls committed so far at 11:00 ... 0:00)
    foul_prog = {tm: [] for tm in (home, away)}
    cnt = {home: 0, away: 0}; marks = [60.0 * k for k in range(1, 13)]; mi = 0
    for e in ev:
        while mi < 12 and e["elapsed_q2_s"] > marks[mi]:
            for tm in (home, away):
                foul_prog[tm].append(cnt[tm])
            mi += 1
        if e["action_type"] == "foul" and e["team"] in cnt and (e["sub_type"] or "") not in ("technical", "offensive"):
            cnt[e["team"]] += 1
    while mi < 12:
        for tm in (home, away):
            foul_prog[tm].append(cnt[tm])
        mi += 1
    # individual Q2 points
    ipts = Counter()
    for s in sc:
        if s["pid"]:
            ipts[str(s["pid"])] += s["pts"]
    half_m = (summary["half_home"] or 0) - (summary["half_away"] or 0)
    return {"label_version": LABEL_VERSION, "gid": summary["gid"], "home": home, "away": away, "q1_margin": q1m,
            "q2_points": {home: q2h, away: q2a}, "q2_total": (q2h or 0) + (q2a or 0), "q2_margin_change": (q2h or 0) - (q2a or 0),
            "max_favorable_excursion_home": mfe, "max_adverse_excursion_home": mae, "max_q2_lead": {home: max(0, max_lead_home), away: max(0, max_lead_away)},
            "max_q2_deficit": {home: max(0, max_lead_away), away: max(0, max_lead_home)},
            "lead_changes": {"n": n_changes, "times_s": change_times, "first_s": first_change, "time_leading_s": dict(durations), "ties": ties},
            "largest_run": runs, "longest_drought_s": droughts, "time_to_threshold_s": first_hit, "first_passage_ordering": ordering,
            "scoring_interarrival_s": {"n_scoring_events": len(sc), "mean": (sum(inter) / len(inter)) if inter else None, "max": max(inter) if inter else None, "values": [round(v, 1) for v in inter]},
            "possessions": {"n": n_poss, "duration_q": [pdur[int(len(pdur) * q)] for q in (0.1, 0.25, 0.5, 0.75, 0.9)] if len(pdur) >= 10 else None, "duration_mean": (sum(pdur) / len(pdur)) if pdur else None},
            "shooting": {tm: dict(c) for tm, c in shoot.items()}, "substitutions": subs, "lineup_occupancy": occupancy, "team_foul_progression": foul_prog, "individual_q2_points": dict(ipts),
            "margin_trajectory": [{"t": round(x["t"], 1), "m": x["margin"]} for x in traj],
            "first_passage_pairs": first_passage_pairs(traj), "multiscale": multiscale(ev, home, away, poss_rows),
            "halftime": {"home": summary["half_home"], "away": summary["half_away"], "margin": half_m, "leader": home if half_m > 0 else away if half_m < 0 else "tie"},
            "wp_boundary": {"halftime_win_probability": "NOT FABRICATED: no calibrated dynamic final-game win-probability model exists in STRYKE; halftime score != final-game outcome",
                            "required_for_future_model": ["halftime score", "halftime margin", "remaining time", "possession", "calibrated final-outcome model trained on prior seasons"], "final_outcome_label_available": True}}


def build(gids: list[str] | None = None, seasons: list[str] | None = None, progress=None) -> dict:
    """Compute and persist labels for every game that has a q2_path_summary row (or the given gids)."""
    acc = QS.labels_access("label materialisation (section 11): reads path events to derive descriptive labels")
    w, p = ["TRUE"], []
    if gids:
        w.append("gid IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(gids))
    if seasons:
        w.append("season IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(seasons))
    summ = QS.q_labels(acc, f"SELECT * FROM q2_path_summary WHERE {' AND '.join(w)} AND n_events > 0 ORDER BY date, gid", p)
    done = 0; rows = []
    for i, s in enumerate(summ):
        ev = QS.q_labels(acc, "SELECT seq, elapsed_q2_s, team, pid, action_type, sub_type, shot_result, score_home_before, score_away_before, score_home_after, score_away_after, margin_after, possession, home_lineup, away_lineup, poss_idx, is_sub FROM q2_path_events WHERE gid = ? ORDER BY seq", [s["gid"]])
        pr = QS.q_labels(acc, "SELECT poss_idx, off, start_s, end_s, outcome FROM possessions WHERE gid = ? AND period = 2 ORDER BY poss_idx", [s["gid"]])
        lab = compute(ev, s, pr)
        rows.append({"gid": s["gid"], "label_version": LABEL_VERSION, "payload": QS.dumps(lab), "built_at": QS.now()})
        if len(rows) >= 500:
            QS.delete_where("q2_path_labels", "gid IN (SELECT UNNEST(?::VARCHAR[]))", [[r["gid"] for r in rows]]); QS.insert_rows("q2_path_labels", rows); done += len(rows); rows = []
            if progress:
                progress(f"q2 labels {done}/{len(summ)}")
    if rows:
        QS.delete_where("q2_path_labels", "gid IN (SELECT UNNEST(?::VARCHAR[]))", [[r["gid"] for r in rows]]); QS.insert_rows("q2_path_labels", rows); done += len(rows)
    return {"games": done, "label_version": LABEL_VERSION}


def get(access: QS.EvaluationAccess, gid: str) -> dict | None:
    r = QS.q_labels(access, "SELECT payload FROM q2_path_labels WHERE gid = ?", [gid])
    return json.loads(r[0]["payload"]) if r else None


def frame(access: QS.EvaluationAccess, seasons: list[str] | None = None) -> list[dict]:
    """Compact per-game outcome rows for evaluation (q2 points, total, margin change, halftime, first-passage set)."""
    w, p = ["TRUE"], []
    if seasons:
        w.append("s.season IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(seasons))
    rows = QS.q_labels(access, f"SELECT s.gid, s.season, s.stype, s.date, s.home, s.away, s.q1_home, s.q1_away, s.q2_home, s.q2_away, s.half_home, s.half_away, s.quality, s.n_poss_home, s.n_poss_away FROM q2_path_summary s WHERE {' AND '.join(w)} AND s.n_events > 0", p)
    return rows


def distribution_summary(access: QS.EvaluationAccess, seasons: list[str] | None = None) -> dict:
    """Aggregate descriptive statistics of the labels (for the docs / dashboard; evaluation access)."""
    import numpy as np
    w, p = ["TRUE"], []
    if seasons:
        w.append("s.season IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(seasons))
    rows = QS.q_labels(access, f"SELECT l.payload FROM q2_path_labels l JOIN q2_path_summary s USING (gid) WHERE {' AND '.join(w)} AND s.quality = 'ok'", p)
    if not rows:
        return {"n": 0}
    L = [json.loads(r["payload"]) for r in rows]
    tot = np.array([x["q2_total"] for x in L], float); ch = np.array([x["q2_margin_change"] for x in L], float)
    lc = np.array([x["lead_changes"]["n"] for x in L], float); runs = np.array([max(x["largest_run"].values()) for x in L], float)
    mfe = np.array([x["max_favorable_excursion_home"] for x in L], float); mae = np.array([x["max_adverse_excursion_home"] for x in L], float)
    hit = Counter(k for x in L for k in x["time_to_threshold_s"])
    order_first = Counter(x["first_passage_ordering"][0] if x["first_passage_ordering"] else "none" for x in L)
    return {"n": len(L), "q2_total": {"mean": float(tot.mean()), "sd": float(tot.std()), "q": [float(np.quantile(tot, q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)]},
            "q2_margin_change": {"mean": float(ch.mean()), "sd": float(ch.std()), "q": [float(np.quantile(ch, q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)]},
            "lead_changes": {"mean": float(lc.mean()), "p_zero": float((lc == 0).mean())}, "largest_run": {"mean": float(runs.mean()), "p_ge_8": float((runs >= 8).mean())},
            "excursion": {"mfe_mean": float(mfe.mean()), "mae_mean": float(mae.mean()), "p_both_sides_ge5": float(((mfe >= 5) & (mae <= -5)).mean())},
            "threshold_hit_rate": {k: hit[k] / len(L) for k in sorted(hit, key=lambda s: (abs(int(s)), s))}, "first_threshold_reached": {k: v / len(L) for k, v in order_first.most_common()},
            "note": "paths that visit both +5 and -5 (p_both_sides_ge5) finish at scores indistinguishable from monotone paths: this is why the full order is kept"}
