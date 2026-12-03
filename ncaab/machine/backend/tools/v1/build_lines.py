"""Pre-tip market lines per game from the STRYKE-NCAAB ESPN scoreboard snapshots (DraftKings via ESPN): the LAST snapshot with
state 'pre' (before tip) that carries odds. NOT a closing line: snapshots are ~2-4 per day, so the line can be hours old.
Output ROOT/prep/lines.parquet: game_id, snap_ns, tip_utc, home_spread (home-relative, negative = home favoured), total, home_ml, away_ml."""
import gzip, json, pathlib, sys
import pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
RAW = ROOT / "raw_scoreboard"
best = {}
for f in sorted(RAW.glob("*/*.json.gz")):
    meta = json.loads(f.with_name(f.name.replace(".json.gz", ".meta.json")).read_text())
    ns = int(meta["received_at_ns"])
    d = json.load(gzip.open(f))
    for e in d.get("events", []):
        c = e["competitions"][0]
        if e["status"]["type"]["state"] != "pre" or not c.get("odds"):
            continue
        o = c["odds"][0]
        home = next(t for t in c["competitors"] if t["homeAway"] == "home")
        sp, ou = o.get("spread"), o.get("overUnder")
        if sp is None or ou is None:
            continue
        # ESPN `spread` is the HOME team's spread when homeTeamOdds.favorite else the away ... normalise via the favourite flag
        hf = bool(o.get("homeTeamOdds", {}).get("favorite"))
        af = bool(o.get("awayTeamOdds", {}).get("favorite"))
        mag = abs(float(sp))
        hs = -mag if hf else (mag if af else float(sp))
        ml = o.get("moneyline") or {}
        def ml_of(side):
            v = ((ml.get(side) or {}).get("close") or {}).get("odds")
            try: return float(str(v).replace("EVEN", "100"))
            except Exception: return None
        row = dict(game_id=e["id"], snap_ns=ns, tip_utc=e["date"], home_spread=hs, total=float(ou), home_ml=ml_of("home"), away_ml=ml_of("away"),
                   fav_flags=(hf, af))
        if e["id"] not in best or ns >= best[e["id"]]["snap_ns"]:
            best[e["id"]] = row
df = pd.DataFrame(best.values())
df.to_parquet(PREP / "lines.parquet")
g = games()
m = g.merge(df, on="game_id", how="left")
print("lines", len(df), "of", len(g), "completed games; with ML", int(df.home_ml.notna().sum()))
print(m.groupby("date").agg(n=("game_id", "size"), lines=("total", lambda s: int(s.notna().sum()))).T.to_string())
print(df.head(3).to_string())
