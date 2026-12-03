"""Fits release 1.0.0 on ALL available 2026-27 rows and writes a frozen coefficient snapshot, registered append-only (sha256)
in REGISTRY.json. Also writes fit_summary.json for the report. Run AFTER the evaluation (it uses the EVAL block as training)."""
import dataclasses, hashlib, json, sys, pathlib
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import releases as R, estimation as E
VER = sys.argv[1] if len(sys.argv) > 1 else "1.0.0"
from ncaab_machine import context as CX
spec = R.load(f"ncaab-machine-mcs1/{VER}")
rows = CX.add_context(team_rows()) if spec["settings"].get("requires_context") else team_rows()
tt = max(r["date"] for r in rows)
cs = R.fit_for_release(spec, rows, train_through=tt)
snap = ROOT.parent.parent.parent / "ncaab/machine/releases/ncaab-machine-mcs1/coefficients"
snap = pathlib.Path(__file__).resolve().parents[3] / "releases/ncaab-machine-mcs1/coefficients"
snap.mkdir(exist_ok=True)
body = (json.dumps(dataclasses.asdict(cs), indent=1, sort_keys=True, default=float) + "\n").encode()
sha = hashlib.sha256(body).hexdigest()
name = f"{VER}-train-through-{tt}.json"
(snap / name).write_bytes(body)
regp = snap.parent / "REGISTRY.json"
reg = json.loads(regp.read_text())
reg["coefficient_snapshots"][name] = {"release": VER, "sha256": sha, "train_through": tt, "n_team_rows": len(rows), "fingerprint": cs.fingerprint}
regp.write_text(json.dumps(reg, indent=1, sort_keys=True) + "\n")
# summary
T = cs.teams
sd_off = {r: float(np.std([v["off"][r][0] for v in T.values()])) for r in E.RATES}
sd_def = {r: float(np.std([v["def"][r][0] for v in T.values()])) for r in E.RATES}
n_g = np.array([v["n_games"] for v in T.values()])
pace = sorted(((t, v["pace_rel"][0], v["n_games"]) for t, v in T.items() if v["n_games"] >= 5), key=lambda x: x[1])
summ = {"train_through": tt, "n_rows": len(rows), "n_teams": len(T), "median_games_per_team": float(np.median(n_g)),
        "league": {k: v for k, v in cs.league.items() if k != "duration_q"}, "home": cs.home,
        "home_z": {r: cs.home[r][0] / cs.home[r][1] for r in cs.home},
        "sd_team_offsets_off": sd_off, "sd_team_offsets_def": sd_def,
        "home_team_dev_range_make2": ([min(v["make2"][0] for v in cs.home_team.values()), max(v["make2"][0] for v in cs.home_team.values())] if cs.home_team else None),
        "cov": cs.cov, "pace_rel_range_ge5": [pace[0], pace[-1]], "fingerprint": cs.fingerprint, "snapshot": name, "snapshot_sha256": sha}
(ROOT / ("fit_summary.json" if VER == "1.0.0" else f"fit_summary_{VER}.json")).write_text(json.dumps(summ, indent=1, default=float))
print(json.dumps(summ, indent=1, default=float)[:3500])
