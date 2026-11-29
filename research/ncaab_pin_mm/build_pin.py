"""Pinnacle NCAA totals fair series from the divergence recordings (read-only). One fit (mu, sigma) per event per >= 5 s, game total (num_0).
Output out/pin_series.pkl: {event_id: {home, away, starts, rt[], mu[], sigma[], live[]}}"""
import glob, gzip, json, pickle, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "momento-ncaab")); import pin
SRC = Path.home() / "MomentoArchive/divergence/data/pinnacle_basketball"; OUT = Path(__file__).parent / "out"; OUT.mkdir(exist_ok=True)
lo, hi = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("20261112-00", "20261124-12")
series = {}; n_rec = n_fit = 0
for f in sorted(glob.glob(str(SRC / "*.jsonl.gz"))):
    tag = Path(f).name[:11]
    if not (lo <= tag <= hi): continue
    for line in gzip.open(f, "rt"):
        try: d = json.loads(line)
        except Exception: continue
        e = d.get("ev") or {}
        if e.get("league_name") != "NCAA": continue
        n_rec += 1
        tot = ((e.get("periods") or {}).get("num_0") or {})
        if tot.get("status", "open") != "open": continue
        rt = float(d["rt"]); s = series.setdefault(e["event_id"], {"home": e["home"], "away": e["away"], "starts": e["starts"], "rt": [], "mu": [], "sigma": [], "live": [], "parent": e.get("parent_id")})
        if s["rt"] and rt - s["rt"][-1] < 5.0: continue
        fit = pin.fit_totals(tot.get("totals") or {})
        if not fit: continue
        n_fit += 1; s["rt"].append(rt); s["mu"].append(fit["mu"]); s["sigma"].append(fit["sigma"]); s["live"].append(d.get("k") == "live" or e.get("event_type") == "live")
    print(tag, "records", n_rec, "fits", n_fit, "events", len(series), flush=True)
series = {k: {**v, **{a: np.array(v[a]) for a in ("rt", "mu", "sigma", "live")}} for k, v in series.items() if len(v["rt"]) > 3}
pickle.dump(series, open(OUT / "pin_series.pkl", "wb")); print("events kept", len(series), "live fits", sum(int(v["live"].sum()) for v in series.values()), "prematch fits", sum(int((~v["live"]).sum()) for v in series.values()))
