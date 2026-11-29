"""One replay session: a game, a clock, the user's simulated actions, two fill engines (conservative / optimistic) fed the SAME actions and the SAME tape.
Seeking backwards discards later actions and re-simulates (the engine is deterministic and quantized to 1 s). Read-only on archives; sends nothing anywhere."""
from __future__ import annotations
import math, time
from bisect import bisect_right
import numpy as np
import feed, pace, pin
from clock import ReplayClock
from fills import Engine, SAMPLE

SHOWN = ("Timeout", "End Period", "End Game", "Technical", "Jumpball", "Official", "TimeOut")

def _f(x, n=2): return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), n)

class Session:
    def __init__(self, sid, game, stats, timeline, lat=1.0):
        self.sid, self.g, self.S, self.tl, self.lat = sid, game, stats, timeline, lat
        half = next((m["t"] for m in game.marks if m["kind"] == "half"), None); self.half_t = half
        self.final_t = next((m["t"] for m in game.marks if m["kind"] == "final"), game.t1)
        self.clock = ReplayClock(game.t0, game.t1, game.marks, start=max(game.t0, game.tip - 120)); self.t_start = self.clock.t
        self.actions = []; self.notices = []; self._reset_engines(); self.real = stats.real_fills(game.event_suffix)
        self._pt = [p["t"] for p in game.plays]

    def _reset_engines(self):
        self.eng = {"cons": Engine(self.g, "cons", self.lat, ambig=1.0), "opt": Engine(self.g, "opt", self.lat)}
        for e in self.eng.values(): e.start(self.t_start)

    # ---------------------------------------------------------------- time
    def sync(self):
        for e in self.eng.values(): e.advance(self.clock.t)

    def tick(self, wall_dt): self.clock.tick(wall_dt); self.sync()
    def seek(self, t):
        t = self.clock._clamp(t); cur = self.clock.t
        if t < min(e.t for e in self.eng.values()) - 1e-9 or t < cur - 1e-9:
            keep = [a for a in self.actions if a["t"] <= t + 1e-9]; dropped = len(self.actions) - len(keep)
            self.actions = []; self._reset_engines()
            for a in keep: self._apply(a)
            if dropped: self.notices.append(f"Rewound: {dropped} action(s) after this time were discarded and the session re-simulated.")
        self.clock.seek(t); self.sync()

    def jump(self, kind, direction=1):
        m = self.clock.next_mark(kind) if direction >= 0 else self.clock.prev_mark(kind)
        if m is None: return None
        self.clock.pause(); self.seek(m["t"]); return m

    # ---------------------------------------------------------------- actions (recorded with the clock time they were taken at)
    def _apply(self, a):
        res = None
        for b, e in self.eng.items():
            e.advance(a["t"])
            if a["kind"] == "place": r = e.place(a["t"], a["s"], a["side"], a["px"], a["qty"])
            elif a["kind"] == "cancel": r = e.cancel(a["t"], a["oid"])
            else: r = e.take(a["t"], a["s"], a["side"], a["qty"], a["limit"])
            res = res or r
        self.actions.append(a); return res

    def act(self, kind, **kw):
        t = self.clock.t; self.sync()
        if t >= self.final_t: return {"ok": False, "reason": "the game is over"}
        return self._apply({"kind": kind, "t": t, **kw}) or {"ok": False}

    # ---------------------------------------------------------------- frame
    def frame(self, sel=None):
        g, t = self.g, self.clock.t; self.sync()
        st = g.state_at(t); pc = pace.metrics(g, t); I = pc.get("implied_total")
        ml = g.ml_at(t); hm = ml.get("home"); kal_ml = None if not hm or hm["yb"] is None or hm["ya"] is None else (hm["yb"] + hm["ya"]) / 2
        pv = pin.view(self.tl, t, I, kal_ml)
        tot = {}
        if self.tl is not None:
            r = self.tl.at(t)
            if r is not None: tot = r[0][2]
        prints_last = {}
        for (pt, s, px, cnt, side) in g.prints_last(t, 60): prints_last.setdefault(s, (pt, px, cnt))
        rows = []
        for s, k in enumerate(g.strikes):
            nb, na, nbs, nas = g.l1(s, t); age = g.l1_age(s, t)
            if age is None: continue
            mid = None if nb is None or na is None else (nb + na) / 2
            po, how = pin.fair_over(tot, k) if tot else (None, None)
            pfair = None if po is None else round(100 * (1 - po), 2)
            rows.append({"s": s, "strike": k, "nb": _f(nb, 1), "na": _f(na, 1), "nbs": _f(nbs, 0), "nas": _f(nas, 0), "spread": None if nb is None or na is None else round(na - nb, 1), "mid": _f(mid, 1),
                         "age": round(age, 1), "pin_no": pfair, "pin_how": how, "pin_gap": None if pfair is None or mid is None else round(mid - pfair, 1),
                         "last": None if s not in prints_last else {"t": prints_last[s][0], "px": prints_last[s][1], "n": prints_last[s][2]},
                         "pos": {b: self.eng[b].pos.get(s, [0, 0])[0] for b in self.eng}})
        orders = {}
        for b, e in self.eng.items():
            for oid, o in e.orders.items(): orders.setdefault(oid, {"oid": oid, "s": o.s, "side": o.side, "px": o.px, "qty": o.qty, "placed": o.placed})[b] = {"status": o.view()["status"], "filled": round(o.filled, 2)}
        sim = {}
        for b, e in self.eng.items():
            sm = e.summary(t); eq = e.eq; step = max(1, len(eq) // 240)
            sm["eq"] = [(round(a, 0), round(v, 2)) for a, v in eq[::step]]; sm["fills"] = [self._fill(f) for f in e.fills[-60:]]; sm["log"] = [x for x in e.log[-25:]]
            if t >= self.final_t and e.settled is None and all(v is not None for v in g.no_wins): e.settle({s: bool(g.no_wins[s]) for s in range(len(g.strikes))})
            sm["settled"] = e.settled; sim[b] = sm
        ev = []
        n = bisect_right(self._pt, t)
        for p in g.plays[:n][-400:]:
            if p["scoring"] or any(k.lower() in p["type"].lower() for k in SHOWN): ev.append({"t": p["t"], "per": p["period"], "clock": p["clock"], "type": p["type"], "text": p["text"], "home": p["home"], "away": p["away"], "scoring": p["scoring"]})
        ev = ev[-30:]
        half_seen = self.half_t is not None and t >= self.half_t
        hrow = self.S.half_row(g.espn_id if g.source == "h2" else g.event_suffix)
        if hrow and not half_seen: hrow = None
        elif hrow: hrow = {k: v for k, v in hrow.items() if k not in ("final_total", "miss")}
        gap_now = pc.get("gap"); stats = self.S.for_gap(gap_now)
        stats["half_row"] = hrow; stats["real_fills"] = [f for f in self.real if f["t"] <= t]
        fr = {"t": t, "clock": {**self.clock.state(), "t_start": self.t_start, "tip": g.tip, "half": self.half_t, "final": self.final_t}, "state": st, "pace": pc, "pin": pv, "ml": {"kalshi": ml, "kal_home_mid": _f(kal_ml, 1)},
              "ladder": rows, "orders": sorted(orders.values(), key=lambda o: o["oid"]), "sim": sim, "events": ev, "prints": [{"t": a, "s": s, "px": px, "n": c, "side": sd} for a, s, px, c, sd in g.prints_last(t, 40)],
              "stats": stats, "notices": self.notices[-3:], "over": t >= self.final_t, "n_actions": len(self.actions)}
        if sel is not None and 0 <= sel < len(g.strikes):
            nb, na, nbs, nas = g.l1(sel, t)
            fr["sel"] = {"s": sel, "strike": g.strikes[sel], "hist": g.hist(sel, t), "l1": {"nb": _f(nb, 1), "na": _f(na, 1), "nbs": _f(nbs, 0), "nas": _f(nas, 0)},
                         "prints": [{"t": a, "px": px, "n": c, "side": sd} for a, s_, px, c, sd in g.prints_last(t, 400) if s_ == sel][-40:],
                         "depth_note": "L1 only: the archive has the best level" + (" with its displayed size" if g.sizes_known else " without sizes") + "; deeper levels are NOT recorded and are not drawn."}
        self.notices = self.notices[-3:]
        return fr

    @staticmethod
    def _fill(f): return {"t": f["t"], "s": f["s"], "side": f["side"], "px": f["px"], "qty": f["qty"], "maker": f["maker"], "fee": f["fee"], "how": f["how"], "kind": f["kind"]}

    def meta(self):
        g = self.g
        return {"sid": self.sid, "id": g.id, "source": g.source, "title": g.title, "date": g.date, "home": g.home, "away": g.away, "strikes": g.strikes, "sizes_known": g.sizes_known, "has_prints": g.has_prints, "note": g.note,
                "holdout": g.holdout, "marks": [m for m in g.marks if m["kind"] != "score"], "scores": [m["t"] for m in g.marks if m["kind"] == "score"], "t0": g.t0, "t1": g.t1, "tip": g.tip, "latency_s": self.lat,
                "pin_meta": None if self.tl is None else self.tl.meta, "n_block_trades_excluded": getattr(g, "n_block", 0), "has_plays": bool(g.plays)}

    def scorecard(self):
        """Only after the game is over: simulated total per bound, hold-the-entries baseline, settlement by strike."""
        out = {}
        for b, e in self.eng.items():
            s = e.settled
            if s is None: continue
            buys = {}
            for f in e.fills:
                if f["side"] != "bid": continue
                x = buys.setdefault(f["s"], [0.0, 0.0, 0.0]); x[0] += f["qty"]; x[1] += f["qty"] * f["px"] / 100; x[2] += f["fee"]
            hold = sum(q * (1.0 if self.g.no_wins[sx] else 0.0) - c - fe for sx, (q, c, fe) in buys.items())
            out[b] = {"total": round(s["total"], 2), "hold_entries": round(hold, 2), "fees": round(e.fees, 2), "max_dd": round(e.maxdd, 2), "underwater_s": e.underwater_s, "by_strike": {self.g.strikes[k]: v for k, v in s["by_strike"].items()}}
        return out or None
