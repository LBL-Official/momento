"""FASTPUCK goal-shock study: measurements from the engine's own recordings (stdlib, read-only on $NHL_DATA/bot).

Inputs : tape/YYYYMMDD.jsonl (1 Hz per live game), decisions.jsonl, ledger.jsonl.
Outputs: out/*.csv + out/manifest.json. Resolution is the tape's 1 s (Kalshi public REST): sub-second claims are not supported by this data.
Lead/lag uses OUR receipt clock: Pinnacle = ingestor receipt `rt`, ESPN = poll that first showed the score, Kalshi = tape row time.
Groups: A = shock followed (<=180 s) by an ESPN-confirmed TARGET_DOG_1_TO_2; B_* = every other shock, split by what ESPN showed (favourite 1->2, dog takes lead,
tie, other goal, or no goal: red card / non-goal move / false positive). Nothing is filtered by outcome; false positives stay in.
"""
from __future__ import annotations
import csv, glob, json, os, statistics, subprocess, time
from pathlib import Path

DATA = Path(os.environ.get("NHL_DATA", Path.home() / "MomentoArchive/divergence/nhl")) / "bot"
OUT = Path(__file__).resolve().parent / "out"
OFFSETS = [-30, -10, -5, 0, 1, 2, 5, 10, 30, 60]
KALSHI_MOVE_C = 3
THRESHOLDS = [3, 5, 7]


def rows(path):
    try:
        for line in open(path):
            try:
                yield json.loads(line)
            except ValueError:
                pass
    except OSError:
        return


def load():
    tape = {}
    for p in sorted(glob.glob(str(DATA / "tape/*.jsonl"))):
        for r in rows(p):
            tape.setdefault(r["ev"], []).append(r)
    for v in tape.values():
        v.sort(key=lambda r: r["t"])
    return tape, list(rows(DATA / "decisions.jsonl")), list(rows(DATA / "ledger.jsonl"))


def mid(q):
    return None if not q or q["b"] <= 0 or q["a"] <= q["b"] else (q["a"] + q["b"]) / 2


def at(series, t):
    best = None
    for r in series:
        if r["t"] <= t:
            best = r
        else:
            break
    return best


def first_kalshi_move(series, side, t0, base):
    for r in series:
        if r["t"] >= t0:
            m = mid(r["k"].get(side))
            if m is not None and base is not None and abs(m - base) >= KALSHI_MOVE_C:
                return r["t"]
    return None


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def dump(name, data):
    with open(OUT / name, "w", newline="") as f:
        if data:
            keys = list(dict.fromkeys(k for r in data for k in r))
            w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(data)


def group_of(goal):
    if goal is None:
        return "B_NO_GOAL"
    return {"TARGET_DOG_1_TO_2": "A_TARGET", "FAV_1_TO_2": "B_FAV_1_TO_2", "DOG_TAKES_LEAD": "B_DOG_TAKES_LEAD", "TIES": "B_TIES"}.get(goal["category"], "B_OTHER_GOAL")


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return None if not xs else round(xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))], 1)


def evidence(dec, led):
    """The success table, per shock cohort (3/5/7 pp kept separate) and for ESPN-confirmed target events, from actual observations only."""
    res = [d for d in dec if d["kind"] == "SHOCK_RESOLVED"]
    shocks = {(d["game"], d["side"]): d for d in dec if d["kind"] == "PIN_SHOCK"}
    sent = [d for d in dec if d["kind"] == "BUY_NO_SENT"]
    marks = [d for d in dec if d["kind"] == "MARKOUT"]
    rows = []
    for name, sel in (("shock>=3pp", lambda d: d["delta_pp"] >= 3), ("shock>=5pp", lambda d: d["delta_pp"] >= 5), ("shock>=7pp", lambda d: d["delta_pp"] >= 7), ("underdog shock>=5pp", lambda d: d["is_underdog"] and d["delta_pp"] >= 5)):
        g = [d for d in res if sel(d)]
        moved = [d for d in g if d["kalshi_moved"]]
        lead = [d["kalshi_minus_pin_ms"] for d in moved]
        rows.append({"cohort": name, "shocks": len(g), "kalshi_moved_pct": round(100 * len(moved) / len(g), 1) if g else None, "pinnacle_first_pct": round(100 * sum(1 for x in lead if x >= 0) / len(lead), 1) if lead else None,
                     "lead_ms_p25": pct(lead, .25), "lead_ms_median": pct(lead, .5), "lead_ms_p75": pct(lead, .75), "divergence_pp_median": pct([d["div_pp_at_detect"] for d in g], .5),
                     "postonly_possible_pct": round(100 * sum(1 for d in g if d.get("postonly_policy_c_cents") is not None) / len(g), 1) if g else None, "traded": sum(1 for d in g if d["traded"])})
    ex = {"signal_to_send_ms_median": pct([d.get("signal_to_send_ms") for d in sent], .5), "order_ack_ms_median": pct([d.get("ack_ms") for d in sent], .5), "demo_orders": len(sent),
          "sim_orders": len(led), "sim_fill_rate_pct": round(100 * sum(1 for r in led if r["sim_filled"] > 0) / len(led), 1) if led else None}
    for h in (10, 30, 60):
        v = [round(m["no_mid"] * 100 - m["bid_c"], 2) for m in marks if m["h"] == h and m.get("no_mid") is not None and m.get("bid_c")]
        ex[f"markout_{h}s_c_median"] = pct(v, .5); ex[f"markout_{h}s_n"] = len(v)
    pol = {}
    for r in led:
        for k, v in r["policies"].items():
            if r["sim_filled"] > 0: pol.setdefault(k, []).append(v["net_pnl_c"])
    for k, v in pol.items(): ex[f"net_pnl_c_{k}_mean"] = round(sum(v) / len(v), 2); ex[f"net_pnl_c_{k}_n"] = len(v)
    return rows, ex


