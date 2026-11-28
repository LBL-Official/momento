"""Forward scorer for FORWARD_PROTOCOL.md. READ-ONLY (recorder logs + Kalshi public GETs). Places no orders.
Usage: python forward_score.py [--from 2026-11-26]   -> forward/ledger.jsonl (append-only, one line per scored window), forward/FORWARD.md
Re-running scores only windows not yet in the ledger and whose game has settled."""
from __future__ import annotations
import datetime as dt, glob, json, sys, time
from pathlib import Path
import numpy as np, urllib.request

HERE = Path(__file__).parent; FWD = HERE / "forward"; FWD.mkdir(exist_ok=True); LEDGER = FWD / "ledger.jsonl"
sys.path.insert(0, str(HERE.parents[1] / "momento-ncaab")); import calc
LADDER = Path.home() / "MomentoArchive/momento-ncaab/ladder"; API = "https://api.elections.kalshi.com/trade-api/v2"
EXCLUDE = ("VILLKU", "UCSBLEH"); QTY = 100; TPS = (8, 12, 16, 20); SLS = (7, 10, None); PRIMARY = "tp20_slNone"; FWD1_FROM = "2026-11-28"

def get(path, params=""):
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{API}{path}{params}", headers={"User-Agent": "momento-forward/0.1"}), timeout=20) as r: return json.load(r)
        except Exception:
            time.sleep(1 + k)
    return None

def implied(rungs, ts):
    ok = [(r[1], (r[2] + r[3]) / 2) for r in rungs if r[2] > 0 and r[3] < 1 and r[3] > r[2] and r[3] - r[2] <= 0.15]   # no per-rung age filter: the recorder's rung timestamp is the last CHANGE time, the quote itself is current (polled every ~2 s)
    if len(ok) < 3: return np.nan
    ok.sort()
    for (k1, p1), (k2, p2) in zip(ok, ok[1:]):
        if p1 >= 0.5 >= p2 and p1 != p2: return k1 + (k2 - k1) * (p1 - 0.5) / (p1 - p2)
    return np.nan

def _qts(r):
    try: return dt.datetime.fromisoformat(str(r[8]).replace("Z", "+00:00")).timestamp()
    except Exception: return 0.0

def pace_gap(I, S, e):
    if not np.isfinite(I) or S <= 0 or e < 3 or e >= 40: return np.nan
    return ((I - S) / (40 - e)) / (S / e) - 1

def load_events(days):
    ev = {}
    for d in days:
        f = LADDER / f"{d}.jsonl"
        if not f.exists(): continue
        for line in open(f):
            try: r = json.loads(line)
            except Exception: continue
            if any(x in r["event"] for x in EXCLUDE): continue
            ev.setdefault(r["event"], []).append(r)
    for e in ev: ev[e].sort(key=lambda r: r["ts"])
    return ev

def halftime_row(rows):
    first = None
    for r in rows:
        if r["period"] == 1 and r["clock"] in ("0:00", "0.0"):
            if first is None: first = r
            elif r["home"] + r["away"] == first["home"] + first["away"] and r["ts"] - first["ts"] >= 120: return r
        elif first is not None and r["period"] >= 2: return None
    return None

def settled_total(event):
    m = get("/markets", f"?event_ticker={event}&limit=200")
    if not m or not m.get("markets"): return None
    vals = {x.get("expiration_value") for x in m["markets"] if x.get("result") in ("yes", "no") and x.get("expiration_value") not in (None, "")}
    return float(next(iter(vals))) if vals else None

def prints(ticker, t0, t1):
    out, cur = [], None
    while True:
        p = f"?ticker={ticker}&min_ts={int(t0)}&max_ts={int(t1)}&limit=1000" + (f"&cursor={cur}" if cur else "")
        d = get("/markets/trades", p)
        if not d: break
        out += [(dt.datetime.fromisoformat(t["created_time"].replace("Z", "+00:00")).timestamp(), float(t["no_price_dollars"]), t["taker_side"]) for t in d.get("trades", []) if not t.get("is_block_trade")]
        cur = d.get("cursor")
        if not cur or not d.get("trades"): break
        time.sleep(0.1)
    return sorted(out)

