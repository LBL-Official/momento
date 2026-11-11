"""Attempts to break the 'real maker fills are profitable' finding (out/real_fill_checks.json).

Splits the team-total prints in the 20-80c band by: print size, where the trade price sat against the book one
second earlier (at the touch / through it / inside it), chronological split, period, and concentration by game.
Maker result = mid 60 s / 300 s later, and settlement, minus the trade price (mirror for a maker who sold), cents.
"""
import glob, json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from jd.common import split_of  # noqa: E402
from s06_micro import CM, OUT, cmean  # noqa: E402

FWD = {f"KXNBAGAME-26NOV10{x}" for x in ("MILNYK", "BOSPHI", "LACPHX", "MIAUTA", "ORLSAC", "OKCPOR")}


def rows(f5, gi):
    z = np.load(f5, allow_pickle=True); z1 = np.load(f5.replace("/prep/", "/prep1/"), allow_pickle=True)
    meta = json.loads(str(z["meta"]))
    t = z["t"]; N = len(t); t1 = z1["t"]
    mid = (z["bid"].astype(float) + z["ask"].astype(float)) / 2
    b1 = np.where(z1["bid"] == 255, np.nan, z1["bid"].astype(float)); a1 = np.where(z1["ask"] == 255, np.nan, z1["ask"].astype(float))
    tt, tj, ty, tn, tk = z["tt"], z["tj"], z["ty"].astype(float), z["tn"].astype(float), z["tk"]
    out = []
    for j, s in enumerate(meta["specs"]):
        if s[5] != "TEAM_TOTAL":
            continue
        c = 0 if s[1] == "H" else 1
        a, b = np.searchsorted(tj, [j, j + 1])
        if b <= a:
            continue
        i = np.searchsorted(t, tt[a:b], side="right") - 1
        k1 = np.clip(np.searchsorted(t1, tt[a:b] - 1_000_000_000, side="right") - 1, 0, len(t1) - 1)     # book at least 1 s before the print
        ok = (i >= 0) & (i < N - 1)
        i, k1 = i[ok], k1[ok]; y = ty[a:b][ok]; n = tn[a:b][ok]; k = tk[a:b][ok]
        m0 = mid[i, j]
        ok = np.isfinite(m0) & (m0 >= 20) & (m0 <= 80) & (z["tau"][i] > 2 / 48)
        i, k1, y, n, k = i[ok], k1[ok], y[ok], n[ok], k[ok]
        if not len(i):
            continue
        sgn = np.where(k, -1.0, 1.0)
        bb, aa = b1[k1, j], a1[k1, j]
        touch = np.where(k, aa, bb)                                  # the level a taker would hit
        rel = np.where(~np.isfinite(touch), 3, np.where(y == touch, 0, np.where((y - touch) * np.where(k, 1, -1) > 0, 1, 2)))   # 0 at, 1 through, 2 inside, 3 no book
        x = -z["slope"][i, j].astype(float) * z["dflex"][i, c] * sgn
        out.append(np.c_[np.full(len(i), gi), n, rel, aa - bb, z["period"][i], x, (mid[np.minimum(i + 12, N - 1), j] - y) * sgn, (mid[np.minimum(i + 60, N - 1), j] - y) * sgn,
                         (100 * z["result"][j] - y) * sgn])
    return np.vstack(out) if out else np.zeros((0, 9))


def main():
    files = [f for f in sorted(glob.glob(f"{CM}/prep/*.npz")) if os.path.basename(f)[:-4] not in FWD and os.path.exists(f.replace("/prep/", "/prep1/"))]
    games = [os.path.basename(f)[:-4] for f in files]
    P = np.vstack([rows(f, i) for i, f in enumerate(files)])
    g = P[:, 0].astype(int); w = P[:, 1]
    sp = np.array([split_of(x) for x in games])[g]

    def row(m):
        o = dict(prints=int(m.sum()), contracts_per_game=round(float(w[m].sum() / len(games)), 0), share=round(float(w[m].sum() / w.sum()), 3))
        for nm, c in (("m60", 6), ("m300", 7), ("settle", 8)):
            v = cmean(P[m, c], w[m], g[m]); o[nm] = [None if x is None else round(x, 2) for x in v]
        return o
    res = dict(games=len(games), all=row(np.ones(len(P), bool)))
    res["by_print_size"] = {nm: row((w >= a) & (w < b)) for nm, a, b in (("< 10 contracts", 0, 10), ("10-100", 10, 100), ("100-1000", 100, 1000), (">= 1000", 1000, 1e12))}
    res["by_price_vs_book_1s_earlier"] = {nm: row(P[:, 2] == c) for c, nm in ((0, "at the touch"), (1, "through the touch (touch had gone)"), (2, "inside the spread"), (3, "no usable book"))}
    res["at_touch_by_spread"] = {nm: row((P[:, 2] == 0) & (P[:, 3] >= a) & (P[:, 3] < b)) for nm, a, b in (("<= 2c", 0, 2.5), ("3-4c", 2.5, 4.5), ("5-6c", 4.5, 6.5), (">= 7c", 6.5, 99))}
    res["at_touch_by_residual"] = {nm: row((P[:, 2] == 0) & (P[:, 5] >= a) & (P[:, 5] < b)) for nm, a, b in (("adverse <= -1.5c", -99, -1.5), ("neutral", -1.5, 1.5), ("favourable >= 1.5c", 1.5, 99))}
    res["by_split"] = {s: row(sp == s) for s in ("train", "validation", "test")}
    res["spread_ge_5c_by_split"] = {s: row((sp == s) & (P[:, 3] >= 4.5)) for s in ("train", "validation", "test")}
    res["by_period"] = {f"Q{int(q)}": row(P[:, 4] == q) for q in (1, 2, 3, 4)}
    # concentration: per-game $ at 300 s and at settlement
    for nm, c in (("m300", 7), ("settle", 8)):
        ok = np.isfinite(P[:, c])
        pg = np.bincount(g[ok], weights=(P[ok, c] * w[ok]) / 100, minlength=len(games))
        res[f"per_game_dollars_{nm}"] = dict(mean=round(float(pg.mean()), 1), median=round(float(np.median(pg)), 1), share_games_positive=round(float((pg > 0).mean()), 3),
                                             worst=round(float(pg.min()), 1), best=round(float(pg.max()), 1), top5_games_share_of_total=round(float(np.sort(pg)[-5:].sum() / pg.sum()), 3))
    ok = np.isfinite(P[:, 7]); d = P[ok, 7] * w[ok] / 100; o = np.argsort(-np.abs(d))
    res["top_1pct_prints_share_of_abs_dollars_300s"] = round(float(np.abs(d[o[:max(1, len(o) // 100)]]).sum() / np.abs(d).sum()), 3)
    json.dump(res, open(f"{OUT}/real_fill_checks.json", "w"), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
