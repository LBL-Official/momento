"""Play-by-play -> event cascade tokens for NCAAB (ESPN college plays in the STRYKE-NCAAB store).

Kinds (11): START (virtual, one per period), 2M 2X 3M 3X (field goals made / missed), FTM FTX (free throws), OREB DREB, TOV, FOUL.
Ignored on purpose: substitutions, timeouts, steals / blocks (attached to turnovers / misses), jump balls, dead-ball rebounds, technical fouls,
challenges, period / game markers. Their time is absorbed into the duration of the next kept event (declared simplification).
Token = (kind, team in {0 home, 1 away}); the model predicts (kind, flip) where flip = "acting team differs from the previous event's team"."""
from __future__ import annotations

from pathlib import Path

import numpy as np

KINDS = ("START", "2M", "2X", "3M", "3X", "FTM", "FTX", "OREB", "DREB", "TOV", "FOUL")
K = {k: i for i, k in enumerate(KINDS)}
_SHOT = {"JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot"}
_EC: dict = {}


def kind_of(type_text: str, text: str | None, scoring, score_value) -> int | None:
    t = type_text or ""
    if t in _SHOT:
        three = (score_value == 3) if scoring else ("three point" in (text or "").lower())
        return K["3M" if three else "2M"] if scoring else K["3X" if three else "2X"]
    if t == "MadeFreeThrow":
        return K["FTM"] if scoring else K["FTX"]
    if t == "Offensive Rebound":
        return K["OREB"]
    if t == "Defensive Rebound":
        return K["DREB"]
    if t == "Lost Ball Turnover":
        return K["TOV"]
    if t == "PersonalFoul":
        return K["FOUL"]
    return None


def load_events(db: Path, season: str, home_of: dict) -> dict:
    """{gid: {kind, team, period, clock, hs, as_}} arrays in play order. home_of: gid -> home team id (str)."""
    import duckdb
    p = Path(db)
    key = (str(p), p.stat().st_mtime_ns, season)
    if key in _EC:
        return _EC[key]
    con = duckdb.connect(str(p), read_only=True)
    try:
        con.execute("SET memory_limit='1GB'"); con.execute("SET threads=2")
        cur = con.execute("""SELECT game_id, period, clock_seconds, type_text, text, team_id, scoring, score_value, home_score, away_score
                             FROM plays WHERE season = ? AND type_text IN ('JumpShot','LayUpShot','DunkShot','TipShot','Shot','MadeFreeThrow','Offensive Rebound',
                                  'Defensive Rebound','Lost Ball Turnover','PersonalFoul') ORDER BY game_id, seq""", [season])
        per: dict = {}
        while True:
            rows = cur.fetchmany(100_000)
            if not rows:
                break
            for gid, per_, clk, tt, tx, tid, sc, sv, hs, as_ in rows:
                gid = str(gid)
                h = home_of.get(gid)
                if h is None or tid is None or per_ is None or clk is None:
                    continue
                k = kind_of(tt, tx, bool(sc), sv)
                if k is None:
                    continue
                team = 0 if str(tid) == h else 1
                per.setdefault(gid, []).append((k, team, int(per_), float(clk), int(hs or 0), int(as_ or 0)))
    finally:
        con.close()
    out = {}
    for gid, v in per.items():
        a = np.array(v, dtype=float)
        out[gid] = {"kind": a[:, 0].astype(np.int8), "team": a[:, 1].astype(np.int8), "period": a[:, 2].astype(np.int8), "clock": a[:, 3], "hs": a[:, 4].astype(np.int16), "as_": a[:, 5].astype(np.int16)}
    _EC[key] = out
    return out


def _C():
    from ncaab_machine import m234_common as C
    return C


def period_len(p: int) -> float:
    st = _C().structure()
    return st["reg_len"] if p <= st["n_reg"] else st["ot_len"]


def pclass_of(p: int) -> int:
    """0 = first regulation period, 1 = later regulation periods, 2 = overtime (structure from the rules interface)."""
    st = _C().structure()
    return 2 if p > st["n_reg"] else (0 if p == 1 else 1)


def bonus_flags(nf) -> tuple:
    """(one_and_one, double) flags for a team-foul count, from the rules interface (NCAAB: 1-and-1 at 7-9, double from 10, per half)."""
    b = _C().structure()["bonus"]
    k = b[min(int(nf), len(b) - 1)]
    return float(k == "one_and_one"), float(k == "two")


def transitions(ev: dict):
    """Yield per-transition arrays for one game: prev_kind, prev_team, kind, flip, dur, period_class, late, diff_prev (score diff from prev-team view)."""
    kind, team, per, clk, hs, as_ = ev["kind"], ev["team"], ev["period"], ev["clock"], ev["hs"], ev["as_"]
    n = len(kind)
    pk, pt, dur, dif, pcl, pclk, nfp, nfo = [], [], [], [], [], [], [], []
    st = _C().structure(); counts = [0, 0]
    prev_k = prev_t = None; prev_clk = None; prev_p = None; prev_h = prev_a = 0
    for i in range(n):
        if per[i] != prev_p:     # period start: virtual START whose team is the OPPOSITE of the first actor (so flip=1 for the opening event)
            if st["reset"].get(int(per[i]), False):
                counts = [0, 0]
            prev_k, prev_t, prev_clk, prev_p = K["START"], 1 - int(team[i]), period_len(int(per[i])), int(per[i])
            prev_h, prev_a = (int(hs[i - 1]), int(as_[i - 1])) if i > 0 else (0, 0)
        d = max(prev_clk - clk[i], 0.0)
        diff = (prev_h - prev_a) if prev_t == 0 else (prev_a - prev_h)
        pk.append(prev_k); pt.append(prev_t); dur.append(d); dif.append(diff); pcl.append(pclass_of(int(per[i]))); pclk.append(prev_clk); nfp.append(counts[prev_t]); nfo.append(counts[1 - prev_t])
        if kind[i] == K["FOUL"]:
            counts[int(team[i])] += 1
        prev_k, prev_t, prev_clk = int(kind[i]), int(team[i]), clk[i]
        prev_h, prev_a = int(hs[i]), int(as_[i])
    pk, pt = np.array(pk), np.array(pt)
    return {"prev_kind": pk, "prev_team": pt, "kind": kind.astype(int), "flip": (team != pt).astype(int), "dur": np.array(dur), "diff": np.array(dif, float),
            "pclass": np.array(pcl), "nf_prev": np.array(nfp), "nf_other": np.array(nfo), "late": (np.array(pclk) < 120.0).astype(float)}
