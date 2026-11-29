#!/usr/bin/env python3
"""Read-only: web/drift_families.json, a per-Kalshi-market-family view built ONLY from the recorded quote series (marketrec rows-*.jsonl[.gz]); no outcome, no model, no network.
What is computable honestly: how far a family's quote MID moves over a ~120 s horizon (absolute cents, percentiles). That is quote movement (volatility), NOT drift toward the model:
a toward-model drift needs the model value at an in-game checkpoint, which exists only for the game-winner TIMEOUT panel (n=285). Every other family gets toward_model_drift = null ('no drift data').
Throttled: skips if the output is < 15 min old unless --force (the quote files are ~130 MB).  Selftests: tests/test_slate_feeds.py"""
import bisect, glob, gzip, json, os, sys, time
HOME = os.path.expanduser("~")
SRC = os.path.join(HOME, "MomentoArchive", "machine-markets", "recorder")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "drift_families.json")
H_NS, TOL_NS = 120e9, 20e9
KNOWN = ["KXNBAGAME", "KXNBASPREAD", "KXNBATOTAL", "KXNBATEAMTOTAL", "KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT", "KXNBA1QTOTAL", "KXNBA1QSPREAD", "KXNBA1HTOTAL", "KXNBA1HSPREAD",
         "KXNBA2QTOTAL", "KXNBA2QSPREAD", "KXNBA3QTOTAL", "KXNBA3QSPREAD", "KXNBA4QTOTAL", "KXNBA4QSPREAD"]


def family(ticker):
    return ticker.split("-")[0] if isinstance(ticker, str) and "-" in ticker else None


def pct(xs, q):
    if not xs:
        return None
    s = sorted(xs); k = (len(s) - 1) * q / 100.0; lo = int(k); hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def moves(pts, h=H_NS, tol=TOL_NS):
    """pts: [(t_ns, mid_c)] sorted by t. For each point, mid change to the first later point within [t+h-tol, t+h+tol]; none if no such point."""
    ts = [p[0] for p in pts]; out = []
    for i, (t, m) in enumerate(pts):
        j = bisect.bisect_left(ts, t + h - tol, i + 1)
        if j < len(ts) and ts[j] <= t + h + tol:
            out.append(pts[j][1] - m)
    return out


def _lines():
    for f in sorted(glob.glob(os.path.join(SRC, "rows-*.jsonl*"))):
        op = gzip.open if f.endswith(".gz") else open
        with op(f, "rt") as fh:
            for ln in fh:
                yield ln


def build():
    series = {}
    for ln in _lines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        t, b, a = r.get("t"), r.get("b"), r.get("a")
        f = family(t)
        if f is None or r.get("st") != "active" or r.get("sn") is None or not b or not a or not (0 < b < a < 1):
            continue
        series.setdefault(t, []).append((r["sn"], (b + a) * 50.0))
    fam = {}
    for t, pts in series.items():
        pts.sort()
        d = fam.setdefault(family(t), {"mk": 0, "mv": [], "span": [1e30, 0]}); d["mk"] += 1
        d["mv"] += [abs(x) for x in moves(pts)]
        d["span"] = [min(d["span"][0], pts[0][0]), max(d["span"][1], pts[-1][0])]
    rows = []
    for f in sorted(set(fam) | set(KNOWN)):
        d = fam.get(f); mv = d["mv"] if d else []
        r = {"family": f, "n_markets": d["mk"] if d else 0, "n_pairs": len(mv)}
        if mv:
            r["abs_move_c"] = {"p50": round(pct(mv, 50), 2), "p75": round(pct(mv, 75), 2), "p90": round(pct(mv, 90), 2), "p99": round(pct(mv, 99), 2)}
            r["share_moved_ge_1c"] = round(sum(x >= 1 for x in mv) / len(mv), 3)
            r["span_utc"] = [time.strftime("%Y-%m-%d", time.gmtime(d["span"][0] / 1e9)), time.strftime("%Y-%m-%d", time.gmtime(d["span"][1] / 1e9))]
        else:
            r["abs_move_c"] = None
        r["toward_model_drift"] = "see game-winner panel (timeouts, n=285)" if f == "KXNBAGAME" else None
        rows.append(r)
    return {"built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "horizon_s": int(H_NS / 1e9), "tolerance_s": int(TOL_NS / 1e9), "source": "marketrec quote series (rows-*.jsonl*), active markets with two-sided quotes",
            "label": "Quote-mid movement over ~120 s, absolute cents, overlapping windows, all game phases mixed (pregame and in-game). This is volatility, NOT drift toward the model: no model value or outcome is used. Drift toward the model exists only for the game-winner at in-game timeouts (n=285); every other family has no drift data.",
            "families": rows}


if __name__ == "__main__":
    if "--force" not in sys.argv:
        try:
            if time.time() - os.path.getmtime(OUT) < 900:
                print("drift_families: output < 15 min old, skipped"); sys.exit(0)
        except OSError:
            pass
    t0 = time.time(); out = build(); tmp = OUT + ".tmp"; json.dump(out, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, OUT)
    print("drift_families:", sum(1 for r in out["families"] if r["abs_move_c"]), "families with data", round(time.time() - t0, 1), "s")
