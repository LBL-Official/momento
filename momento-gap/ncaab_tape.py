"""NCAAB market timeline from the order book, at quote-level granularity (PRIVATE), plus the ESPN score by game minute (public-safe).

Source (read-only): the exported momento-replay game packs (`momento-replay/web/data/games/*.json.gz`), i.e. the archive's Kalshi L1 totals ladder
(NO bid / NO ask in cents, change-only + 20 s heartbeat, receipt-stamped) and the ESPN game state (period, clock, score) of the same game.
For each game and each game-clock minute e = 0..40 (the first state row at or after elapsed e) it samples every strike's NO bid / ask as of that instant.

  ~/MomentoArchive/gap/ncaab_scores.json         {game: [total score at elapsed minute 0..40]}            public-safe (ESPN score / clock only)
  ~/MomentoArchive/gap/private/ncaab_tl.json     {game: {K, nb[strike][e], na[strike][e], I[e], sd[e], spr[e]}}   Kalshi-derived: never committed
"""
import gzip, json, math, os, sys
from pathlib import Path
import numpy as np
import gap_lib as L

WEB = L.REPO / "momento-replay/web"
E = list(range(0, 41))


def elapsed(per, clk):
    if per is None or per < 1: return -1.0
    c = (clk or 0.0) / 60.0
    return 20.0 - c if per == 1 else 40.0 - c if per == 2 else 40.0 + (5.0 - c) + 5.0 * (per - 3)


def median_sd(Ks, pover):
    o = np.argsort(Ks); K = np.array(Ks)[o]; p = np.minimum.accumulate(np.array(pover)[o])
    def at(q):
        for i in range(len(K) - 1):
            if p[i] >= q >= p[i + 1] and p[i] > p[i + 1]:
                return K[i] + (p[i] - q) / (p[i] - p[i + 1]) * (K[i + 1] - K[i])
        return float("nan")
    I = at(0.5); k16, k84 = at(0.16), at(0.84)
    return I, ((k16 - k84) / 2 if np.isfinite(k16) and np.isfinite(k84) else float("nan"))


def build_game(path):
    p = json.load(gzip.open(path))
    st = p["st"]; per = st["per"]; clk = st["clk"]; ts = np.array(st["t"], float)
    el = np.array([elapsed(a, b) for a, b in zip(per, clk)])
    tot = np.array(st["h"]) + np.array(st["a"])
    idx_of, scores, tgrid = {}, [], []
    for e in E:
        ok = np.where((el >= e) & (np.array(per) >= 1))[0]
        if len(ok) == 0 or (e > 0 and el[ok[0]] > e + 3):
            scores.append(None); tgrid.append(None); continue
        i = int(ok[0]); scores.append(int(tot[i])); tgrid.append(float(ts[i]))
    q = p["q"]; strikes = p["strikes"]
    istot = [c.get("m") == "total" for c in p["contracts"]]            # the pack mixes total / spread / team-total contracts: keep the game-total ladder only
    def l1(si, t, W=60.0):
        """The strike's NO bid / ask: the last quote at or before t if two-sided, else the first two-sided quote within W seconds after t (as the study's panel does)."""
        a = np.array(q[si]["t"]); i = int(np.searchsorted(a, t, side="right")) - 1
        for j in range(max(i, 0), len(a)):
            if a[j] > t + W: break
            if j == i and t - a[j] > 600: continue
            nb_, na_ = q[si]["nb"][j], q[si]["na"][j]
            if nb_ is not None and na_ is not None and nb_ == nb_ and na_ == na_ and na_ > nb_:
                return nb_, na_
        return None, None
    nb, na, keep = [], [], []
    t20 = tgrid[20]
    for si, K in enumerate(strikes):
        if not istot[si]: continue
        rb, ra = [], []
        for t in tgrid:
            x, y = (None, None) if t is None else l1(si, t)
            rb.append(x); ra.append(y)
        if all(v is None for v in rb): continue                   # every total strike that was ever two-sided is kept (nothing held back)
        keep.append(K); nb.append(rb); na.append(ra)
    I, sd, spr = [], [], []
    for j in range(len(E)):
        ks = [K for K, b, a in zip(keep, nb, na) if b[j] is not None and a[j] is not None]
        po = [1 - (b[j] + a[j]) / 200.0 for b, a in zip(nb, na) if b[j] is not None and a[j] is not None]   # P(over) = 1 - NO mid
        sp = [a[j] - b[j] for b, a in zip(nb, na) if b[j] is not None and a[j] is not None]
        if len(ks) >= 4:
            i_, s_ = median_sd(ks, po)
            I.append(None if not np.isfinite(i_) else round(float(i_), 2)); sd.append(None if not np.isfinite(s_) else round(float(s_), 2))
        else:
            I.append(None); sd.append(None)
        spr.append(round(float(np.median(sp)), 1) if sp else None)
    r = lambda v: [None if x is None else round(float(x), 1) for x in v]
    return p["event_suffix"], scores, dict(K=keep, nb=[r(v) for v in nb], na=[r(v) for v in na], I=I, sd=sd, spr=spr)


def main():
    idx = json.load(open(WEB / "data/index.json"))["games"]
    want = set(L.load_games("ncaab").event.str.replace("KXNCAAMBTOTAL-", ""))
    sc, tl = {}, {}
    for g in idx:
        suf = g["id"].split(":")[-1]
        if suf not in want: continue
        try:
            k, s, t = build_game(WEB / g["file"])
        except Exception as e:
            print("skip", g["id"], e); continue
        sc[k] = s; tl[k] = t
    L.ARCHIVE.mkdir(parents=True, exist_ok=True); (L.ARCHIVE / "private").mkdir(exist_ok=True)
    (L.ARCHIVE / "ncaab_scores.json").write_text(json.dumps(sc, separators=(",", ":")))
    (L.ARCHIVE / "private/ncaab_tl.json").write_text(json.dumps(tl, separators=(",", ":")))
    print(len(sc), "games; with half I:", sum(1 for v in tl.values() if v["I"][20] is not None))


if __name__ == "__main__":
    main()
