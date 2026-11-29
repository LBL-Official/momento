#!/usr/bin/env python3
"""Turn an existing ADDENDUM_65 period payload into CALIBRATED / FLAT period ladders for the slate page (read-only; writes web/periods_calibrated.json only with --write).
Uses the frozen file PERIODS_FROZEN_v1.json (period-specific recalibration fitted on 2023-24 dev games by the registered fix addendum) and the flat league-average distribution inside it.
Rules: the raw arm is never shown (uncalibrated, implausible); per period and kind (total, margin) the SERVED variant is the calibrated pace variant ONLY if the frozen gate says it beat the flat
league-average baseline on the strictly later dev test games, otherwise the flat baseline.  If the frozen file is missing, flat-only (no addendum) or not registered, everything is flat.
Q2/Q3/Q4: an ADDENDUM_65 payload carries Q1 and H1 ladders only, so Q2-Q4 are flat unless a payload provides them (key ladders[per]); ADDENDUM_74 payloads (machine-markets/mktforecast_periods2) provide all five and are read first, with the same sha check, falling back to ADDENDUM_65.\nThe gate is applied identically to every period and kind (served calibrated only where frozen gate engine_beats_flat).  No Kalshi price, no outcome, no edge claim, never VERIFIED.

Output per game (JSON): {gid, away, home, ready, label, frozen:{addendum, flat_only, registered}, periods:{q1..q4,h1:{total:{served, served_label, engine_beats_flat, ladder, mean, sd, flat:{ladder,mean}, calibrated:{ladder,mean}|null},
  margin:{... same ...}, p_home_leads_ex_tie:{served, flat, calibrated|null}}}}   ladder = {"strikes":[half-integers], "p_over":[P(X > strike)]}  (margin: home margin; P(away margin > x) = 1 - P(home margin > -x))
served_label is one of: "calibrated pace (shrunk, period-specific, dev-fitted)" or "flat league-average baseline (2022-23 per-period)"."""
import json, os, sys, hashlib, time, math, bisect

ARCH = os.path.expanduser("~/MomentoArchive/machine-markets")
FROZEN = os.environ.get("PERIODS_FROZEN", os.path.join(ARCH, "periods_fix", "PERIODS_FROZEN_v1.json"))
PERS = ("q1", "q2", "q3", "q4", "h1")
SOURCES = ("mktforecast_periods2", "mktforecast_periods")      # ADDENDUM_74 payloads (Q1-Q4,H1 ladders) preferred; ADDENDUM_65 payloads (Q1,H1) as fallback
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "periods_calibrated.json")
LAB_CAL, LAB_FLAT = "calibrated pace (shrunk, period-specific, dev-fitted)", "flat league-average baseline (2022-23 per-period)"
LABEL = "DEVELOPMENT-GRADE period forecast; calibrated variant only where it beat the flat baseline on dev test games; outcome-blind; no Kalshi price; no edge claim; not verified"


def load_frozen(path=FROZEN):
    try:
        f = json.load(open(path))
    except (OSError, ValueError):
        return None
    return f


def ladder_atoms(lo, p):
    """P(X>g_i) on g_i = lo+i -> (values, masses): atom at g_i+0.5 of mass p_i - p_{i+1}; mass 1-p_0 at lo-0.5."""
    nxt = list(p[1:]) + [0.0]
    return [lo - 0.5] + [lo + i + 0.5 for i in range(len(p))], [1.0 - p[0]] + [a - b for a, b in zip(p, nxt)]


def counts_atoms(counts):
    t = float(sum(counts.values())); k = [float(x) for x in counts]
    return k, [counts[x] / t for x in counts]


def over(vals, mass, strikes):
    o = sorted(range(len(vals)), key=lambda i: vals[i]); v = [vals[i] for i in o]; c = []
    run = 0.0
    for i in o:
        run += mass[i]; c.append(run)
    out = []
    for s in strikes:
        i = bisect.bisect_right(v, s)
        out.append(round(max(0.0, 1.0 - (c[i - 1] if i else 0.0)), 5))
    return out


def moments(vals, mass):
    mu = sum(v * m for v, m in zip(vals, mass)); return mu, math.sqrt(sum((v - mu) ** 2 * m for v, m in zip(vals, mass)))


