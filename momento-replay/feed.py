"""Game packs for the replay: one game's totals ladder (L1), prints, moneyline L1, game state and plays, all stamped with RECEIPT time.
Sources (read-only):
  h2  = ~/MomentoArchive/ncaab/h2pace (2026-11-02..24): ~1 Hz L1 snapshots WITHOUT sizes, trades (prints), ESPN state + play-by-play, moneyline L1.
  ld  = ~/MomentoArchive/momento-ncaab/ladder (2026-11-26..): ~2 s L1 snapshots WITH displayed sizes and the score/clock; NO prints, NO play-by-play.
Neither source has depth beyond the best level: every depth view is L1-only and labelled so."""
from __future__ import annotations
import glob, json, math, pickle, re, sys, time
from bisect import bisect_right
from pathlib import Path
import numpy as np

HOME = Path.home() / "MomentoArchive"
H2 = HOME / "ncaab" / "h2pace"
LD = HOME / "momento-ncaab" / "ladder"
PACKS = HOME / "momento-replay" / "packs"
HOLDOUT_FROM = "2026-11-25"       # the replay_mm frozen forward holdout; games from here are display/rehearsal only (never aggregated into any study)
PRE_S, POST_S = 900.0, 120.0

def elapsed_min(period, clock_s):
    if period is None or not (period >= 1): return -1.0
    c = (clock_s or 0.0) / 60.0
    if period == 1: return 20.0 - c
    if period == 2: return 40.0 - c
    return 40.0 + (5.0 - c) + 5.0 * (period - 3)

def _nan_none(x): return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)

class Game:
    sizes_known = False; has_prints = True
    def __init__(self, **kw): self.__dict__.update(kw)

    # ---- order book access (NO side, cents)
    def l1(self, s, t):
        q = self.q[s]; i = int(np.searchsorted(q["ts"], t, side="right")) - 1
        if i < 0: return None, None, None, None
        return _nan_none(q["nb"][i]), _nan_none(q["na"][i]), _nan_none(q["nbs"][i]), _nan_none(q["nas"][i])

    def l1_age(self, s, t):
        q = self.q[s]; i = int(np.searchsorted(q["ts"], t, side="right")) - 1
        return None if i < 0 else float(t - q["ts"][i])

    def prints_between(self, s, a, b):
        p = self.pr[s]
        if p is None or len(p["ts"]) == 0: return []
        i0, i1 = int(np.searchsorted(p["ts"], a, side="right")), int(np.searchsorted(p["ts"], b, side="right"))
        return [(i, float(p["ts"][i]), float(p["px"][i]), float(p["cnt"][i])) for i in range(i0, i1)]

    def snapshots_between(self, s, a, b):
        q = self.q[s]; i0, i1 = int(np.searchsorted(q["ts"], a, side="right")), int(np.searchsorted(q["ts"], b, side="right"))
        return [(float(q["ts"][i]), _nan_none(q["nb"][i]), _nan_none(q["na"][i]), _nan_none(q["nbs"][i]), _nan_none(q["nas"][i])) for i in range(i0, i1)]

    # ---- game state as of receipt time t (no look-ahead)
    def state_at(self, t):
        st = self.st; i = int(np.searchsorted(st["ts"], t, side="right")) - 1
        if i < 0: return None
        per, clk = int(st["period"][i]), float(st["clk"][i])
        return {"period": per, "clock_s": clk, "home": int(st["home"][i]), "away": int(st["away"][i]), "elapsed": elapsed_min(per, clk), "age": float(t - st["ts"][i]), "status": st["status"][i]}

    def prints_last(self, t, n=40):
        out = []
        for s in range(len(self.strikes)):
            p = self.pr[s]
            if p is None or len(p["ts"]) == 0: continue
            i1 = int(np.searchsorted(p["ts"], t, side="right"))
            for i in range(max(0, i1 - n), i1): out.append((float(p["ts"][i]), s, float(p["px"][i]), float(p["cnt"][i]), p["side"][i]))
        out.sort(); return out[-n:]

    def hist(self, s, t, span=900.0, step=5.0):
        q = self.q[s]; g = np.arange(t - span, t + 1e-9, step); ix = np.searchsorted(q["ts"], g, side="right") - 1; ok = ix >= 0; ixc = np.clip(ix, 0, None)
        return {"t": g.tolist(), "nb": [None if (not o or math.isnan(v)) else float(v) for o, v in zip(ok, q["nb"][ixc])], "na": [None if (not o or math.isnan(v)) else float(v) for o, v in zip(ok, q["na"][ixc])]}

    def ml_at(self, t):
        out = {}
        for k, m in (self.ml or {}).items():
            i = int(np.searchsorted(m["ts"], t, side="right")) - 1
            out[k] = None if i < 0 else {"yb": _nan_none(m["yb"][i]), "ya": _nan_none(m["ya"][i]), "age": float(t - m["ts"][i]), "ticker": m["ticker"]}
        return out

