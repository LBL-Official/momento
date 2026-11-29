#!/usr/bin/env python3
"""Read-only: web/decision_coverage.json = DECISION COVERAGE per game of the current slate.
Decisions seen (timeout store, in scope = ELIGIBLE, not retracted, TIMEOUT/END_Q1-3: the same set as ingame_chain worker.decision_set / cellrun decisions.in_scope),
vs the Mac fresh64 store (first FORECAST row per decision), the hz-1 shadow copy (slate.json only: latest decision per game + history flags, no write times)
and the in-game chain (LADDER or SKIP rows). Latency = write time minus T_d (T_d = first receipt + 30 s). No Kalshi, no outcome, no order, no network.
Self-check: python3 bin/decision_coverage_data.py --selftest   (logic tests: tests/test_decision_coverage.py)
Stdlib only; atomic write; sqlite opened mode=ro (WAL-aware), falling back to immutable=1."""
import glob, json, os, re, sqlite3, statistics, sys, time

HOME = os.path.expanduser("~")
A = os.path.join(HOME, "MomentoArchive")
TF_DB = os.path.join(A, "machine-timeoutflow", "timeoutflow.sqlite")
F64 = os.path.join(A, "machine-cellrun-fresh64")
HZ1 = os.path.join(A, "machine-cellrun-fresh64-hz1")
CHAIN = os.path.join(A, "machine-markets", "ingame_chain", "rows.jsonl")
MKT_COV = os.path.join(A, "machine-markets", "mktforecast", "coverage.json")
MON_GLOB = os.path.join(HOME, "Desktop", "Momento-machine-v1", "docs", "v1", "evidence", "timeout_coverage", "*.json")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "decision_coverage.json")
NS = 10**9
LATENCY_S = 30                       # cellrun LATENCY_S: T_d = first_receipt + 30 s
def n_computed(cnt):
    """Cells that were computed: FORECAST plus MARKET_INFORMED (L5 route, ADDENDUM_100; Kalshi-derived, excluded from votes but computed, not pending). Unknown status keys are ignored, never an error."""
    cnt = cnt or {}
    return (cnt.get("FORECAST", 0) or 0) + (cnt.get("MARKET_INFORMED", 0) or 0)


RED_S = 120                          # pending longer than this after T_d -> red
WINDOW_H = 14                        # games with a trigger in the last 14 h are the current slate
LIVE_QUIET_S = 2400                  # no trigger for 40 min -> "final?" (heuristic; no game-status feed is read)
IN_SCOPE = ("TIMEOUT", "END_Q1", "END_Q2", "END_Q3")


# ---------- pure logic (tested) ----------
def classify(t_d_ns, done_ns, now_ns, red_s=RED_S):
    """state: DONE (done_ns set) | WAITING (T_d not reached yet) | PENDING. latency_s only when DONE; age_s only when PENDING; red = pending more than red_s after T_d."""
    if done_ns is not None:
        return {"state": "DONE", "latency_s": round((done_ns - t_d_ns) / NS, 1), "age_s": None, "red": False}
    if now_ns < t_d_ns:
        return {"state": "WAITING", "latency_s": None, "age_s": 0.0, "red": False}
    age = (now_ns - t_d_ns) / NS
    return {"state": "PENDING", "latency_s": None, "age_s": round(age, 1), "red": age > red_s}


def lat_stats(vals):
    v = [x for x in vals if x is not None]
    return {"n": len(v), "median_s": round(statistics.median(v), 1) if v else None, "max_s": round(max(v), 1) if v else None}


