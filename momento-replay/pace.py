"""Pace-gap quantities as they evolve (definitions from research/ncaab_1h_pace_gap_notebook: gap = [(I-S)/left] / [S/elapsed] - 1, equals I/S - 2 at the half).
I = the market-implied total = the strike where the Kalshi YES mid crosses 50% (interpolated, fresh two-sided quotes only). PPA / xPA / luck from the ESPN
play-by-play seen so far (h2 source only), league priors from every game in games_1h.parquet (leave-one-game-out is not applied live; descriptive)."""
from __future__ import annotations
import math
from bisect import bisect_right
from pace_priors import PRIORS
from pin import cross50

FRESH_S = 60.0

def implied_total(game, t):
    pts = []
    for s, k in enumerate(game.strikes):
        nb, na, _, _ = game.l1(s, t); age = game.l1_age(s, t)
        if nb is None or na is None or age is None or age > FRESH_S or na <= nb or (na - nb) > 20: continue
        pts.append((k, 1.0 - (nb + na) / 200.0))                # YES mid = P(total > strike)
    return cross50(pts), len(pts)

def shots(game, t):
    pl = game.plays; ts = game._play_ts if hasattr(game, "_play_ts") else None
    if ts is None: ts = game._play_ts = [p["t"] for p in pl]
    n = bisect_right(ts, t); fga = tpa = tpm = fgm = fta = ftm = 0
    for p in pl[:n]:
        if not p["shoot"]: continue
        tx = p["text"].lower()
        if "free throw" in tx:
            fta += 1; ftm += 1 if p["scoring"] else 0
        else:
            fga += 1; fgm += 1 if p["scoring"] else 0
            if "three point" in tx or "3-point" in tx or "three-point" in tx: tpa += 1; tpm += 1 if p["scoring"] else 0
    return fga, fgm, tpa, tpm, fta, ftm

def metrics(game, t):
    st = game.state_at(t); I, n = implied_total(game, t)
    out = {"implied_total": None if I is None else round(I, 2), "n_strikes_used": n, "state_age": None if st is None else round(st["age"], 1)}
    if st is None or st["elapsed"] <= 0: out["note"] = "pre-tip"; return out
    S = st["home"] + st["away"]; e = st["elapsed"]; left = max(40.0 - e, 0.0)
    out.update(score=S, elapsed=round(e, 2), obs_pace40=None if e < 1 else round(S / e * 40, 1))
    if e >= 3 and left > 0 and I is not None and S > 0 and I > S:
        impl_rate = (I - S) / left; obs_rate = S / e
        out.update(impl_rate=round(impl_rate, 3), obs_rate=round(obs_rate, 3), gap=round(impl_rate / obs_rate - 1, 4), impl_pace40=round(S + impl_rate * left, 1))
    elif e < 3: out["note"] = "gap needs >= 3 elapsed minutes"
    if game.plays and e > 0:
        fga, fgm, tpa, tpm, fta, ftm = shots(game, t); att = fga + 0.44 * fta; fga2 = fga - tpa
        pts = 2 * (fgm - tpm) + 3 * tpm + ftm
        out["shots"] = {"fga": fga, "fgm": fgm, "tpa": tpa, "tpm": tpm, "fta": fta, "ftm": ftm, "att": round(att, 1)}
        if att >= 20:
            ppa = pts / att; xpa = (fga2 * PRIORS["p2"] * 2 + tpa * PRIORS["p3"] * 3 + fta * PRIORS["pf"]) / att
            out["ppa"], out["xpa"], out["luck_pts"] = round(ppa, 3), round(xpa, 3), round((ppa - xpa) * att, 1)
        else: out["shots"]["note"] = "PPA/xPA need >= 20 attempts"
    elif not game.plays: out["shots"] = None
    return out
