#!/usr/bin/env python3
"""Read-only: build web/periods_data.json (Q1 / H1 winner, total, spread forecasts per game) from the ADDENDUM_65 period payloads.
Reads only ~/MomentoArchive/machine-markets/mktforecast_periods/jobs/<gid>/payload.json and the ADDENDUM_60 coverage.json (game list). No Kalshi price, no outcome, no order.
DEVELOPMENT-GRADE and NOT CALIBRATED for periods (pace arm served uncalibrated; the pace-recalibration was fitted on full-game totals only). Never VERIFIED."""
import json, hashlib, os, time, sys
ARCH = os.path.expanduser("~/MomentoArchive/machine-markets")
SRC, COV = os.path.join(ARCH, "mktforecast_periods"), os.path.join(ARCH, "mktforecast", "coverage.json")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "periods_data.json")
LABEL = "DEVELOPMENT-GRADE prospective model forecast (ADDENDUM_65); outcome-blind; NOT calibrated for periods; no Kalshi price input; no edge claim; not verified"
ARM_SHOWN = "pace"                       # headline arm; raw kept alongside


def ladder(blk, mean, sd):
    lo, p = blk["lo"], blk["p"]
    a = max(0, int(mean - 4.5 * sd - lo)); b = min(len(p), int(mean + 4.5 * sd - lo) + 2)
    return {"strikes": [lo + i for i in range(a, b)], "p_over": p[a:b]}


def arm_block(payload, per, arm):
    s = payload["summaries"][arm][per]
    L = payload["ladders"][per]
    o = {k: s[k] for k in ("n_paths", "home_mean", "away_mean", "total_mean", "total_sd", "margin_mean", "margin_sd", "p_home_leads", "p_away_leads", "p_tie", "p_home_leads_ex_tie", "total_q", "margin_q")}
    o["total_ladder"] = ladder({"lo": L["total"]["lo"], "p": L["total"]["p"][arm]}, s["total_mean"], s["total_sd"])        # P(total > strike)
    o["margin_ladder"] = ladder({"lo": L["margin"]["lo"], "p": L["margin"]["p"][arm]}, s["margin_mean"], s["margin_sd"])    # P(home margin > strike); P(away margin > x) = 1 - P(home margin > -x)
    return o


def build():
    cov = json.load(open(COV))["games"]
    cov = cov.values() if isinstance(cov, dict) else cov
    games = []
    for g in cov:
        gid = g["gid"]; away, home = g["game"].split("@")
        rec = {"gid": gid, "away": away, "home": home, "slate_et": g.get("slate_et"), "tip_utc": g["tip"]["utc"], "ready": False}
        pj = os.path.join(SRC, "jobs", gid, "payload.json")
        try:
            p = json.load(open(pj))
            body = {k: v for k, v in p.items() if k != "payload_sha256"}
            ok = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest() == p.get("payload_sha256")
        except (OSError, ValueError):
            games.append(rec); continue
        if not ok or p.get("errors") or "ladders" not in p:
            rec["note"] = "payload failed hash check or has errors: " + json.dumps(p.get("errors")) if ok else "payload hash mismatch"
            games.append(rec); continue
        rec.update(ready=True, ready_utc=p["ready"]["utc"], n_paths=p["n_paths"], calibrated=False,
                   periods={per: {ARM_SHOWN: arm_block(p, per, ARM_SHOWN), "raw": arm_block(p, per, "raw")} for per in ("q1", "h1")})
        games.append(rec)
    return {"built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": "mktforecast_periods payloads (ADDENDUM_65)", "label": LABEL, "headline_arm": ARM_SHOWN, "games": games}


if __name__ == "__main__":
    d = build()
    tmp = OUT + ".tmp"
    open(tmp, "w").write(json.dumps(d, separators=(",", ":")))
    os.replace(tmp, OUT)
    print(f"wrote {os.path.normpath(OUT)}: {sum(g['ready'] for g in d['games'])}/{len(d['games'])} games ready")