def decision_view(d, f64, hz, ch, now_ns, obs=None):
    """d: trigger dict (T_d_ns). f64: {'first_forecast_ns',...} or None (old write-time method, fallback only). hz: {'computed':bool} or None.
    obs: {'mac': ts_ns|None, 'hz1': ts_ns|None} = first non-baseline FIRST_FORECAST events of the forecast observer (10 s polling; hz-1 ~30 s resolution).
    Mac time = observer event, else the fresh64 write time (decisions older than the observer). A decision is PENDING overall when neither host has FORECAST cells."""
    obs = obs or {}
    t = d["T_d_ns"]
    mac_ns = obs.get("mac") if obs.get("mac") is not None else (f64 or {}).get("first_forecast_ns")
    mac = classify(t, mac_ns, now_ns)
    mac["source"] = "observer" if obs.get("mac") is not None else ("write_time" if mac_ns is not None else None)
    chain = classify(t, (ch or {}).get("recorded_at_ns"), now_ns)
    hz_ns = obs.get("hz1")
    hz1 = classify(t, hz_ns, now_ns)
    hz_done = bool(hz_ns is not None or (hz and hz.get("computed")))
    hz1["computed"] = hz_done
    hz1["observed"] = hz_ns is not None
    if mac_ns is not None and hz_ns is not None:
        earliest = "mac" if mac_ns <= hz_ns else "hz1"
    elif mac_ns is not None:
        earliest = "mac"
    elif hz_done:
        earliest = "hz1"
    else:
        earliest = None
    if earliest == "mac":
        comp = {"state": "DONE", "latency_s": mac["latency_s"], "age_s": None, "red": False}
    elif earliest == "hz1":
        comp = {"state": "DONE", "latency_s": hz1["latency_s"], "age_s": None, "red": False}
    else:
        comp = classify(t, None, now_ns)
    return {"mac": mac, "hz1": hz1, "hz1_computed": hz_done, "earliest": earliest, "compute": comp, "chain": chain,
            "red": bool(comp["red"] or chain["red"])}


def summarize(views):
    comp = [v["compute"]["latency_s"] for v in views if v["compute"]["state"] == "DONE"]
    hzl = [v["hz1"]["latency_s"] for v in views if v["hz1"]["state"] == "DONE"]
    mac = [v["mac"]["latency_s"] for v in views if v["mac"]["state"] == "DONE"]
    chn = [v["chain"]["latency_s"] for v in views if v["chain"]["state"] == "DONE"]
    pend = [v["compute"]["age_s"] for v in views if v["compute"]["state"] == "PENDING"] + [v["chain"]["age_s"] for v in views if v["chain"]["state"] == "PENDING"]
    return {"seen": len(views),
            "computed": sum(v["compute"]["state"] == "DONE" for v in views),
            "mac_computed": sum(v["mac"]["state"] == "DONE" for v in views),
            "hz1_computed": sum(v["hz1_computed"] for v in views),
            "chain_done": sum(v["chain"]["state"] == "DONE" for v in views),
            "compute_pending": sum(v["compute"]["state"] == "PENDING" for v in views),
            "chain_pending": sum(v["chain"]["state"] == "PENDING" for v in views),
            "lat_mac": lat_stats(mac), "lat_hz1": lat_stats(hzl), "lat_chain": lat_stats(chn), "lat_compute": lat_stats(comp),
            "oldest_pending_s": max(pend) if pend else None,
            "red": any(v["red"] for v in views)}


# ---------- readers (tolerant) ----------
def jload(p):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return None


def tail_lines(path, stop_ns, chunk=4 << 20):
    """Yield raw lines newest-first until a line whose recorded_at_ns < stop_ns is met (file is append-ordered)."""
    pat = re.compile(rb'"recorded_at_ns":(\d+)')
    try:
        f = open(path, "rb")
    except OSError:
        return
    with f:
        size = f.seek(0, 2); pos = size; carry = b""
        while pos > 0:
            n = min(chunk, pos); pos -= n; f.seek(pos)
            buf = f.read(n) + carry
            parts = buf.split(b"\n")
            carry = parts[0] if pos > 0 else b""
            for ln in reversed(parts[1:] if pos > 0 else parts):
                if not ln.strip():
                    continue
                m = pat.search(ln)
                if m and int(m.group(1)) < stop_ns:
                    return
                yield ln


