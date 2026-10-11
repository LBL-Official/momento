"""Replay of the LIVE rules (FIRST80_ASKFOLLOW_HOLD_V5 + 2839MRRV_V3) over the 2026 NBA preseason (Oct 3-10).

Data: Kalshi 1-minute yes_bid/yes_ask candles + full trade tape per team market; ESPN play-by-play wall clocks for
period boundaries. Approximations (stated in the report): minute-resolution asks; fills from the trade tape
(touch = a YES sell print at or below our bid; through = strictly below, i.e. our queue position surely reached);
fill quantity = cumulative qualifying print volume, capped at the order size. No latency/gap/arming failures modelled
(the question is "if it was up and traded every signal").

bot_1 FIRST80: first minute inside an NBA Q2 or Q3 window where either team's best ask reaches >= 80. Resting maker bid at
ask-1, following the ask UP only (cap 81; 82 once in Q4), never down; dead when the ask reaches 86 or the game ends.
Size 1.5% of base / (price + maker fee). Held to settlement.
bot_2 2839MRRV: tip-off ask (first Q1 minute) of a side in 28..39; trigger within Q1 12:00->7:30 when that side's ask <= tip-4;
bid at ask-1, moved once down when the ask reaches it; cancelled at Q1 7:30 or when the ask reverts to >= tip-2.
Size 0.4% of base. One trade per game; a game filled by bot_2 is not re-entered by bot_1."""
import json, glob, math, datetime as dt, sys
from pathlib import Path
from decimal import Decimal, ROUND_CEILING
D = Path(__file__).resolve().parent / "data"
BASE = Decimal(sys.argv[1]) if len(sys.argv) > 1 else Decimal("8351.97")

def ts(s): return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
def maker_fee_cc(n, p):  # centicents, Kalshi rounds up to 1/100 c
    return int((Decimal(7) * Decimal(n) * p * (100 - p) / 400).to_integral_value(rounding=ROUND_CEILING))

def size(budget_cents, p):
    n = 0
    lo, hi = 0, 100000
    while lo < hi:
        m = (lo + hi + 1) // 2
        if m * p * 100 + maker_fee_cc(m, p) <= budget_cents * 100: lo = m
        else: hi = m - 1
    return lo

def load_market(t):
    d = json.loads((D / f"{t}.json").read_text())
    asks = {}
    for c in d["candles"]:
        a = c.get("yes_ask") or {}
        if a.get("high_dollars") is None: continue
        asks[c["end_period_ts"] - 60] = (round(float(a["open_dollars"]) * 100), round(float(a["high_dollars"]) * 100),
                                         round(float(a["low_dollars"]) * 100), round(float(a["close_dollars"]) * 100))
    trades = sorted(((ts(x["created_time"]), round(float(x["yes_price_dollars"]) * 100), float(x["count_fp"]), x["taker_side"])
                     for x in d["trades"]), key=lambda r: r[0])
    return d["market"], asks, trades

def espn_periods():
    out = {}
    for f in glob.glob(str(D / "espn_summary_*.json")):
        s = json.loads(Path(f).read_text())
        comp = s["header"]["competitions"][0]
        abbr = {c["homeAway"]: c["team"]["abbreviation"] for c in comp["competitors"]}
        per = {}
        q1_730 = None
        for p in s.get("plays", []):
            w = p.get("wallclock")
            if not w: continue
            n = p["period"]["number"]; t = ts(w)
            lo, hi = per.get(n, (t, t)); per[n] = (min(lo, t), max(hi, t))
            if n == 1 and q1_730 is None:
                mm, ss = (p["clock"]["displayValue"].split(":") + ["0"])[:2]
                try:
                    if int(mm) * 60 + float(ss) <= 450: q1_730 = t
                except ValueError: pass
        out[(abbr["away"], abbr["home"], comp["date"][:10])] = {"per": per, "q1_730": q1_730}
    return out

ALIAS = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "WSH": "WAS", "UTAH": "UTA"}

def find_game(ev, espn):
    code = ev["event_ticker"].split("-")[1][7:]
    a, h = code[:3], code[3:]
    for (ea, eh, d0), v in espn.items():
        if {ALIAS.get(ea, ea), ALIAS.get(eh, eh)} == {a, h}:
            return v
    return None

def fills(trades, t0, t1, bid_at, cap_n, through):
    got = 0.0
    for t, p, n, side in trades:
        if t < t0 or t > t1: continue
        if side != "no": continue          # a YES sell (hits the bids)
        b = bid_at(t)
        if b is None: continue
        if (p < b) if through else (p <= b):
            got += n
            if got >= cap_n: return cap_n
    return got