def _save(g: Game):
    PACKS.mkdir(parents=True, exist_ok=True); tmp = PACKS / f"{g.id.replace(':', '_')}.pkl.tmp"
    pickle.dump(g, open(tmp, "wb"), protocol=5); tmp.replace(PACKS / f"{g.id.replace(':', '_')}.pkl")

def load_pack(gid: str):
    p = PACKS / f"{gid.replace(':', '_')}.pkl"
    if p.exists():
        try: return pickle.load(open(p, "rb"))
        except Exception: return None
    return None

# ------------------------------------------------------------------------------------------------ h2pace builder
def _strike_of(t): return int(t.rsplit("-", 1)[1]) - 0.5

def build_h2(event_suffix: str) -> Game:
    import pandas as pd, pyarrow.parquet as pq
    g = pd.read_parquet(H2 / "panel/games.parquet"); row = g[g.event == "KXNCAAMBTOTAL-" + event_suffix]
    if row.empty: raise KeyError(event_suffix)
    r = row.iloc[0]; d = r.sched_date; ev = r.event; key = r.game_key; espn = str(r.espn_id)
    nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    pf = [("ticker", ">=", ev + "-"), ("ticker", "<", ev + ".")]; gf = [("ticker", ">=", key + "-"), ("ticker", "<", key + ".")]
    sk = "KXNCAAMBSPREAD-" + event_suffix; sf = [("ticker", ">=", sk + "-"), ("ticker", "<", sk + ".")]
    q = pq.read_table(H2 / f"panel/quotes/{d}.parquet", columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4"], filters=[pf, gf, sf]).to_pandas().sort_values(["ticker", "wall_ns"], kind="stable")
    tickers = sorted([t for t in q.ticker.unique() if t.startswith(ev + "-")], key=lambda t: int(t.rsplit("-", 1)[1]))
    n_tot = len(tickers)
    import re as _re
    def _sp(t):
        suf = t.rsplit("-", 1)[1]; m = _re.match(r"^(.*?)(\d+)$", suf)
        code, n = (m.group(1), int(m.group(2))) if m else (suf, 0)
        return ("home" if code == r.home_code else "away" if code == r.away_code else code), n
    sp_t = sorted([t for t in q.ticker.unique() if t.startswith(sk + "-")], key=lambda t: (_sp(t)[0] != "home", _sp(t)[1]))
    ml_t = [t for t in (key + "-" + r.home_code, key + "-" + r.away_code) if t in set(q.ticker.unique())]
    tickers = tickers + sp_t + ml_t
    qd = {}
    for t, x in q.groupby("ticker", sort=False):
        yb, ya = x.yes_bid_e4.values / 100.0, x.yes_ask_e4.values / 100.0          # cents
        nb = np.where(ya < 100.0, 100.0 - ya, np.nan); na = np.where(yb > 0, 100.0 - yb, np.nan)
        qd[t] = {"ts": x.wall_ns.values / 1e9, "nb": nb, "na": na, "nbs": np.full(len(x), np.nan), "nas": np.full(len(x), np.nan), "yb": yb, "ya": ya}
    tr_parts = []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(H2 / f"ext/trades/date={dd}/*.parquet"))):
            tr_parts.append(pq.read_table(f, columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side", "is_block_trade"], filters=[pf, gf, sf]).to_pandas())
    tr = pd.concat(tr_parts, ignore_index=True) if tr_parts else pd.DataFrame(columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side", "is_block_trade"])
    n_block = int(tr.is_block_trade.sum()); tr = tr[~tr.is_block_trade].sort_values(["ticker", "wall_ns"], kind="stable")
    trd = {t: x for t, x in tr.groupby("ticker", sort=False)}
    st_parts = []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(H2 / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t_ = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "status", "period", "clock_ms", "score_home", "score_away"], filters=[("game_id", "=", espn)]).to_pandas()
            if len(t_): st_parts.append(t_)
    stt = pd.concat(st_parts, ignore_index=True)
    sb = stt[stt.source == "espn_scoreboard"]; sb = (sb if len(sb) >= 20 else stt).sort_values("first_seen_ns", kind="stable")
    sb = sb[sb.score_home.notna() & sb.period.notna()]
    st = {"ts": sb.first_seen_ns.values / 1e9, "period": sb.period.values.astype(int), "clk": sb.clock_ms.fillna(0).values / 1000.0, "home": sb.score_home.values.astype(int),
          "away": sb.score_away.values.astype(int), "status": sb.status.fillna("").values}
    pl_parts = []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(H2 / f"norm/espn_plays/date={dd}/**/*.parquet"), recursive=True)):
            t_ = pq.read_table(f, columns=["espn_game_id", "play_id", "first_seen_ns", "period", "clock", "clock_ms", "type_text", "text", "score_home", "score_away", "scoring_play", "score_value", "team_id", "shooting_play"], filters=[("espn_game_id", "=", espn)]).to_pandas()
            if len(t_): pl_parts.append(t_)
    plays = []
    if pl_parts:
        pp = pd.concat(pl_parts, ignore_index=True).drop_duplicates("play_id").sort_values("first_seen_ns", kind="stable")
        for x in pp.itertuples():
            plays.append({"t": x.first_seen_ns / 1e9, "period": int(x.period) if x.period == x.period else 0, "clock": x.clock, "clock_s": (x.clock_ms or 0) / 1000.0, "type": x.type_text or "", "text": x.text or "",
                          "home": None if x.score_home != x.score_home else int(x.score_home), "away": None if x.score_away != x.score_away else int(x.score_away),
                          "scoring": bool(x.scoring_play), "pts": int(x.score_value) if x.score_value == x.score_value else 0, "team": x.team_id, "shoot": bool(x.shooting_play)})
    tip = float(r.tip_ns) / 1e9
    fin = stt[stt.status == "STATUS_FINAL"]
    end = (fin.first_seen_ns.min() / 1e9 + POST_S) if len(fin) else max(max(v["ts"][-1] for v in qd.values()), tip + 3600)
    # moneyline L1 (home / away tickers; code order from the title "Away at Home")
    ml = {}
    for t, x in q.groupby("ticker", sort=False):
        if t.startswith(key + "-"):
            code = t.rsplit("-", 1)[1]; who = "home" if code == r.home_code else ("away" if code == r.away_code else code)
            ml[who] = {"ticker": t, "ts": x.wall_ns.values / 1e9, "yb": x.yes_bid_e4.values / 100.0, "ya": np.where(x.yes_ask_e4.values >= 10000, np.nan, x.yes_ask_e4.values / 100.0)}
    title = r.title or ev
    away_n, home_n = (title.split(" at ", 1) + [""])[:2] if " at " in title else ("", "")
    pr = []
    for t in tickers:
        x = trd.get(t)
        pr.append(None if x is None else {"ts": x.wall_ns.values / 1e9, "px": x.no_price_e4.values / 100.0, "cnt": x.count_h.values / 100.0, "side": x.taker_side.fillna("").values})
    final_total = None if r.final_total != r.final_total else float(r.final_total)
    fm = None if r.final_margin != r.final_margin else float(r.final_margin)          # home - away
    contracts, strikes, no_wins = [], [], []
    for i, t in enumerate(tickers):
        if i < n_tot:
            k = _strike_of(t); contracts.append({"m": "total", "k": k, "side": None, "tk": t}); strikes.append(k)
            no_wins.append(None if final_total is None else final_total < k + 0.5)        # YES iff final >= suffix = strike + 0.5
        elif i < n_tot + len(sp_t):
            side, n = _sp(t); k = n - 0.5; contracts.append({"m": "spread", "k": k, "side": side, "tk": t}); strikes.append(k)
            yes = None if fm is None else ((fm >= n) if side == "home" else (-fm >= n)) if side in ("home", "away") else None   # team wins by more than n - 0.5
            no_wins.append(None if yes is None else (not yes))
        else:
            side = "home" if t.endswith("-" + str(r.home_code)) else "away"; contracts.append({"m": "ml", "k": 0.0, "side": side, "tk": t}); strikes.append(0.0)
            yes = None if fm is None else ((fm > 0) if side == "home" else (fm < 0)); no_wins.append(None if yes is None else (not yes))
    gm = Game(id="h2:" + event_suffix, source="h2", event=ev, event_suffix=event_suffix, date=d, title=title, home=home_n, away=away_n, home_code=r.home_code, away_code=r.away_code,
              espn_id=espn, tip=tip, contracts=contracts, n_tot=n_tot, t0=tip - PRE_S, t1=float(min(end, tip + 6 * 3600)), final_total=final_total, ot=bool(r.ot) if r.ot is not None else False, tickers=tickers, strikes=strikes,
              no_wins=no_wins, q=[qd[t] for t in tickers], pr=pr, st=st, plays=plays, ml=ml, n_block=n_block, sizes_known=False, has_prints=True,
              holdout=d >= HOLDOUT_FROM, note="L1 only, ~1 Hz, no displayed sizes; prints from the trade tape; block trades excluded")
    gm.marks = marks_for(gm); return gm

