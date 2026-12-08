"""DEV-only choice of the trailing-level half-life: forecast each DEV date's realised points per possession (team-game weighted) from games strictly before it
with an exponentially weighted mean (half-life H days; None = expanding mean); pick H minimising the squared error of the daily level forecast
(weighted by games). Writes ROOT/level_dev.json. Evaluation block never read."""
import json, sys, pathlib
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import level as LV
rows = team_rows(); dev = [r for r in rows if r["date"] <= DEV_LAST]
dates = sorted({r["date"] for r in dev}); use = [d for d in dates if sum(1 for r in dev if r["date"] < d) >= 800]
res = {}
for H in (None, 30.0, 14.0, 10.0, 7.0, 5.0, 3.0, 2.0, 1.0):
    se = n = 0.0; bias = 0.0
    for d in use:
        f, w = LV.ewma_ppp(dev, d, H)
        day = [r for r in dev if r["date"] == d]
        a = sum(r["pts"] for r in day) / sum(r["poss"] for r in day); m = len(day)
        se += m * (a - f) ** 2; bias += m * (f - a); n += m
    res[str(H)] = {"rmse_ppp": float(np.sqrt(se / n)), "mean_forecast_minus_actual": float(bias / n), "n": int(n), "dates": len(use)}
    print(H, res[str(H)])
best = min(res, key=lambda k: res[k]["rmse_ppp"])
(ROOT / "level_dev.json").write_text(json.dumps({"best_half_life_days": None if best == "None" else float(best), "table": res, "dev_last": DEV_LAST}, indent=1))
print("best", best)