def block(vals, mass, k=4.5):
    mu, sd = moments(vals, mass)
    s0 = math.floor(mu - k * sd) - 0.5; strikes = []
    while s0 <= mu + k * sd + 1:
        strikes.append(s0); s0 += 1.0
    return {"ladder": {"strikes": strikes, "p_over": over(vals, mass, strikes)}, "mean": round(mu, 3), "sd": round(sd, 3)}


def lead_ex_tie(vals, mass):
    gt = sum(m for v, m in zip(vals, mass) if v > 0); lt = sum(m for v, m in zip(vals, mass) if v < 0); return round(gt / max(1e-12, gt + lt), 4)


def calibrate(vals, mass, mu, prm):
    c = prm["alpha"] + prm["beta"] * mu
    return [c + prm["scale"] * (v - mu) for v in vals], mass


def build_game(payload, frozen):
    gid = payload.get("gid") if payload else None
    reg = bool(frozen) and not str(frozen.get("addendum", "UNREGISTERED")).startswith("UNREGISTERED")
    flat_only = (not frozen) or frozen.get("flat_only", True) or not reg
    rec = {"gid": gid, "ready": payload is not None and not payload.get("errors"), "label": LABEL,
           "frozen": {"addendum": (frozen or {}).get("addendum"), "flat_only": bool(flat_only), "registered": reg, "raw_arm": "never shown: uncalibrated, implausible"}, "periods": {}}
    for per in PERS:
        d = {}
        for kind in ("total", "margin"):
            q = f"{per}_{kind}"
            fl = frozen["flat"]["periods"][per][f"{kind}_counts"] if frozen else None
            if fl is None:
                continue
            fv, fm = counts_atoms(fl); flat = block(fv, fm)
            cal = None
            if not flat_only and payload and "ladders" in payload and per in payload["ladders"] and "pace" in payload["ladders"][per][kind]["p"]:
                L = payload["ladders"][per][kind]; mu = payload["summaries"]["pace"][per][f"{kind}_mean"]
                v, m = ladder_atoms(L["lo"], L["p"]["pace"]); cv, cm = calibrate(v, m, mu, frozen["params"]["pace"][q][frozen.get("served_member", "shrunk")])
                cal = block(cv, cm); cal["_atoms"] = (cv, cm)
            beats = bool(not flat_only and frozen["gate"].get(q, {}).get("engine_beats_flat"))
            use_cal = cal is not None and beats
            d[kind] = {"served": "calibrated" if use_cal else "flat", "served_label": LAB_CAL if use_cal else LAB_FLAT, "engine_beats_flat": beats, **(cal if use_cal else flat),
                       "flat": flat, "calibrated": ({k: v for k, v in cal.items() if k != "_atoms"} if cal else None)}
            if kind == "margin":
                pf = lead_ex_tie(fv, fm); pc = lead_ex_tie(*cal["_atoms"]) if cal else None
                d["p_home_leads_ex_tie"] = {"served": pc if use_cal else pf, "flat": pf, "calibrated": pc}
        if d:
            rec["periods"][per] = d
    return rec


def build_all():
    frozen = load_frozen()
    cov = json.load(open(os.path.join(ARCH, "mktforecast", "coverage.json")))["games"]
    cov = cov.values() if isinstance(cov, dict) else cov
    games = []
    for g in cov:
        gid = g["gid"]; away, home = g["game"].split("@"); payload = None
        for src in SOURCES:                                   # first valid payload wins: ADDENDUM_74 (q1-q4,h1) before ADDENDUM_65 (q1,h1)
            try:
                p = json.load(open(os.path.join(ARCH, src, "jobs", gid, "payload.json")))
                body = {k: v for k, v in p.items() if k != "payload_sha256"}
                if hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest() == p.get("payload_sha256") and "ladders" in p and not p.get("errors"):
                    payload = p
                    break
            except (OSError, ValueError):
                pass
        r = build_game(payload, frozen); r.update(gid=gid, away=away, home=home, slate_et=g.get("slate_et"), tip_utc=g["tip"]["utc"]); games.append(r)
    return {"built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "label": LABEL, "frozen_file": FROZEN, "games": games}


if __name__ == "__main__":
    d = build_all()
    if "--write" in sys.argv:
        tmp = OUT + ".tmp"; open(tmp, "w").write(json.dumps(d, separators=(",", ":"))); os.replace(tmp, OUT); print("wrote", os.path.normpath(OUT))
    else:
        print(json.dumps(d["games"][0], indent=1)[:2500])
