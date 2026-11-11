"""Hypothesis G on real fills: does a maker who is SHORT the wing of a team-total ladder (sold a cheap 'over', or
bought an expensive one) earn more to settlement than one who is long it?  Compared with total and spread ladders.
Maker result to settlement = (100 * result - price) for a YES buyer, mirrored for a seller; cents per contract,
contracts-weighted, game-clustered CI.  Output: out/wings.json
"""
import glob, json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from jd.common import split_of  # noqa: E402
from s06_micro import CM, OUT, cmean  # noqa: E402

FWD = {f"KXNBAGAME-26NOV10{x}" for x in ("MILNYK", "BOSPHI", "LACPHX", "MIAUTA", "ORLSAC", "OKCPOR")}
rows = []; games = []
for gi, f in enumerate(f for f in sorted(glob.glob(f"{CM}/prep/*.npz")) if os.path.basename(f)[:-4] not in FWD):
    z = np.load(f, allow_pickle=True); meta = json.loads(str(z["meta"])); games.append(meta["game"])
    t = z["t"]; N = len(t); mid = (z["bid"].astype(float) + z["ask"].astype(float)) / 2
    tt, tj, ty, tn, tk = z["tt"], z["tj"], z["ty"].astype(float), z["tn"].astype(float), z["tk"]
    for j, s in enumerate(meta["specs"]):
        r = z["result"][j]
        if s[5] == "WINNER" or not r == r:
            continue
        a, b = np.searchsorted(tj, [j, j + 1])
        if b <= a:
            continue
        i = np.searchsorted(t, tt[a:b], side="right") - 1
        ok = (i >= 0) & (i < N - 1)
        i = i[ok]; y = ty[a:b][ok]; n = tn[a:b][ok]; k = tk[a:b][ok]
        m0 = mid[i, j]; ok = np.isfinite(m0) & (m0 >= 5) & (m0 <= 95) & (z["tau"][i] > 2 / 48)
        i, y, n, k, m0 = i[ok], y[ok], n[ok], k[ok], m0[ok]
        if not len(i):
            continue
        sgn = np.where(k, -1.0, 1.0)                     # maker bought YES (+1) or sold YES (-1)
        over = m0 if s[3] > 0 else 100 - m0              # price of 'variable above the strike'
        long_over = sgn * (1 if s[3] > 0 else -1)        # +1: maker is long 'over'
        fam = {"TEAM_TOTAL": 0, "TOTAL": 1, "SPREAD": 2}[s[5]]
        rows.append(np.c_[np.full(len(i), gi), n, np.full(len(i), fam), over, long_over, (100 * r - y) * sgn, (mid[np.minimum(i + 60, N - 1), j] - y) * sgn])
P = np.vstack(rows); g = P[:, 0].astype(int); w = P[:, 1]
sp = np.array([split_of(x) for x in games])[g]
res = dict(games=len(games))
for fam, nm in ((0, "TEAM_TOTAL"), (1, "TOTAL"), (2, "SPREAD")):
    d = {}
    for lab, m in (("maker SHORT a cheap over (5-20c)", (P[:, 3] < 20) & (P[:, 4] < 0)), ("maker LONG a cheap over (5-20c)", (P[:, 3] < 20) & (P[:, 4] > 0)),
                   ("maker SHORT a cheap over (20-35c)", (P[:, 3] >= 20) & (P[:, 3] < 35) & (P[:, 4] < 0)), ("maker LONG a cheap over (20-35c)", (P[:, 3] >= 20) & (P[:, 3] < 35) & (P[:, 4] > 0)),
                   ("at the money (35-65c), any side", (P[:, 3] >= 35) & (P[:, 3] <= 65)),
                   ("maker LONG a dear over (65-80c)", (P[:, 3] > 65) & (P[:, 3] <= 80) & (P[:, 4] > 0)), ("maker SHORT a dear over (65-80c)", (P[:, 3] > 65) & (P[:, 3] <= 80) & (P[:, 4] < 0)),
                   ("maker LONG a dear over (80-95c)", (P[:, 3] > 80) & (P[:, 4] > 0)), ("maker SHORT a dear over (80-95c)", (P[:, 3] > 80) & (P[:, 4] < 0)),
                   ("SHORT THE WINGS (sold <35c or bought >65c)", ((P[:, 3] < 35) & (P[:, 4] < 0)) | ((P[:, 3] > 65) & (P[:, 4] > 0))),
                   ("LONG THE WINGS (bought <35c or sold >65c)", ((P[:, 3] < 35) & (P[:, 4] > 0)) | ((P[:, 3] > 65) & (P[:, 4] < 0)))):
        m = m & (P[:, 2] == fam)
        if m.sum() < 200:
            continue
        v = cmean(P[m, 5], w[m], g[m]); v3 = cmean(P[m, 6], w[m], g[m])
        d[lab] = dict(contracts_per_game=round(float(w[m].sum() / len(games))), settle_c=[round(x, 2) for x in v], m300_c=[round(x, 2) for x in v3])
        if lab.startswith("SHORT THE WINGS") or lab.startswith("LONG THE WINGS"):
            for s_ in ("train", "validation", "test"):
                mm = m & (sp == s_); vv = cmean(P[mm, 5], w[mm], g[mm])
                d[lab][s_] = [round(x, 2) for x in vv]
    res[nm] = d
json.dump(res, open(f"{OUT}/wings.json", "w"), indent=1)
for k, v in res.items():
    if isinstance(v, dict):
        print(k)
        for n, x in v.items():
            print("   ", n.ljust(46), x)
