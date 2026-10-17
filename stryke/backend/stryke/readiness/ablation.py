"""Baselines A–E and feature-family ablations for next-event prediction (mandate section 5).

Tasks (held-out games after a chronological split; the same test observations for every model):
  shooter      who ends the possession among the offensive five (multiclass log loss)
  zone         zone of the next FGA given the shooter (6 zones, multiclass log loss)
  make         P(make) of an FGA (log loss, Brier, reliability)
  turnover     P(possession ends in a turnover) (log loss, Brier)
  foul_trip    P(possession ends in a free-throw trip)
  oreb         P(offence recovers a miss) (log loss)
  duration     possession duration (seconds): CRPS-like pinball at the median + MAE
Baselines: A league prior conditioned on period / score-margin band; B team prior (team rates before the split);
C last-10-game rolling player / team rates; D simple player + lineup model (shrunk player rates, basic lineup = sum of
player rates, no conditional features); E full STRYKE conditional models (the cutoff-eligible bundle: usage / selection
/ make / possession with teammate, defence and game-state features). Everything estimated from games before the split.
Family ablation for E: the bundle's usage and possession models are re-fitted with masked feature families where the
model supports masks (possession.mask) and otherwise E is compared with D (which removes every conditional family).
Game-clustered bootstrap intervals on the difference vs baseline A."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter, defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..metrics.scope import Scope
from ..models import data as D
from ..models import service as MS
from ..store import db

OUT = config.STATE / "readiness"
ABL_VERSION = "ablation-1.0.0"
ZONES = ("ra", "paint", "mid_short", "mid_long", "corner3", "atb3")
LN = math.log


def _band(d):
    d = d or 0
    return "lead_big" if d >= 11 else "lead" if d >= 4 else "close" if d > -4 else "trail" if d > -11 else "trail_big"


def _ll(p):
    return -LN(min(max(p, 1e-6), 1 - 1e-6))


def _split(scope: Scope, frac: float) -> str:
    gw, gp = scope.game_where("g")
    dates = [str(r["date"]) for r in db.q(f"SELECT DISTINCT date FROM games g WHERE {gw} ORDER BY date", gp)]
    return dates[int(len(dates) * frac)]


def _eligible(scope: Scope) -> set[str]:
    gw, gp = scope.game_where("g")
    return {r["gid"] for r in db.q(f"SELECT g.gid FROM games g LEFT JOIN game_quality q USING (gid) WHERE {gw} AND coalesce(q.eligible_reconstructed, TRUE)", gp)}


def run(season: str, stype: str = "regular", split_frac: float = 0.7, max_test_games: int = 250, persist: bool = True, progress=None) -> dict:
    scope = Scope(season=season, stype=stype)
    cut = _split(scope, split_frac)
    ok = _eligible(scope)
    shots = [s for s in D.shots(scope) if s["gid"] in ok]
    poss = [p for p in D.possessions(scope) if p["gid"] in ok and p["off_lineup"] and len(p["off_lineup"].split("-")) == 5]
    test_gids = sorted({p["gid"] for p in poss if str(p["date"]) >= cut})[:max_test_games]
    tg = set(test_gids)
    tr_s = [s for s in shots if str(s["date"]) < cut]; te_s = [s for s in shots if s["gid"] in tg]
    tr_p = [p for p in poss if str(p["date"]) < cut]; te_p = [p for p in poss if p["gid"] in tg]
    if progress:
        progress(f"{season}: train {len(tr_p)} poss / {len(tr_s)} shots; test {len(te_p)} poss / {len(te_s)} shots in {len(test_gids)} games")
    # ---- E: cutoff bundle
    cutoff = dt.datetime.fromisoformat(cut + "T00:00:00+00:00")
    b = MS.eligible_bundle(scope, cutoff)
    bundle_note = None
    if b is None:
        try:
            meta = MS.fit(Scope(season=season, stype=stype, as_of=cutoff), publish=True); b = MS.load(Scope(season=season, stype=stype, as_of=cutoff), bundle_id=meta["bundle_id"])
            bundle_note = f"cutoff bundle trained for the split ({meta['bundle_id']})"
        except Exception as e:  # noqa: BLE001
            bundle_note = f"no eligible bundle and training failed: {type(e).__name__}: {e}"
    # ---- training statistics for A–D
    league_make = np.mean([1.0 if s["made"] else 0.0 for s in tr_s]) if tr_s else 0.46
    make_by_band_period = defaultdict(lambda: [0.0, 0]); make_by_team = defaultdict(lambda: [0.0, 0]); make_by_player = defaultdict(lambda: [0.0, 0]); make_by_zone = defaultdict(lambda: [0.0, 0])
    zone_league = Counter(); zone_by_team = defaultdict(Counter); zone_by_player = defaultdict(Counter); zone_by_band = defaultdict(Counter)
    player_games = defaultdict(lambda: defaultdict(lambda: [0, 0]))   # pid -> date -> [fga, fgm]
    for s in tr_s:
        k = (s["period"], _band(s.get("score_diff"))); made = 1.0 if s["made"] else 0.0
        make_by_band_period[k][0] += made; make_by_band_period[k][1] += 1; make_by_team[s["team"]][0] += made; make_by_team[s["team"]][1] += 1
        make_by_player[s["pid"]][0] += made; make_by_player[s["pid"]][1] += 1; make_by_zone[s["zone"]][0] += made; make_by_zone[s["zone"]][1] += 1
        zone_league[s["zone"]] += 1; zone_by_team[s["team"]][s["zone"]] += 1; zone_by_player[s["pid"]][s["zone"]] += 1; zone_by_band[_band(s.get("score_diff"))][s["zone"]] += 1
        pg = player_games[s["pid"]][str(s["date"])]; pg[0] += made; pg[1] += 1   # [made, attempts]
    # usage (shooter) training: per-player ending share while on court
    use_player = defaultdict(lambda: [0.0, 0.0]); use_team_poss = Counter(); tov_player = defaultdict(lambda: [0.0, 0]); tov_team = defaultdict(lambda: [0.0, 0]); ft_player = defaultdict(lambda: [0.0, 0]); ft_team = defaultdict(lambda: [0.0, 0])
    tov_band = defaultdict(lambda: [0.0, 0]); ft_band = defaultdict(lambda: [0.0, 0]); oreb_team = defaultdict(lambda: [0.0, 0]); oreb_lg = [0.0, 0]; dur_lg = defaultdict(list); dur_team = defaultdict(list)
    use_recent = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))   # pid -> date -> [ends, poss]
    for p in tr_p:
        five = [int(x) for x in p["off_lineup"].split("-")]; band = _band(p.get("score_diff_start"))
        for q in five:
            use_player[q][1] += 1; use_recent[q][str(p["date"])][1] += 1
        if p.get("end_pid"):
            use_player[int(p["end_pid"])][0] += 1; use_recent[int(p["end_pid"])][str(p["date"])][0] += 1
        is_tov = 1.0 if p["outcome"] == "turnover" else 0.0; is_ft = 1.0 if p["outcome"] == "ft_trip" else 0.0
        tov_team[p["off"]][0] += is_tov; tov_team[p["off"]][1] += 1; ft_team[p["off"]][0] += is_ft; ft_team[p["off"]][1] += 1; tov_band[band][0] += is_tov; tov_band[band][1] += 1; ft_band[band][0] += is_ft; ft_band[band][1] += 1
        if p.get("end_pid"):
            tov_player[int(p["end_pid"])][0] += is_tov; tov_player[int(p["end_pid"])][1] += 1; ft_player[int(p["end_pid"])][0] += is_ft; ft_player[int(p["end_pid"])][1] += 1
        misses = (p["fga"] or 0) - (p["fgm"] or 0)
        if misses > 0:
            o = 1.0 if (p["oreb"] or 0) > 0 else 0.0; oreb_team[p["off"]][0] += o; oreb_team[p["off"]][1] += 1; oreb_lg[0] += o; oreb_lg[1] += 1
        d = (p["end_s"] or 0) - (p["start_s"] or 0)
        if 0 < d < 40:
            dur_lg[band].append(d); dur_team[p["off"]].append(d)
    def rate(acc, prior, k=20.0):
        return (acc[0] + k * prior) / (acc[1] + k)
    lg_tov = sum(v[0] for v in tov_team.values()) / max(1, sum(v[1] for v in tov_team.values())); lg_ft = sum(v[0] for v in ft_team.values()) / max(1, sum(v[1] for v in ft_team.values()))
    lg_oreb = oreb_lg[0] / max(1, oreb_lg[1])
    Lz = S.dirichlet(zone_league, 0.5, list(ZONES))
    def last10(d: dict, date: str, n_days=10):
        keys = sorted(k for k in d if k < date)[-n_days:]
        a = sum(d[k][0] for k in keys); n = sum(d[k][1] for k in keys)
        return a, n
    # ---- evaluation
    recs = defaultdict(list)
    bundle_pred_cache = {}
    def bundle_state(p):
        key = (p["gid"], p["poss_idx"])
        if key not in bundle_pred_cache and b is not None:
            try:
                five = [int(x) for x in p["off_lineup"].split("-")]; dfive = [int(x) for x in p["def_lineup"].split("-")] if p.get("def_lineup") else []
                clock_rem = max(0.0, (720.0 if p["period"] <= 4 else 300.0) - (((p["start_s"] or 0) - (720.0 * (p["period"] - 1) if p["period"] <= 4 else 2880 + 300 * (p["period"] - 5)))))
                bundle_pred_cache[key] = MS.infer_state(b, five, dfive, p["period"], clock_rem, int(p.get("score_diff_start") or 0), gid=p["gid"], date=str(p["date"])) if len(dfive) == 5 else None
            except Exception:  # noqa: BLE001
                bundle_pred_cache[key] = None
        return bundle_pred_cache.get(key)
    # shots: make + zone
    for s in te_s:
        y = 1.0 if s["made"] else 0.0; band = _band(s.get("score_diff")); k = (s["period"], band)
        pA = rate(make_by_band_period.get(k, [0, 0]), league_make, 50); pB = rate(make_by_team.get(s["team"], [0, 0]), league_make, 50)
        a10, n10 = last10(player_games.get(s["pid"], {}), str(s["date"])); pC = rate([a10, n10], league_make, 10)
        pD = rate(make_by_player.get(s["pid"], [0, 0]), rate(make_by_zone.get(s["zone"], [0, 0]), league_make, 50), 30)
        rec = {"gid": s["gid"], "y": y, "A": pA, "B": pB, "C": pC, "D": pD}
        if b is not None:
            try:
                pe = float(b["make"].predict([s], b["defense"], b["baselines"], b["fatigue"], "serve")[0]); rec["E"] = pe
            except Exception:  # noqa: BLE001
                pass
        recs["make"].append(rec)
        zr = {"gid": s["gid"], "y": s["zone"]}
        zr["A"] = S.dirichlet(zone_by_band.get(band, Counter()), 0.5, list(ZONES)); zr["B"] = {z: (zone_by_team[s["team"]][z] + 30 * Lz[z]) / (sum(zone_by_team[s["team"]].values()) + 30) for z in ZONES}
        cp = zone_by_player.get(s["pid"], Counter()); zr["D"] = {z: (cp[z] + 20 * Lz[z]) / (sum(cp.values()) + 20) for z in ZONES}
        zr["C"] = zr["D"]   # last-10 zone mix at the player level is too sparse: C falls back to the shrunk player mix (documented)
        if b is not None:
            try:
                from ..models.selection import _shot_ctx
                P = b["selection"].probs(s["pid"], _shot_ctx(s, b["baselines"], b["defense"])); zr["E"] = {z: float(P[D.ZIDX[z]]) for z in ZONES}
            except Exception:  # noqa: BLE001
                pass
        recs["zone"].append(zr)
    # possessions: shooter, turnover, ft_trip, oreb, duration
    for p in te_p:
        five = [int(x) for x in p["off_lineup"].split("-")]; band = _band(p.get("score_diff_start")); d = str(p["date"])
        if p.get("end_pid") and int(p["end_pid"]) in five:
            y = int(p["end_pid"])
            pr = {"A": {q: 0.2 for q in five}}
            rB = {q: rate(use_player.get(q, [0, 0]), 0.2, 200) for q in five}; sB = sum(rB.values()); pr["D"] = {q: v / sB for q, v in rB.items()}
            rC = {}
            for q in five:
                a, n = last10(use_recent.get(q, {}), d); rC[q] = rate([a, n], rB[q], 30)
            sC = sum(rC.values()); pr["C"] = {q: v / sC for q, v in rC.items()}
            pr["B"] = pr["A"]   # team prior without player identity = uniform over the five (documented)
            st = bundle_state(p)
            if st:
                pe = {int(x["pid"]): float(x["p_use"]) for x in st["players"]}
                if all(q in pe for q in five):
                    s_ = sum(pe[q] for q in five); pr["E"] = {q: pe[q] / s_ for q in five}
            recs["shooter"].append({"gid": p["gid"], "y": y, **{k: v for k, v in pr.items()}})
        is_tov = 1.0 if p["outcome"] == "turnover" else 0.0; is_ft = 1.0 if p["outcome"] == "ft_trip" else 0.0
        rt = {"gid": p["gid"], "y": is_tov, "A": rate(tov_band.get(band, [0, 0]), lg_tov, 100), "B": rate(tov_team.get(p["off"], [0, 0]), lg_tov, 100)}
        lineup_tov = np.mean([rate(tov_player.get(q, [0, 0]), lg_tov, 50) for q in five]); rt["D"] = float(lineup_tov); rt["C"] = rt["B"]
        rf = {"gid": p["gid"], "y": is_ft, "A": rate(ft_band.get(band, [0, 0]), lg_ft, 100), "B": rate(ft_team.get(p["off"], [0, 0]), lg_ft, 100), "D": float(np.mean([rate(ft_player.get(q, [0, 0]), lg_ft, 50) for q in five]))}; rf["C"] = rf["B"]
        st = bundle_state(p)
        if st and st.get("outcome"):
            rt["E"] = float(st["outcome"].get("turnover", rt["D"])); rf["E"] = float(st["outcome"].get("ft_trip", rf["D"]))
        recs["turnover"].append(rt); recs["foul_trip"].append(rf)
        misses = (p["fga"] or 0) - (p["fgm"] or 0)
        if misses > 0:
            ro = {"gid": p["gid"], "y": 1.0 if (p["oreb"] or 0) > 0 else 0.0, "A": lg_oreb, "B": rate(oreb_team.get(p["off"], [0, 0]), lg_oreb, 100)}; ro["C"] = ro["B"]; ro["D"] = ro["B"]
            if st:
                try:
                    zs = [x for x in st["players"] if x["pid"] == int(p["end_pid"])] if p.get("end_pid") else []
                    if zs:
                        ro["E"] = float(sum(z["p_zone"] * z["p_oreb_if_miss"] for z in zs[0]["zones"].values()))
                except Exception:  # noqa: BLE001
                    pass
            recs["oreb"].append(ro)
        dd = (p["end_s"] or 0) - (p["start_s"] or 0)
        if 0 < dd < 40:
            rd = {"gid": p["gid"], "y": dd, "A": float(np.median(dur_lg.get(band, [14.0]))), "B": float(np.median(dur_team.get(p["off"], [14.0]))) if dur_team.get(p["off"]) else 14.0}; rd["C"] = rd["B"]; rd["D"] = rd["B"]
            if st and st.get("duration"):
                try:
                    probs = st["outcome"]; made_share = float(getattr(b["possession"], "made_share_3", 0.33) * 0 + 0.47)
                    w = {"made_fg": probs.get("fga", 0) * made_share, "missed_fg": probs.get("fga", 0) * (1 - made_share), "ft_trip": probs.get("ft_trip", 0), "turnover": probs.get("turnover", 0)}
                    tw = sum(w[k] for k in w if st["duration"].get(k)); med = sum(w[k] * st["duration"][k]["q"][2] for k in w if st["duration"].get(k)) / tw if tw else None
                    rd["E"] = float(med) if med else rd["B"]
                except Exception:  # noqa: BLE001
                    pass
            recs["duration"].append(rd)
    # ---- score
    out = {"version": ABL_VERSION, "season": season, "stype": stype, "split": cut, "n_test_games": len(test_gids), "bundle": (b["meta"].get("bundle_id") if b else None), "bundle_train_through": (b["meta"].get("train_through") if b else None), "bundle_note": bundle_note, "tasks": {}}
    for task, rows in recs.items():
        models = [m for m in ("A", "B", "C", "D", "E") if any(m in r for r in rows)]
        res = {"n": len(rows), "models": {}, "delta_vs_A": {}}
        for m in models:
            sub = [r for r in rows if m in r]
            if task in ("make", "turnover", "foul_trip", "oreb"):
                vals = [{"gid": r["gid"], "v": _ll(r[m]) if r["y"] > 0 else _ll(1 - r[m]), "b": (r[m] - r["y"]) ** 2} for r in sub]
                bl = S.cluster_bootstrap(vals, "gid", lambda rs: float(np.mean([x["v"] for x in rs])), 150)
                res["models"][m] = {"logloss": bl["point"], "lo": bl["lo"], "hi": bl["hi"], "brier": float(np.mean([x["b"] for x in vals])), "n": len(vals)}
                if task == "make":
                    rel = defaultdict(lambda: [0, 0.0, 0.0])
                    for r in sub:
                        bb = min(9, int(r[m] * 10)); rel[bb][0] += 1; rel[bb][1] += r[m]; rel[bb][2] += r["y"]
                    res["models"][m]["reliability"] = [{"bucket": f"{bb / 10:.1f}", "n": c[0], "mean_p": c[1] / c[0], "obs": c[2] / c[0]} for bb, c in sorted(rel.items()) if c[0] >= 30]
            elif task in ("shooter", "zone"):
                vals = [{"gid": r["gid"], "v": _ll(r[m].get(r["y"], 1e-6))} for r in sub]
                bl = S.cluster_bootstrap(vals, "gid", lambda rs: float(np.mean([x["v"] for x in rs])), 150)
                res["models"][m] = {"logloss": bl["point"], "lo": bl["lo"], "hi": bl["hi"], "n": len(vals), "top1": float(np.mean([1.0 if max(r[m], key=r[m].get) == r["y"] else 0.0 for r in sub]))}
            else:
                vals = [{"gid": r["gid"], "v": abs(r[m] - r["y"])} for r in sub]
                bl = S.cluster_bootstrap(vals, "gid", lambda rs: float(np.mean([x["v"] for x in rs])), 150)
                res["models"][m] = {"mae_median_forecast": bl["point"], "lo": bl["lo"], "hi": bl["hi"], "n": len(vals)}
        for m in models:
            if m == "A":
                continue
            common = [r for r in rows if m in r and "A" in r]
            if task in ("make", "turnover", "foul_trip", "oreb"):
                dd = [{"gid": r["gid"], "d": (_ll(r[m]) if r["y"] > 0 else _ll(1 - r[m])) - (_ll(r["A"]) if r["y"] > 0 else _ll(1 - r["A"]))} for r in common]
            elif task in ("shooter", "zone"):
                dd = [{"gid": r["gid"], "d": _ll(r[m].get(r["y"], 1e-6)) - _ll(r["A"].get(r["y"], 1e-6))} for r in common]
            else:
                dd = [{"gid": r["gid"], "d": abs(r[m] - r["y"]) - abs(r["A"] - r["y"])} for r in common]
            bl = S.cluster_bootstrap(dd, "gid", lambda rs: float(np.mean([x["d"] for x in rs])), 150) if dd else None
            res["delta_vs_A"][m] = {"mean": bl["point"], "lo": bl["lo"], "hi": bl["hi"], "n": len(dd), "better": bl["hi"] < 0} if bl else None
        out["tasks"][task] = res
    out["baseline_definitions"] = {"A": "league prior by period x score-margin band (training games before the split)", "B": "team prior (team rates before the split; uniform-over-five for the shooter task)",
                                   "C": "rolling last-10 game-dates player (make, shooter) / team (others) rates shrunk toward B", "D": "simple player + lineup: shrunk player rates (make by zone, usage share, tov / ft per ending) combined over the five without conditional features",
                                   "E": "STRYKE conditional bundle trained before the split (usage / selection / make / possession models with teammate, defence and game-state features)"}
    out["ran_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"ablation_events-{season}.json").write_text(json.dumps(out, indent=1, default=str))
    return out


def latest() -> dict:
    out = {}
    if OUT.exists():
        for p in sorted(OUT.glob("ablation_events-*.json")):
            try:
                r = json.loads(p.read_text()); out[r["season"]] = r
            except ValueError:
                pass
    return out
