"""Export compact JSON for the interactive page (one array, one record per line)."""
import json, math
from pathlib import Path
import numpy as np, pandas as pd
D = Path(__file__).resolve().parents[1]; G = pd.read_parquet(D / "data/games_1h.parquet").reset_index(drop=True); E = pd.read_parquet(D / "data/entries_1h.parquet")
def r(x, n=2): return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), n)
idx = {g: i for i, g in enumerate(G.espn_id)}
rows = [dict(i=i, e=str(g.event).replace("KXNCAAMBTOTAL-", ""), d=str(g.date)[5:], sp=g.split, H1=int(g.H1), I=r(g.I, 1), gap=r(100 * g.gap, 1), F=int(g.final_total), miss=r(g.miss, 1), mg=r(g.margin, 0), p40=r(g.pace40, 0), ppp=r(g.ppp), tp=r(100 * g.tp_pct, 0) if pd.notna(g.tp_pct) else None,
             fta=r(g.fta_rate), ex=r(g.surprise, 1), vol=r(g.vol_med), sd=r(g.mkt_sd, 1), spr=r(g.spread_med, 0), ra=r(g.rem_actual, 0), ri=r(g.rem_implied, 1), ppa=r(g.ppa, 3), xpa=r(g.xpa, 3), lk=r(g.luck_pts, 1), p2=r(100 * g.p2_pct, 0) if pd.notna(g.p2_pct) else None) for i, g in enumerate(G.itertuples())]
(D / "artifact/games.json").write_text("[\n" + ",\n".join(json.dumps(x, separators=(",", ":")) for x in rows) + "\n]")
er = [[idx[r_.espn_id], round(r_.entry_c, 1), int(r_.atm_offset), int(bool(r_.no_wins)), round(r_.pnl_settle_c, 2), None if pd.isna(r_.dnto_c) else round(r_.dnto_c, 1)] for r_ in E.itertuples() if r_.espn_id in idx]
(D / "artifact/entries.json").write_text("[\n" + ",\n".join(json.dumps(x, separators=(",", ":")) for x in er) + "\n]")
print(len(rows), "games", len(er), "entries")