# ------------------------------------------------------------------------------------------------ ladder recorder builder
_LD_IDX: dict = {}
def _ld_index(path: Path):
    """byte offsets of every line per event (cached on disk; regex on the line start, no JSON parse)."""
    key = str(path); sz = path.stat().st_size
    c = _LD_IDX.get(key)
    if c and c[0] == sz: return c[1]
    ip = PACKS / f"ldidx_{path.name}.pkl"
    if ip.exists():
        try:
            c = pickle.load(open(ip, "rb"))
            if c[0] == sz: _LD_IDX[key] = c; return c[1]
        except Exception: pass
    idx: dict = {}; pat = re.compile(rb'"event": "([A-Z0-9-]+)"'); off = 0
    with open(path, "rb") as f:
        for line in f:
            m = pat.search(line[:120]); 
            if m: idx.setdefault(m.group(1).decode(), []).append(off)
            off += len(line)
    PACKS.mkdir(parents=True, exist_ok=True); pickle.dump((sz, idx), open(ip, "wb")); _LD_IDX[key] = (sz, idx); return idx

def ld_events():
    out = []
    for p in sorted(glob.glob(str(LD / "2026-*.jsonl"))):
        path = Path(p); idx = _ld_index(path)
        for ev, offs in idx.items(): out.append((path.stem, ev, len(offs)))
    return out

