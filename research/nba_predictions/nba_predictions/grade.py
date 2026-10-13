"""Grading, per-author benchmarks and per-game consensus.

Graded pick = the latest PRE-TIP capture per (game, source, author, market). If an author only has post-tip
captures for a game (a retroactive run), the latest one is graded as `retro`: shown, never counted in the
benchmark or its interval.

Benchmark per (source, author, market): W-L-P, hit rate with a Wilson 95% interval, Brier / log loss where
the author states a probability, split by season type, plus a shrunk skill estimate used to weight the
consensus: posterior mean hit rate under a Beta(PRIOR, PRIOR) prior centred on 50%, so a new or short-record
author starts at ~50% and earns weight only with a record.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .core import pick_key

PRIOR = 20.0          # pseudo-picks per side: an author needs ~a full season to move far from 50%
Z95 = 1.959964


def wilson(w: int, n: int, z: float = Z95) -> tuple[float | None, float | None]:
    if n == 0:
        return None, None
    p = w / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(c - h, 4), round(c + h, 4)


def latest_per_key(picks: list[dict]) -> list[dict]:
    """One pick per key: the latest pre-tip capture, else the latest post-tip one (retro)."""
    best: dict[tuple, dict] = {}
    for p in picks:
        k = pick_key(p)
        cur = best.get(k)
        rank = (p["capture"] == "pre_tip", p["captured_at"])
        if cur is None or rank > (cur["capture"] == "pre_tip", cur["captured_at"]):
            best[k] = p
    return list(best.values())


def outcome(p: dict, g: dict) -> dict | None:
    """{'result': W|L|P, 'y': 1/0 for the probability score, 'line_used': x} or None when ungradable."""
    if g.get("home_score") is None or g.get("status") != "STATUS_FINAL":
        return None
    hs, as_ = g["home_score"], g["away_score"]
    close = g.get("close") or {}
    if p["market"] == "moneyline":
        won = (hs > as_) if p["side"] == "home" else (as_ > hs)
        return {"result": "W" if won else "L", "y": int(won), "line_used": None}
    if p["market"] == "spread":
        line = p["line"]
        if line is None and close.get("spread_home") is not None:
            line = close["spread_home"] if p["side"] == "home" else -close["spread_home"]
        if line is None:
            return None
        margin = (hs - as_) if p["side"] == "home" else (as_ - hs)
        v = margin + line
        return {"result": "P" if v == 0 else "W" if v > 0 else "L", "y": int(v > 0), "line_used": line}
    line = p["line"] if p["line"] is not None else close.get("total")
    if line is None:
        return None
    v = (hs + as_) - line
    if p["side"] == "under":
        v = -v
    return {"result": "P" if v == 0 else "W" if v > 0 else "L", "y": int(v > 0), "line_used": line}


def graded(picks: list[dict], games: dict[str, dict]) -> list[dict]:
    out = []
    for p in latest_per_key(picks):
        g = games.get(p["event_id"])
        o = outcome(p, g) if g else None
        out.append({**p, **(o or {"result": None})})
    return out


def _stats(rows: list[dict]) -> dict:
    w = sum(r["result"] == "W" for r in rows)
    l_ = sum(r["result"] == "L" for r in rows)
    pu = sum(r["result"] == "P" for r in rows)
    n = w + l_
    lo, hi = wilson(w, n)
    pr = [r for r in rows if r.get("prob") is not None and r["result"] in ("W", "L")]
    brier = sum((r["prob"] - r["y"]) ** 2 for r in pr) / len(pr) if pr else None
    ll = (sum(-math.log(max(1e-6, r["prob"] if r["y"] else 1 - r["prob"])) for r in pr) / len(pr)) if pr else None
    mean_p = sum(r["prob"] for r in pr) / len(pr) if pr else None
    return {"w": w, "l": l_, "p": pu, "n": n, "hit": round(w / n, 4) if n else None, "ci_lo": lo, "ci_hi": hi,
            "skill": round((w + PRIOR) / (n + 2 * PRIOR), 4),
            "n_prob": len(pr), "brier": None if brier is None else round(brier, 4),
            "logloss": None if ll is None else round(ll, 4),
            "mean_prob": None if mean_p is None else round(mean_p, 4)}


def benchmarks(rows: list[dict]) -> list[dict]:
    """rows = graded(). Only pre-tip, graded rows count; retro rows are counted separately."""
    by: dict[tuple, list] = defaultdict(list)
    retro: dict[tuple, int] = defaultdict(int)
    meta: dict[tuple, dict] = {}
    for r in rows:
        if r["result"] is None:
            continue
        k = (r["source"], r["author"], r["market"])
        meta[k] = {"source": r["source"], "author": r["author"], "kind": r["kind"], "market": r["market"]}
        if r["capture"] == "pre_tip":
            by[k].append(r)
        else:
            retro[k] += 1
    out = []
    for k in set(by) | set(retro):
        rs = by.get(k, [])
        b = {**meta[k], **_stats(rs), "retro_n": retro.get(k, 0),
             "by_season": {st: _stats([r for r in rs if r["season_type"] == st])
                           for st in sorted({r["season_type"] for r in rs})},
             "last30": _stats(sorted(rs, key=lambda r: r["tip"])[-30:])}
        out.append(b)
    out.sort(key=lambda b: (-(b["n"]), -(b["hit"] or 0)))
    return out


def skill_lookup(bench: list[dict]) -> dict[tuple, float]:
    return {(b["source"], b["author"], b["market"]): b["skill"] for b in bench}


def consensus(game_picks: list[dict], skill: dict[tuple, float]) -> dict:
    """Per market: raw votes, skill-weighted lean, mean model / market probability (home or over terms)."""
    out = {}
    for mkt, sides in (("moneyline", ("home", "away")), ("spread", ("home", "away")), ("total", ("over", "under"))):
        ps = [p for p in game_picks if p["market"] == mkt]
        votes = {s: [] for s in sides}
        wsum = {s: 0.0 for s in sides}
        for p in ps:
            if p["kind"] in ("expert", "model"):
                votes[p["side"]].append(p["author"])
                sk = skill.get((p["source"], p["author"], mkt), 0.5)
                # log-odds of the author's shrunk hit rate; a no-record author contributes 0
                wsum[p["side"]] += math.log(sk / (1 - sk)) if 0 < sk < 1 else 0.0
        n = sum(len(v) for v in votes.values())
        first = sides[0]

        def p_first(p):
            return p["prob"] if p["side"] == first else 1 - p["prob"]

        model_p = [p_first(p) for p in ps if p["kind"] == "model" and p.get("prob") is not None]
        market_p = {p["author"]: round(p_first(p), 4) for p in ps if p["kind"] == "market" and p.get("prob") is not None}
        pub = [p for p in ps if p["kind"] == "public"]
        out[mkt] = {
            "n": n,
            "votes": {s: sorted(v) for s, v in votes.items()},
            "share_" + first: round(len(votes[first]) / n, 4) if n else None,
            "weighted_lean": round(wsum[first] - wsum[sides[1]], 4),
            "model_prob_" + first: round(sum(model_p) / len(model_p), 4) if model_p else None,
            "n_models": len(model_p),
            "market_prob_" + first: market_p,
            "public": [{"source": p["source"], "side": p["side"], "share": p["weight"], "line": p["line"],
                        "note": p["note"]} for p in pub],
        }
    return out