def simulate(rows, w, final, strict):
    t0 = w["t0"]; rg = next(r for r in rows if r["ts"] == t0)["rungs"]
    cand = []
    for r in rg:
        yb, ya = r[2], r[3]
        if not (yb > 0 and ya < 1 and ya > yb): continue
        nb, nm = 1 - ya, 1 - (yb + ya) / 2
        if nb > 0 and (ya - yb) <= 0.08 + 1e-9 and 0.40 <= nm <= 0.60: cand.append((abs(nm - 0.5), r[0], r[1], nb))
    if not cand: return dict(entry=False)
    _, tk, K, p = min(cand); out = dict(entry=True, ticker=tk, strike=K, p=p, filled=False)
    pr = prints(tk, t0, t0 + 3 * 3600)
    fl = [x for x in pr if t0 + 1 < x[0] <= t0 + 300 and x[2] == "yes" and ((x[1] < p - 1e-9) if strict else (x[1] <= p + 1e-9))]
    if not fl: return out
    tf = fl[0][0]; out.update(filled=True, tf=tf)
    series = [(r["ts"], next((1 - x[3] for x in r["rungs"] if x[0] == tk and x[3] < 1), np.nan), r["elapsed"]) for r in rows if r["ts"] > tf]
    nowins = final < (K + 0.5); cost = QTY * p + calc.fee(QTY, p, True); res = {}
    t_time = next((t for t, b, e in series if e >= 32.0), np.inf)
    for tp in TPS:
        q = round(p + tp / 100.0, 2)
        if q >= 0.99: continue
        t_tp = next((x[0] for x in pr if x[0] > tf and x[2] == "no" and ((x[1] > q + 1e-9) if strict else (x[1] >= q - 1e-9))), np.inf)
        for sl in SLS:
            t_sl, px_sl = np.inf, None
            if sl is not None:
                hit = next(((t, b) for t, b, e in series if np.isfinite(b) and b <= p - sl / 100.0 - 1e-9), None)
                if hit: t_sl, px_sl = hit
            tm = min(t_tp, t_sl, t_time)
            if tm == np.inf: kind, pnl = "settle", QTY * (1.0 if nowins else 0.0) - cost
            elif tm == t_tp: kind, pnl = "tp", QTY * q - calc.fee(QTY, q, True) - cost
            elif tm == t_sl: kind, pnl = "stop", QTY * px_sl - calc.fee(QTY, px_sl, False) - cost
            else:
                px = next((b for t, b, e in series if t == t_time), np.nan)
                kind, pnl = ("time", QTY * px - calc.fee(QTY, px, False) - cost) if np.isfinite(px) else ("settle", QTY * (1.0 if nowins else 0.0) - cost)
            res[f"tp{tp}_sl{sl}"] = dict(kind=kind, pnl=float(pnl))
    out["res"] = res; return out

def ci(x, reps=2000, seed=7):
    x = np.asarray(x, float)
    if len(x) < 5: return [float(x.mean()) if len(x) else None, None, None]
    m = x[np.random.default_rng(seed).integers(0, len(x), (reps, len(x)))].mean(axis=1); return [float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]