def read_triggers(since_ns):
    uri = "file:%s?mode=ro" % os.path.abspath(TF_DB)
    q = ("select trigger_id, game_id, trigger_type, period, clock_ms, score_home, score_away, team, first_receipt_ns, eligibility, kind, parent_trigger_id "
         "from triggers where first_receipt_ns>=? order by game_id, first_receipt_ns")
    err = None
    for u in (uri, uri + "&immutable=1"):
        try:
            c = sqlite3.connect(u, uri=True, timeout=2)
            try:
                c.row_factory = sqlite3.Row
                rows = [dict(r) for r in c.execute(q, (since_ns,))]
                retr = {r[0] for r in c.execute("select parent_trigger_id from triggers where kind='RETRACTION' and parent_trigger_id is not null")}
                return rows, retr, None
            finally:
                c.close()
        except Exception as e:
            err = repr(e)[:160]
    return [], set(), err


HZ1_TRIG = os.path.join(A, "machine-feeds", "hz1_triggers.sqlite")
HZ1_CAPTURE_START = "22:02:55Z"                     # hz-1 native capture/follower start: games in progress then are partial
CLEAN_FROM_NS = 1795989600 * NS                      # tip >= 2026-11-29T22:00:00Z = clean test of hz-1 native capture
OBS = os.path.join(A, "machine-feeds", "forecast_observed.jsonl")
OBS_HB = os.path.join(A, "machine-feeds", "run", "forecast_observer_heartbeat.json")
COVMON_LATEST = os.path.join(A, "machine-coverage", "COVERAGE_latest.json")
COVMON_GLOB = os.path.join(HOME, "Desktop", "Momento-machine-v1", "docs", "v1", "evidence", "timeout_coverage", "COVERAGE_*.json")


def read_observer(want, path=OBS):
    """{decision_id: {'mac': ts, 'hz1': ts}} first non-baseline FIRST_FORECAST per host; {decision_id: {'mac_base':True,...}} marks baseline-only sightings."""
    out = {}
    try:
        with open(path, "rb") as f:
            for ln in f:
                if b"FIRST_FORECAST" not in ln:
                    continue
                try:
                    r = json.loads(ln)
                except Exception:
                    continue
                did, host = r.get("decision_id"), r.get("host")
                if did not in want or r.get("event") != "FIRST_FORECAST" or host not in ("mac", "hz1"):
                    continue
                o = out.setdefault(did, {})
                if r.get("baseline"):
                    o[host + "_base"] = True
                else:
                    ts = int(r["ts_ns"])
                    if o.get(host) is None or ts < o[host]:
                        o[host] = ts
    except OSError:
        pass
    return out


def in_scope_ids(rows, retracted):
    """{game: {trigger_id: type}} of the in-scope decision set (ELIGIBLE, not retracted, TIMEOUT/END_Q1-3)."""
    out = {}
    for t in rows:
        if t.get("kind") == "TRIGGER" and t.get("trigger_type") in IN_SCOPE and t.get("eligibility") == "ELIGIBLE" and t["trigger_id"] not in retracted:
            out.setdefault(t["game_id"], {})[t["trigger_id"]] = t["trigger_type"]
    return out


def compare_hosts(mac_ids, hz_ids):
    """Per-host detection counts by type and the ids seen on one host only."""
    def cnt(m):
        c = {k: 0 for k in IN_SCOPE}
        for ty in m.values():
            c[ty] += 1
        return c
    return {"mac": cnt(mac_ids), "hz1": cnt(hz_ids), "only_mac": sorted(set(mac_ids) - set(hz_ids)), "only_hz1": sorted(set(hz_ids) - set(mac_ids))}


def read_hz1_triggers(path=HZ1_TRIG):
    """Same URI pattern as the coverage monitor / tfreader: mode=ro&immutable=1 (the file is atomically replaced). -> (rows, retracted, err)"""
    try:
        c = sqlite3.connect("file:%s?mode=ro&immutable=1" % os.path.abspath(path), uri=True, timeout=2)
        try:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute("select trigger_id, game_id, trigger_type, kind, eligibility, first_receipt_ns from triggers")]
            retr = {r[0] for r in c.execute("select parent_trigger_id from triggers where kind='RETRACTION' and parent_trigger_id is not null")}
            return rows, retr, None
        finally:
            c.close()
    except Exception as e:
        return [], set(), repr(e)[:120]


