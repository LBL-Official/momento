"""'Our stats by it': the repo's own pace-gap study tables, the user's real fills on the game (read-only), and the notes of each study. Nothing here is a forecast."""
from __future__ import annotations
import json, re
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NB = ROOT / "research" / "ncaab_1h_pace_gap_notebook" / "data"
MY = Path.home() / "MomentoArchive" / "momento-ncaab" / "mytrades"
BANDS = ["<0", "0-10", "10-20", "20-30", "30-40", "40-50", "50+"]; EDGES = [-1, 0, .1, .2, .3, .4, .5, 5]
STUDIES = [("research/ncaab_1h_pace_gap_notebook", "README.md", "1st-half pace-gap notebook (gap = I/S - 2 at the half)"),
           ("research/ncaab_pace_gap_ladder_v2", "REPORT.md", "Pace-gap reversion on the NO ladder (v2)"),
           ("research/ncaab_2h_acceleration_v1", "REPORT.md", "2nd-half acceleration (v1)"),
           ("research/ncaab_ga_oos_v1", "REPORT.md", "GA out-of-sample search (v1)")]

def band_of(gap):
    if gap is None: return None
    i = int(np.digitize([gap], EDGES[1:-1], right=False)[0]); return BANDS[i]

class Stats:
    def __init__(self):
        self.G = pd.read_parquet(NB / "games_1h.parquet"); self.E = pd.read_parquet(NB / "entries_1h.parquet")
        G = self.G; g = G.groupby("band")
        self.bands = []
        for b in BANDS:
            x = G[G.band == b]
            if not len(x): continue
            self.bands.append({"band": b, "n": int(len(x)), "under_I": round(float(x.under_I.mean()), 3), "miss": round(float(x.miss.mean()), 2), "miss_lo": round(float(x.miss.mean() - 1.96 * x.miss.std() / max(len(x), 1) ** .5), 2),
                               "miss_hi": round(float(x.miss.mean() + 1.96 * x.miss.std() / max(len(x), 1) ** .5), 2), "luck_pts": None if x.luck_pts.notna().sum() == 0 else round(float(x.luck_pts.mean()), 1)})
        E = self.E; e = E[(E.atm_offset >= 1) & (E.no_bid >= 40) & (E.no_bid <= 75)]    # ITM NO (strike above the ATM one, frozen at the half), NO bid 40-75c: the notebook's selection
        self.itm = []
        for b in BANDS:
            x = e[e.band == b]
            if not len(x): continue
            self.itm.append({"band": b, "n_entries": int(len(x)), "n_games": int(x.espn_id.nunique()), "win": round(float(x.no_wins.mean()), 3), "ev_c": round(float(x.pnl_settle_c.mean()), 2)})
        self.itm_all = {"n_entries": int(len(e)), "n_games": int(e.espn_id.nunique()), "win": round(float(e.no_wins.mean()), 3), "ev_c": round(float(e.pnl_settle_c.mean()), 2), "mean_bid": round(float(e.no_bid.mean()), 1)}
        self.span = (str(G.date.min()), str(G.date.max()), int(len(G)))
        self.notes = []
        for d, f, title in STUDIES:
            p = ROOT / d / f; txt = p.read_text() if p.exists() else ""
            m = re.search(r"##\s*(Answer|Verdict)[^\n]*\n+(.*?)(?=\n##|\Z)", txt, re.S)
            body = (m.group(2).strip() if m else txt.strip()).split("\n")[0:2]
            self.notes.append({"title": title, "path": f"{d}/{f}", "text": re.sub(r"\*\*", "", " ".join(body))[:420]})
        self.fills = None

    def half_row(self, key):
        x = self.G[self.G.espn_id == key]
        if x.empty: return None
        r = x.iloc[0]; f = lambda v, n=3: None if v != v else round(float(v), n)
        return {"gap": f(r.gap, 4), "band": r.band, "S": f(r.H1, 0), "I": f(r.I, 2), "ppa": f(r.ppa), "xpa": f(r.xpa), "luck_pts": f(r.luck_pts, 1), "final_total": f(r.final_total, 0), "miss": f(r.miss, 1)}

    def for_gap(self, gap):
        b = band_of(gap)
        return {"band": b, "bands": self.bands, "itm_by_band": self.itm, "itm_all": self.itm_all, "span": self.span, "notes": self.notes,
                "this_band": next((x for x in self.bands if x["band"] == b), None), "this_itm": next((x for x in self.itm if x["band"] == b), None)}

    def real_fills(self, event_suffix):
        if self.fills is None:
            L = []
            for n in ("fills", "fills_recent", "dsuncat_fills"):
                try:
                    d = json.load(open(MY / f"{n}.json")); L += d if isinstance(d, list) else d.get("fills", [])
                except Exception: pass
            seen = {}; 
            for f in L: seen[f.get("fill_id") or f.get("trade_id")] = f
            self.fills = list(seen.values())
        out = []
        for f in self.fills:
            if event_suffix in (f.get("market_ticker") or ""):
                out.append({"t": float(f["ts"]), "ticker": f["market_ticker"], "side": f.get("side"), "action": f.get("action"), "count": float(f["count_fp"]), "no_px": float(f["no_price_dollars"]),
                            "yes_px": float(f["yes_price_dollars"]), "taker": bool(f.get("is_taker")), "fee": float(f.get("fee_cost") or 0)})
        out.sort(key=lambda x: x["t"]); return out