def report(L):
    def sub(rs, ctrl, strict):
        return [r for r in rs if r["ctrl"] == ctrl and r["strict"] == strict]
    lines = ["# Forward test: halftime pace-gap trade (auto-generated by forward_score.py)", "", f"Protocol `FORWARD_PROTOCOL.md` (sha in `FREEZE_FORWARD.sha256`). Primary config: {PRIMARY}. Windows scored: {len({(r['event']) for r in L})}.", ""]
    for name, rs in (("FWD-0 (11-26..11-27, recorded before the protocol)", [r for r in L if r["date"] < FWD1_FROM]), ("FWD-1 (prospective, 11-28 on)", [r for r in L if r["date"] >= FWD1_FROM]), ("Pooled", L)):
        wins = {r["event"]: r["g0"] for r in rs}; g = np.array([v for v in wins.values() if np.isfinite(v)])
        lines += [f"## {name}", f"Halftime windows with a gap: {len(g)}; gap >= +50%: {int((g >= .5).sum())}; median gap {np.median(g)*100:+.0f}%." if len(g) else "No windows yet.", ""]
        for ctrl, lab in (("gap50", "gap >= 50% (primary)"), ("gap0_50", "control gap 0-50%")):
            for strict in (True, False):
                x = sub(rs, ctrl, strict)
                if not x: continue
                pn = [r["res"][PRIMARY]["pnl"] if r.get("res") and PRIMARY in r["res"] else 0.0 for r in x]; fills = sum(1 for r in x if r["filled"]); c = ci(pn)
                tp = sum(1 for r in x if r.get("res") and PRIMARY in r["res"] and r["res"][PRIMARY]["kind"] == "tp")
                lines.append(f"- {lab}, {'strict' if strict else 'optimistic'} fills: eligible {len(x)}, filled {fills}, TP hit {tp}, net $/eligible window {c[0]:+.2f}" + (f" [95% CI {c[1]:+.2f}, {c[2]:+.2f}]" if c[1] is not None else " (CI needs >= 5)"))
        lines.append("")
    lines += ["Decision rule: see FORWARD_PROTOCOL.md (PASS needs >= 30 eligible windows, >= 15 strict fills, FWD-1 lower CI bound > 0).", ""]
    (FWD / "FORWARD.md").write_text("\n".join(lines))

def main():
    start = sys.argv[sys.argv.index("--from") + 1] if "--from" in sys.argv else "2026-11-26"
    days = [d.strftime("%Y-%m-%d") for d in (dt.datetime.fromisoformat(start) + dt.timedelta(days=k) for k in range(0, (dt.datetime.now(dt.UTC).replace(tzinfo=None) - dt.datetime.fromisoformat(start)).days + 2))]
    done = {json.loads(l)["event"] for l in open(LEDGER)} if LEDGER.exists() else set()
    ev = load_events(days); new = 0
    for event, rows in sorted(ev.items()):
        if event in done: continue
        w = halftime_row(rows)
        if not w: continue
        S0 = w["home"] + w["away"]; I = implied(w["rungs"], w["ts"]); g0 = pace_gap(I, S0, w["elapsed"])
        if not np.isfinite(g0): continue
        final = settled_total(event)
        if final is None: continue                                   # not settled yet: scored on a later run
        base = dict(event=event, date=dt.datetime.fromtimestamp(w["ts"], dt.UTC).strftime("%Y-%m-%d"), t0=w["ts"], S0=S0, I0=I, g0=g0, final=final)
        for ctrl, cond in (("gap50", g0 >= .5), ("gap0_50", 0 <= g0 < .5)):
            if not cond: continue
            for strict in (True, False):
                s = simulate(rows, base, final, strict); s.update(base, ctrl=ctrl, strict=strict)
                with open(LEDGER, "a") as f: f.write(json.dumps(s, default=float) + "\n")
        if not (g0 >= .5 or 0 <= g0 < .5):
            with open(LEDGER, "a") as f: f.write(json.dumps({**base, "ctrl": "gap_lt0", "strict": True, "entry": False, "filled": False}, default=float) + "\n")
        new += 1
    L = [json.loads(l) for l in open(LEDGER)] if LEDGER.exists() else []
    report(L); print("new windows", new, "ledger rows", len(L), "->", FWD / "FORWARD.md")

if __name__ == "__main__": main()