def build(now_ns=None):
    now_ns = now_ns or time.time_ns()
    errors = []
    since = now_ns - WINDOW_H * 3600 * NS
    trig, retracted, err = read_triggers(since)
    if err:
        errors.append("timeoutflow: " + err)
    types_seen = sorted({t["trigger_type"] for t in trig if t["kind"] == "TRIGGER" and t["trigger_type"]})
    decs, excl = {}, {}
    for t in trig:
        if t["kind"] != "TRIGGER":
            continue
        g = t["game_id"]
        if t["trigger_type"] in IN_SCOPE and t["eligibility"] == "ELIGIBLE" and t["trigger_id"] not in retracted:
            t["T_d_ns"] = int(t["first_receipt_ns"]) + LATENCY_S * NS
            decs.setdefault(g, []).append(t)
        else:
            excl.setdefault(g, []).append(t["eligibility"] if t["trigger_id"] not in retracted else "RETRACTED")
    last_trig = {}
    for t in trig:
        last_trig[t["game_id"]] = max(last_trig.get(t["game_id"], 0), int(t["first_receipt_ns"] or 0))

    # names + games that started without any trigger
    names, cov_games = {}, {}
    mc = jload(MKT_COV) or {}
    cg = mc.get("games") or []
    for g in (cg.values() if isinstance(cg, dict) else cg):
        if g.get("gid"):
            cov_games[g["gid"]] = g
            a, _, h = (g.get("game") or "").partition("@")
            names[g["gid"]] = (a, h)
    f64s = jload(os.path.join(F64, "slate.json")) or {}
    hz = jload(os.path.join(HZ1, "slate.json")) or {}
    for src in (f64s, hz):
        for g in src.get("games", []):
            if g.get("away") and g.get("home"):
                names[g["game"]] = (g["away"], g["home"])
    hz_rows, hz_retr, hz_err = read_hz1_triggers()
    if hz_err:
        errors.append("hz1 triggers: " + hz_err)
    hz_ids = in_scope_ids([t for t in hz_rows if int(t["first_receipt_ns"] or 0) >= since], hz_retr)
    gids = set(decs) | set(excl) | set(hz_ids)
    for gid, g in cov_games.items():                      # started (cutoff = tip - 15 min, +15 min) but no trigger yet
        co = (g.get("cutoff") or {}).get("ns")
        if co and now_ns >= co + 900 * NS and now_ns <= co + WINDOW_H * 3600 * NS:
            gids.add(gid)

    # Mac fresh64: first FORECAST row per decision (forecasts.jsonl) + record rows / counts (slates.jsonl)
    want = {t["trigger_id"] for v in decs.values() for t in v}
    f64 = {}
    for ln in tail_lines(os.path.join(F64, "forecasts.jsonl"), since):
        if b'"status":"forecast"' not in ln:
            continue
        try:
            b = json.loads(ln)["body"]
        except Exception:
            continue
        did = b.get("decision_id")
        if did in want and b.get("status") == "forecast":
            r = f64.setdefault(did, {"first_forecast_ns": None, "first_rev_ns": None, "counts": None, "n_rev": 0})
            ts = int(b.get("recorded_at_ns") or 0)
            if ts and (r["first_forecast_ns"] is None or ts < r["first_forecast_ns"]):
                r["first_forecast_ns"] = ts
    for ln in tail_lines(os.path.join(F64, "slates.jsonl"), since):
        try:
            b = json.loads(ln)["body"]
        except Exception:
            continue
        did = b.get("decision_id")
        if did not in want:
            continue
        r = f64.setdefault(did, {"first_forecast_ns": None, "first_rev_ns": None, "counts": None, "n_rev": 0})
        ts = int(b.get("recorded_at_ns") or 0)
        r["n_rev"] += 1
        if r["first_rev_ns"] is None or ts < r["first_rev_ns"]:
            r["first_rev_ns"] = ts
        if r.get("_cts", 0) <= ts:                      # latest revision's counts
            r["_cts"] = ts; r["counts"] = b.get("run_state_counts")
        fc = n_computed(b.get("run_state_counts"))
        if fc and ts and (r["first_forecast_ns"] is None or ts < r["first_forecast_ns"]):
            r["first_forecast_ns"] = ts                 # a revision with FORECAST cells is also a write of a forecast
    for g in f64s.get("games", []):                    # latest decision per game (slate.json) fills a gap when the jsonl tail has no row yet
        did = g.get("decision_id")
        if did in want and did not in f64:
            f64[did] = {"first_forecast_ns": None, "first_rev_ns": None, "counts": g.get("run_state_counts"), "n_rev": 0, "from_slate_json": True}
    # hz-1: slate.json only (latest decision counts + history flags); no write times
    hzd, hz_mode = {}, ("slate.json only: latest decision per game plus history flags, no write times" if hz.get("games") else "unavailable")
    for g in hz.get("games", []):
        for h in g.get("history") or []:
            hzd[h.get("decision_id")] = {"computed": bool(h.get("complete") and (h.get("n_members") or 0) > 0), "n_members": h.get("n_members")}
        cnt = g.get("run_state_counts") or {}
        hzd[g.get("decision_id")] = {"computed": n_computed(cnt) > 0, "counts": cnt, "latest": True}
    for did in (HZ1,):
        for extra in ("slates.jsonl", "forecasts.jsonl"):
            if os.path.exists(os.path.join(did, extra)):
                hz_mode += "; %s present but not read (add reader)" % extra
    obs = read_observer(want)
    for did, o in obs.items():                          # baseline-only sighting: computed, time unknown
        if o.get("hz1_base") and did not in hzd:
            hzd[did] = {"computed": True, "n_members": None}
        elif o.get("hz1_base"):
            hzd[did]["computed"] = True
    # chain rows (small file)
    chain = {}
    try:
        with open(CHAIN, "rb") as f:
            for ln in f:
                if b'"key"' not in ln:
                    continue
                try:
                    b = json.loads(ln)["body"]
                except Exception:
                    continue
                if b.get("trigger_id") in want:
                    chain[b["trigger_id"]] = {"recorded_at_ns": int(b["recorded_at_ns"]), "status": b.get("status"), "reason": b.get("reason")}
    except OSError as e:
        errors.append("chain: " + repr(e)[:100])

    games, all_views = [], []
    for gid in sorted(gids):
        a, h = names.get(gid, (None, None))
        rows, views = [], []
        for t in decs.get(gid, []):
            f, hh, c = f64.get(t["trigger_id"]), hzd.get(t["trigger_id"]), chain.get(t["trigger_id"])
            v = decision_view(t, f, hh, c, now_ns, {k: (obs.get(t['trigger_id']) or {}).get(k) for k in ('mac', 'hz1')})
            views.append(v)
            cnt = (f or {}).get("counts") or {}
            rows.append({"id": t["trigger_id"], "type": t["trigger_type"], "period": t["period"], "clock_ms": t["clock_ms"],
                         "score": [t["score_away"], t["score_home"]], "t_d_ns": t["T_d_ns"],
                         "mac": {**v["mac"], "recorded": f is not None, "cells": {"forecast": cnt.get("FORECAST", 0), "market_informed": cnt.get("MARKET_INFORMED", 0), "pending_compute": cnt.get("PENDING_COMPUTE", 0),
                                 "unavailable": cnt.get("UNAVAILABLE", 0), "not_run": cnt.get("NOT_RUN_NOT_RUNNABLE", 0) + cnt.get("NOT_RUN_PENDING_OWNER", 0)},
                                 "first_record_latency_s": round((f["first_rev_ns"] - t["T_d_ns"]) / NS, 1) if f and f.get("first_rev_ns") else None},
                         "hz1": {**v["hz1"], "latest": bool(hh and hh.get("latest")), "cells": (hh or {}).get("counts"), "missing": hh is None and not v["hz1"]["computed"]},
                         "earliest": v["earliest"], "compute": v["compute"],
                         "chain": {**v["chain"], "status": (chain.get(t["trigger_id"]) or {}).get("status"), "reason": (chain.get(t["trigger_id"]) or {}).get("reason")},
                         "red": v["red"]})
        s = summarize(views)
        lt = last_trig.get(gid)
        quiet = (now_ns - lt) / NS if lt else None
        status = "live" if (lt is None or quiet <= LIVE_QUIET_S) else "final?"
        cmp_ = compare_hosts({t["trigger_id"]: t["trigger_type"] for t in decs.get(gid, [])}, hz_ids.get(gid, {}))
        co = (cov_games.get(gid, {}).get("cutoff") or {}).get("ns")
        cmp_["clean_test"] = bool(co and co + 900 * NS >= CLEAN_FROM_NS)
        cmp_["hz1_available"] = hz_err is None
        games.append({"gid": gid, "detect": cmp_, "away": a, "home": h, "status": status, "last_trigger_age_s": round(quiet, 1) if quiet is not None else None,
                      "excluded": {k: excl.get(gid, []).count(k) for k in set(excl.get(gid, []))}, "summary": s, "decisions": rows})
        all_views += views
    games.sort(key=lambda g: (g["status"] != "live", g["gid"]))
    # coverage monitor (V1 chat) if present
    mon = None
    fl = [COVMON_LATEST] if os.path.exists(COVMON_LATEST) else sorted(glob.glob(COVMON_GLOB))[-1:]
    mj = jload(fl[-1]) if fl else None
    if mj and mj.get("schema", "").startswith("timeout_coverage-") and isinstance(mj.get("games"), list):
        byg = {x.get("game_id"): x.get("all") or {} for x in mj["games"]}
        for g in games:
            a = byg.get(g["gid"])
            if a:
                g["monitor"] = {"expected": a.get("expected"), "detected": a.get("detected"), "in_scope": a.get("in_scope")}
        sm = mj.get("summary") or {}
        mon = {"path": fl[-1], "generated_utc": mj.get("generated_utc"), "age_s": round(time.time() - os.path.getmtime(fl[-1]), 1),
               "finished": {"n_games": (sm.get("finished_games") or {}).get("n_games"), **((sm.get("finished_games") or {}).get("all") or {})},
               "all_incl_live": {"n_games": (sm.get("all_games_incl_live") or {}).get("n_games"), **((sm.get("all_games_incl_live") or {}).get("all") or {})},
               "miss_causes": mj.get("miss_causes") or {}, "timely_s": (mj.get("constants") or {}).get("TIMELY_S")}
    srcs = {}
    for k, p in (("observer", OBS), ("timeoutflow_wal", TF_DB + "-wal"), ("fresh64_forecasts", os.path.join(F64, "forecasts.jsonl")), ("fresh64_slates", os.path.join(F64, "slates.jsonl")),
                 ("hz1_slate", os.path.join(HZ1, "slate.json")), ("chain_rows", CHAIN)):
        try:
            srcs[k] = round(time.time() - os.path.getmtime(p), 1)
        except OSError:
            srcs[k] = None
    gaps = []
    if not any(x.startswith("END_Q4") or x.startswith("OT") or x.startswith("START_OT") for x in types_seen):
        gaps.append("the trigger store emits no END_Q4 / overtime-start trigger type (types seen: %s); OT starts cannot be counted as decisions" % ", ".join(types_seen))
    return {"built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ns / NS)), "now_ns": now_ns, "red_after_s": RED_S, "latency_basis": "T_d = first receipt + %d s; Mac latency = write time of the first FORECAST row of the decision minus T_d" % LATENCY_S,
            "hz1_mode": hz_mode + "; FIRST_FORECAST times come from the forecast observer (hz-1 refresh ~30 s, so ~30 s resolution)", "observer_heartbeat": jload(OBS_HB), "slate_rule": "games with a trigger in the last %d h, plus games whose cutoff+15 min has passed; status live/final? is a heuristic (no trigger for %d s)" % (WINDOW_H, LIVE_QUIET_S),
            "totals": summarize(all_views), "games": games, "coverage_monitor": mon, "source_age_s": srcs, "gaps": gaps, "errors": errors}


def main():
    t0 = time.time()
    out = build()
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    os.replace(tmp, OUT)
    t = out["totals"]
    print("decision_coverage: %d games, seen %d, computed %d, chain %d, pending %d/%d, %.2fs" % (len(out["games"]), t["seen"], t["computed"], t["chain_done"], t["compute_pending"], t["chain_pending"], time.time() - t0))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))
        import test_decision_coverage  # noqa: F401
    else:
        main()
