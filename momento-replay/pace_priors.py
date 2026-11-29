"""League shooting priors from the frozen half-time table (research/ncaab_1h_pace_gap_notebook/data/games_1h.parquet): sum(made)/sum(att) over all games with shot data."""
from pathlib import Path
import math
_P = Path(__file__).resolve().parents[1] / "research" / "ncaab_1h_pace_gap_notebook" / "data" / "games_1h.parquet"
def _load():
    try:
        import pandas as pd
        g = pd.read_parquet(_P); ok = g.fga.notna() & g.tpa.notna() & g.fta.notna() & (g.pm2 >= 0) & (g.fga2 > 0); g = g[ok]
        return {"p2": float(g.pm2.sum() / g.fga2.sum()), "p3": float(g.tpm.sum() / g.tpa.sum()), "pf": float(g.ftm.sum() / g.fta.sum()), "n_games": int(len(g)), "src": str(_P.name)}
    except Exception as e:
        return {"p2": 0.50, "p3": 0.33, "pf": 0.71, "n_games": 0, "src": f"fallback ({e})"}
PRIORS = _load()