def bot1(ev, g, mk, through):
    per = g["per"]
    if 2 not in per or 3 not in per: return None
    wins = [(per[2][0] - 30, per[2][1]), (per[3][0] - 30, per[3][1])]
    q4 = per[3][1]
    end = per.get(4, (q4, q4))[1] + 600
    best = None
    for t, (m, asks, trades) in mk.items():
        for minute in sorted(asks):
            if not any(lo <= minute + 59 and minute <= hi for lo, hi in wins): continue
            o, hi, lo_, c = asks[minute]
            if hi >= 80 and hi < 100:
                if best is None or minute < best[0]: best = (minute, t)
                break
    if best is None: return {"signal": False}
    minute, t = best
    m, asks, trades = mk[t]
    o, hi, lo_, c = asks[minute]
    sig_ask = max(80, o) if o >= 80 else 80
    if sig_ask >= 86 or hi >= 86:
        # the ask reached 86 within the signal minute: live, the bot is dead within that second (Oct 10 ATL@IND:
        # 80 -> 86 in one second, no fill). Minute candles cannot order it, so no fill is assumed (conservative).
        return {"signal": True, "ticker": t, "sig_ask": sig_ask, "filled": 0, "why": "ASK>=86 in the signal minute"}
    # bid path: minute -> bid (follows max ask up; cap 81, 82 in Q4); dead at 86
    path, mx, dead = [], sig_ask, None
    for mm in sorted(k for k in asks if k >= minute):
        if mm > end: break
        mx = max(mx, asks[mm][1] if mm > minute else sig_ask)
        if mx >= 86 and mm > minute: dead = mm; break
        cap = 82 if mm >= q4 else 81
        path.append((mm, min(mx - 1, cap)))
    def bid_at(tt):
        b = None
        for mm, bb in path:
            if mm <= tt - 60 or (mm <= tt and mm == path[0][0]): b = bb  # bid set at the previous minute's info
            else: break
        return b
    first_bid = path[0][1] if path else sig_ask - 1
    budget = int(BASE * Decimal("0.015") * 100)
    n = size(budget, Decimal(first_bid))
    t0 = minute + 2
    t1 = dead if dead else end
    got = math.floor(fills(trades, t0, t1, bid_at, n, through) * 100) / 100
    return {"signal": True, "ticker": t, "sig_ask": sig_ask, "bid": first_bid, "n": n, "filled": got,
            "result": m.get("result"), "dead": bool(dead), "minute": minute}

def bot2(ev, g, mk, through):
    per = g["per"]
    if 1 not in per or not g["q1_730"]: return None
    q1, q730 = per[1][0], g["q1_730"]
    for t, (m, asks, trades) in mk.items():
        mins = sorted(k for k in asks if q1 - 60 <= k <= q730)
        if not mins: continue
        tip = asks[mins[0]][0]
        if not 28 <= tip <= 39: continue
        for mm in mins:
            o, hi, lo_, c = asks[mm]
            if lo_ <= tip - 4:
                ask = max(lo_, 1); bid = ask - 1
                budget = int(BASE * Decimal("0.004") * 100)
                n = size(budget, Decimal(bid))
                # cancel at 7:30 or revert ask >= tip-2 (after the trigger minute)
                stop = q730
                for m2 in sorted(k for k in asks if mm < k <= q730):
                    if asks[m2][1] >= tip - 2: stop = m2; break
                got = math.floor(fills(trades, mm + 2, stop, lambda _t: bid, n, through) * 100) / 100
                return {"signal": True, "ticker": t, "tip": tip, "bid": bid, "n": n, "filled": got, "result": m.get("result")}
    return {"signal": False}

def pnl(r):
    if not r or not r.get("filled"): return 0.0
    f, b = Decimal(str(r["filled"])), Decimal(r["bid"])
    cost = f * b + Decimal(maker_fee_cc(f, b)) / 100
    pay = f * 100 if r["result"] == "yes" else 0
    return float((pay - cost) / 100)

def main():
    evs = json.loads((D / "events.json").read_text())
    espn = espn_periods()
    rows = []
    for ev in sorted(evs, key=lambda e: e["event_ticker"]):
        g = find_game(ev, espn)
        mk = {m["ticker"]: load_market(m["ticker"]) for m in ev["markets"]}
        rec = {"game": ev["event_ticker"].split("-")[1]}
        for mode in ("touch", "through"):
            b2 = bot2(ev, g, mk, mode == "through") if g else None
            b1 = None if (b2 and b2.get("filled")) else (bot1(ev, g, mk, mode == "through") if g else None)
            rec[mode] = (b1, b2)
        rows.append(rec)
    json.dump(rows, open(Path(__file__).parent / "replay_rows.json", "w"), default=str, indent=1)
    for mode in ("touch", "through"):
        tot1 = tot2 = 0.0; w = l = s1 = f1 = s2 = f2 = 0
        print(f"\n=== fill model: {mode} (base ${BASE}) ===")
        for r in rows:
            b1, b2 = r[mode]
            p1, p2 = pnl(b1), pnl(b2)
            tot1 += p1; tot2 += p2
            if b1 and b1.get("signal"): s1 += 1
            if b1 and b1.get("filled"): f1 += 1; w += b1["result"] == "yes"; l += b1["result"] != "yes"
            if b2 and b2.get("signal"): s2 += 1
            if b2 and b2.get("filled"): f2 += 1
            d1 = (f"{b1['ticker'][-3:]} ask{b1['sig_ask']} bid{b1.get('bid','')} fill {b1['filled']}/{b1.get('n','')} {b1.get('result','')} {p1:+.2f}" if b1 and b1.get("signal") else ("no signal" if b1 else ("skipped: bot_2 filled this game" if b2 and b2.get("filled") else "no ESPN data")))
            d2 = (f"MRRV {b2['ticker'][-3:]} tip{b2['tip']} bid{b2['bid']} fill {b2['filled']}/{b2['n']} {b2['result']} {p2:+.2f}" if b2 and b2.get("signal") else "")
            print(f"  {r['game']:<14} {d1:<48} {d2}")
        print(f"  bot_1: {s1} signals, {f1} filled, {w}W-{l}L, P&L ${tot1:+.2f}   bot_2: {s2} triggers, {f2} filled, P&L ${tot2:+.2f}   total ${tot1+tot2:+.2f}")

main()