def build_ld(date: str, event: str) -> Game:
    path = LD / f"{date}.jsonl"; offs = _ld_index(path)[event]; rows = []
    with open(path, "rb") as f:
        for o in offs:
            f.seek(o); rows.append(json.loads(f.readline()))
    rows.sort(key=lambda r: r["ts"]); tick = {}
    for r in rows:
        for x in r["rungs"]: tick.setdefault(x[0], []).append((r["ts"], x))
    tickers = sorted(tick, key=lambda t: int(t.rsplit("-", 1)[1])); strikes = [float(tick[t][0][1][1]) for t in tickers]
    qd = []
    for t in tickers:
        ts = np.array([a for a, _ in tick[t]]); X = [x for _, x in tick[t]]
        yb = np.array([x[2] for x in X]) * 100; ya = np.array([x[3] for x in X]) * 100; ybs = np.array([x[6] for x in X], float); yas = np.array([x[7] for x in X], float)
        nb = np.where((ya < 100.0 - 1e-9) & (yas > 0), 100.0 - ya, np.nan); na = np.where((yb > 0) & (ybs > 0), 100.0 - yb, np.nan)
        qd.append({"ts": ts, "nb": np.round(nb, 4), "na": np.round(na, 4), "nbs": np.where(np.isnan(nb), np.nan, yas), "nas": np.where(np.isnan(na), np.nan, ybs), "yb": yb, "ya": ya})
    def clk(s):
        try: m, sec = s.split(":"); return int(m) * 60 + float(sec)
        except Exception: return 0.0
    srows = [r for r in rows if r.get("period") is not None and r.get("home") is not None]
    st = {"ts": np.array([r["ts"] for r in srows]), "period": np.array([int(r["period"]) for r in srows]), "clk": np.array([clk(r["clock"]) for r in srows]), "home": np.array([int(r["home"]) for r in srows]),
          "away": np.array([int(r["away"]) for r in srows]), "status": np.array(["" for _ in srows])}
    plays = []
    for a, b in zip(srows, srows[1:]):
        dh, da = b["home"] - a["home"], b["away"] - a["away"]
        if (dh or da) and 0 < dh + da <= 4 and (dh == 0 or da == 0):
            plays.append({"t": b["ts"], "period": int(b["period"]), "clock": b["clock"], "clock_s": clk(b["clock"]), "type": "Score", "text": f"{'home' if dh else 'away'} +{dh or da} (derived from the score change)",
                          "home": b["home"], "away": b["away"], "scoring": True, "pts": dh or da, "team": "home" if dh else "away", "shoot": False})
    first_live = next((r["ts"] for r in srows if r["period"] >= 1 and clk(r["clock"]) < 1200 - 1), rows[0]["ts"]); tip = first_live
    last = srows[-1] if srows else rows[-1]; end = rows[-1]["ts"] + 60
    final_total = float(last["home"] + last["away"]) if last.get("period", 0) >= 2 and clk(last["clock"]) == 0 else None
    suffix = event.split("-", 1)[1]
    gm = Game(id="ld:" + date + ":" + suffix, source="ld", event=event, event_suffix=suffix, date=date, title=suffix, home="", away="", home_code="", away_code="", espn_id=str(rows[0].get("gid", "")),
              tip=tip, t0=rows[0]["ts"], t1=float(end), final_total=final_total, ot=False, tickers=tickers, strikes=strikes,
              no_wins=[None if final_total is None else final_total < k + 0.5 for k in strikes], q=qd, pr=[None] * len(tickers), st=st, plays=plays, ml={}, n_block=0, sizes_known=True, has_prints=False,
              holdout=True, note="L1 with displayed sizes, ~2 s snapshots; NO prints (quote-cross fills only, low fidelity); no play-by-play; no moneyline")
    gm.marks = marks_for(gm); return gm

def marks_for(g: Game):
    m = [{"t": float(g.tip), "kind": "tip", "label": "Tip-off"}]
    st = g.st
    i = next((i for i in range(len(st["ts"])) if st["period"][i] >= 2), None)
    if i is not None: m.append({"t": float(st["ts"][i]), "kind": "half", "label": "Halftime"})
    m.append({"t": float(g.t1 - POST_S), "kind": "final", "label": "Final"})
    for p in g.plays:
        if "timeout" in p["type"].lower().replace(" ", ""): m.append({"t": float(p["t"]), "kind": "timeout", "label": f"Timeout {p['period']}H {p['clock']}"})
        if p["scoring"]: m.append({"t": float(p["t"]), "kind": "score", "label": f"{p['home']}-{p['away']}"})
    m.sort(key=lambda x: x["t"]); return m

def get_game(gid: str) -> Game:
    g = load_pack(gid)
    if g is not None: return g
    kind, rest = gid.split(":", 1)
    g = build_h2(rest) if kind == "h2" else build_ld(rest.split(":", 1)[0], "KXNCAAMBTOTAL-" + rest.split(":", 1)[1])
    _save(g); return g
