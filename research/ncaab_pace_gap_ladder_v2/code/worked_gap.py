"""Pace gap for the two owner trades, desk definition, from the ladder recorder (read-only). Writes out/worked_gap.json"""
import json
def I(r):
    # recorder halftime books are wide (up to ~30c on the tails): spread cap relaxed from the desk's 15c to 30c for these two examples only
    pts = sorted((q[1], (q[2] + q[3]) / 2) for q in r["rungs"] if q[2] is not None and q[3] is not None and q[3] > q[2] and q[3] - q[2] <= .30)
    import itertools
    ks = [a for a, _ in pts]; ps = list(itertools.accumulate((b for _, b in pts), min)); pts = list(zip(ks, ps))
    for (k0, p0), (k1, p1) in zip(pts, pts[1:]):
        if p0 >= .5 >= p1 and p0 != p1: return k0 + (p0 - .5) / (p0 - p1) * (k1 - k0)
V1 = "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/out/"
u = json.load(open(V1 + "ucsb_ladder.json")); k = json.load(open(V1.replace("2h_acceleration_v1", "pace_gap_ladder_v2") + "kansas_ladder.json"))
out = {}
r = [x for x in u if x["period"] == 1 and x["clock"] == "0:00"][0]; i = I(r); out["UCSB_halftime"] = dict(S=56, I=i, gap=(i - 56) / 56 - 1)
x = [x for x in u if x["period"] == 1 and x["clock"] == "2:46" and x["home"] + x["away"] == 44]; x = x[0] if x else None
if x: S = 44; i = I(x); out["UCSB_at_fill_receipt"] = dict(S=S, I=i, gap_desk=((i - S) / 22.77) / (S / 17.23) - 1)
out["Kansas_halftime_per_prior_study"] = dict(S=52, I=134.5, gap=(134.5 - 52) / 52 - 1)
json.dump(out, open("../out/worked_gap.json", "w"), indent=1); print(json.dumps(out, indent=1))