def main():
    tape, dec, led = load()
    OUT.mkdir(exist_ok=True)
    cat = [d for d in dec if d["kind"] == "SCORE_CHANGE"]
    dump("event_catalog.csv", [{"game": d["game"], "espn_seen_ts": d["espn_seen_ts"], "category": d["category"], "underdog": d.get("underdog"), "scorer": d.get("scorer"),
                                "from": d["from"], "to": d["to"], "period": d["period"], "remaining_s": d["remaining_s"], "dog_lead_before": d.get("dog_lead_before"),
                                "dog_lead_after": d.get("dog_lead_after"), "pin_fair_home_at_seen": d.get("pin_fair_home"), "pin_age_s": d.get("pin_age_s")} for d in cat])
    shocks = [d for d in dec if d["kind"] == "PIN_SHOCK"]
    ll, ob, mc = [], [], []
    for s in shocks:
        series = tape.get(s["game"], [])
        if not series:
            continue
        ev, team = s["game"], s["side"]
        side = "home" if ev.endswith(team) else "away"
        t_pin = s["pin_rt"] or s["ts"]
        row0 = at(series, t_pin) or series[0]
        base = mid(row0["k"].get(side))
        t_k = first_kalshi_move(series, side, t_pin, base)
        goal = next((c for c in cat if c["game"] == ev and -5 <= c["espn_seen_ts"] - t_pin <= 180), None)
        grp = group_of(goal)
        q0 = row0["k"].get(side) or {}
        later = lambda dt: (lambda r: None if not r else mid(r["k"].get(side)))(at(series, t_pin + dt))
        ll.append({"game": ev, "team": team, "is_underdog": s["is_underdog"], "group": grp, "delta_pp": round(s["delta_pp"], 2), "t_pin_rt": t_pin,
                   "t_kalshi_move": t_k, "kalshi_minus_pin_s": None if t_k is None else round(t_k - t_pin, 2), "t_espn_seen": goal and goal["espn_seen_ts"],
                   "espn_minus_pin_s": goal and round(goal["espn_seen_ts"] - t_pin, 2), "espn_category": goal and goal["category"],
                   "pin_first": None if t_k is None else (t_k >= t_pin), "kalshi_never_moved_in_tape": t_k is None})
        mc.append({"game": ev, "team": team, "group": grp, "is_underdog": s["is_underdog"], "delta_pp": round(s["delta_pp"], 2), "ge5": s.get("ge5"), "ge7": s.get("ge7"),
                   "spread_before": (q0["a"] - q0["b"]) if q0 else None, "bid_depth_before": q0.get("bs"), "ask_depth_before": q0.get("as"),
                   "mid_before": base, "mid_plus_10s": later(10), "mid_plus_30s": later(30), "mid_plus_60s": later(60),
                   "kalshi_minus_pin_s": None if t_k is None else round(t_k - t_pin, 2), "period": s["period"], "remaining_s": s["remaining_s"]})
        for off in OFFSETS:
            r = at(series, t_pin + off)
            if r:
                q = r["k"].get(side) or {}
                ob.append({"game": ev, "team": team, "group": grp, "offset_s": off, "bid": q.get("b"), "ask": q.get("a"), "bid_sz": q.get("bs"), "ask_sz": q.get("as"),
                           "mid": mid(q), "spread": None if not q else q["a"] - q["b"], "pin_fair_home": (r.get("pin") or {}).get("p_home")})
    for grp in sorted({m["group"] for m in mc}):
        g = [m for m in mc if m["group"] == grp]
        mc.append({"game": "SUMMARY", "team": "", "group": grp, "n": len(g), "delta_pp": med([m["delta_pp"] for m in g]), "spread_before": med([m["spread_before"] for m in g]),
                   "bid_depth_before": med([m["bid_depth_before"] for m in g]), "kalshi_minus_pin_s": med([m["kalshi_minus_pin_s"] for m in g])})
    dump("pinnacle_kalshi_lead_lag.csv", ll)
    dump("orderbook_response.csv", ob)
    dump("matched_control_comparison.csv", mc)
    # detector metrics at the research thresholds: a true positive = underdog shock followed (<=180 s) by an ESPN-confirmed target goal
    gd = []
    for thr in THRESHOLDS:
        sel = [r for r in ll if r["is_underdog"] and r["delta_pp"] >= thr]
        tp = [r for r in sel if r["group"] == "A_TARGET"]
        gd.append({"threshold_pp": thr, "underdog_shocks": len(sel), "true_positive": len(tp), "false_positive": len(sel) - len(tp),
                   "precision": round(len(tp) / len(sel), 3) if sel else None, "target_events_total": sum(1 for c in cat if c["category"] == "TARGET_DOG_1_TO_2"),
                   "recall": round(len(tp) / max(1, sum(1 for c in cat if c["category"] == "TARGET_DOG_1_TO_2")), 3),
                   "median_espn_minus_pin_s_on_tp": med([r["espn_minus_pin_s"] for r in tp]), "median_kalshi_minus_pin_s_on_tp": med([r["kalshi_minus_pin_s"] for r in tp])})
    dump("goal_detector_metrics.csv", gd)
    # divergence + execution
    dv, ex, mk = [], [], []
    for d in dec:
        if d["kind"] in ("SHADOW_BUY_NO", "BUY_NO"):
            dv.append({"game": d["game"] if "game" in d else d.get("ticker"), "signal_ts": d["signal_ts"], "fair_no": d["fair_no"], "div_pp": d["div_pp"], "gross_c": d["gross_c"], "net_est_c": d["net_est_c"],
                       "max_bid_c": d["max_bid_c"], "A_join": d["quotes"]["A_join"], "B_improve": d["quotes"]["B_improve"], "C_cap": d["quotes"]["C_cap"], "policy": d["policy"], "bid_c": d["no_bid_c"],
                       "no_bid": d["book"]["no_bid"], "no_ask": d["book"]["no_ask"], "demo_orders": d["demo_orders"]})
        if d["kind"] == "MISSED":
            dv.append({"game": d["game"], "missed_reason": d["reason"], "fair_no": d.get("fair_no"), "div_pp": d.get("div") and d["div"] * 100, "max_bid_c": d.get("max_bid_c")})
    for r in led:
        ex.append({"game": r["game"], "entry_no_c": r["entry_no_c"], "ordered": r["ordered"], "sim_filled": r["sim_filled"], "cancel_reason": (r.get("cancel") or {}).get("reason"),
                   "demo_fill": r.get("demo_fill")})
        row = {"game": r["game"], "underdog_won": r["underdog_won"], "final": r["final"], "entry_no_c": r["entry_no_c"], "sim_filled": r["sim_filled"], "hold_net_pnl_c": r["hold_net_pnl_c"]}
        for k, v in r["policies"].items():
            row[f"net_pnl_c_{k}"] = v["net_pnl_c"]
        for m in r.get("markouts") or []:
            row[f"no_mid_{int(m['h'])}s"] = m.get("no_mid")
        mk.append(row)
    dump("divergence_events.csv", dv); dump("maker_execution_replay.csv", ex); dump("markouts_and_settlement.csv", mk)
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=Path(__file__).parent).stdout.strip()
    except Exception:
        sha = None
    ev_rows, ex = evidence(dec, led)
    dump("evidence_table.csv", ev_rows)
    (OUT / "evidence_execution.json").write_text(json.dumps(ex, indent=1))
    summary = {"generated": time.time(), "git": sha, "events": len(cat), "target_dog_1_to_2": sum(1 for c in cat if c["category"] == "TARGET_DOG_1_TO_2"), "pin_shocks": len(shocks),
               "ledger_rows": len(led), "tape_games": len(tape), "tape_rows": sum(len(v) for v in tape.values())}
    (OUT / "manifest.json").write_text(json.dumps(summary, indent=1))
    lead = [r["kalshi_minus_pin_s"] for r in ll if r["kalshi_minus_pin_s"] is not None and r["group"] == "A_TARGET"]
    print(json.dumps(summary), "| A_TARGET kalshi_minus_pin_s median:", med(lead))


if __name__ == "__main__":
    main()
