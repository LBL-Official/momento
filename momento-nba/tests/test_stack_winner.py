"""Run: /Users/user/Desktop/Momento-machine-v1/.venv-v1/bin/python tests/test_stack_winner.py  (plain asserts; needs the V1 repo + archive stores).
Checks: (1) scalar STACK twin == the registered runner's own design()/sigmoid()/clip on dev-season records to 1e-9; (2) the E game-table loader reproduces the study's elo_table p_E (2023-24) to 1e-9;
(3) missing-member rule (M6/M7 -> deviation 0, M5/M8 -> NO_MEMBERS, E served alone, no imputation); (4) JSON invariants and atomic write."""
import json, os, sys, tempfile
import numpy as np
B = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"); sys.path.insert(0, B)
import stack_winner_data as sw
V1 = sw.V1
for sub in ("tools/v1", "machine/marketeval", "machine/mcs"):
    sys.path.insert(0, os.path.join(V1, sub))
import ensemble_stack_runner as R
from simquality_runner import elo_table

coef = json.load(open(sw.COEFFS))["fits"]["STACK"]["coefficients"]
beta = np.array([coef[n] for n in R.names("STACK")])
tab = elo_table(seasons=("2023-24",), max_date=R.PREGAME_MAX_DATE)
rows = R.build_records(tab); A = R.arrays(rows)
pr = np.clip(R.sigmoid(A["lE"] + R.design(A, "STACK") @ beta), R.EPS, 1 - R.EPS)
idx = list(range(0, len(rows), 7))[:150] + [i for i, r in enumerate(rows) if any(v is None for v in r["mem"].values())][:30]   # includes cold-start records (missing M6/M7)
worst = 0.0
for i in idx:
    p, zero = sw.stack_p(rows[i]["pE"], rows[i]["mem"], coef)
    worst = max(worst, abs(p - pr[i]))
    assert set(zero) == {m for m, v in rows[i]["mem"].items() if v is None}
assert worst < 1e-9, worst
print("(1) stack == runner on", len(idx), "dev records, max abs diff", worst)

# (2) loader reproduces the study E for 2023-24
allg, cov = sw.games_frame([])
ev, _, _ = sw.elo_E(allg, "2023-24")
e = ev.set_index("gid").p_E; t = tab.set_index("gid").p_E; common = t.index.intersection(e.index)
assert len(common) > 1200 and float(np.abs(e[common] - t[common]).max()) < 1e-9
print("(2) E == elo_table on", len(common), "games")

# (3) missing-member rule through make()
slate = [{"gid": "0022600310", "away": "LAC", "home": "GSW", "tip": "2026-11-30T01:15:00Z"}, {"gid": "0022600311", "away": "MIN", "home": "SAC", "tip": "2026-11-30T01:45:00Z"},
         {"gid": "0022600312", "away": "WAS", "home": "CHA", "tip": "2026-11-30T23:45:00Z"}]
orig = sw.members_for
def fake(sl, path=sw.SHADOW):
    m, n = orig(sl, path)
    m["0022600310"]["M7"] = None            # allowed: deviation 0
    m["0022600311"]["M8"] = None            # not allowed: STACK not available
    m["0022600312"]["M5"] = None
    return m, n
sw.members_for = fake
o = sw.make(slate)
g0, g1, g2 = (o["games"][k] for k in ("0022600310", "0022600311", "0022600312"))
assert g0["status"] == "OK" and g0["members_zero_dev"] == ["M7"] and g0["serve"] == "STACK"
mm = {k: (v["p_home"] if v else None) for k, v in g0["members"].items()}
assert abs(g0["p_home_stack"] - sw.stack_p(g0["p_home_E"], mm, coef)[0]) < 2e-6 + 1e-9   # E rounded to 6 d.p. in the file
for g, miss in ((g1, "M8"), (g2, "M5")):
    assert g["status"] == "NO_MEMBERS" and g["p_home_stack"] is None and g["serve"] == "E" and g["p_home_serve"] == g["p_home_E"] and miss in g["stack_status"]
sw.members_for = orig
print("(3) missing-member rule ok")

# (4) invariants + atomic write
o = sw.make(slate)
assert o["verified"] is False and "development grade" in o["label"] and o["coefficients_sha256"] == sw.sha256(sw.COEFFS)
for g in o["games"].values():
    assert (g["status"] == "OK") == (g["serve"] == "STACK") == (g["p_home_stack"] is not None)
    assert g["status"] != "NO_E" or g["p_home_E"] is None
    for k, v in g["members"].items():
        if v: assert v["version"] == sw.VERSIONS[k] and v["known_at"] < g["tip"].replace("Z", "+00:00") or v["known_at"][:19] < g["tip"][:19]
d = tempfile.mkdtemp(); p = os.path.join(d, "s.json"); sw.write(o, p)
assert json.load(open(p))["n_games"] == 3 and not os.path.exists(p + ".tmp")
print("(4) invariants ok\nALL OK")
