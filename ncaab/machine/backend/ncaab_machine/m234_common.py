"""Shared point-in-time (PIT) data layer for the NCAAB transpositions of M2 / M3 / M4 (V1 program, 2026-12-03).

Source: the STRYKE-NCAAB DuckDB store, opened read_only (DuckDB memory capped). 2026-27 ONLY: the standing owner rule is that NCAAB models
train and calibrate on 2026-27 data only. Older seasons in the store may be read ONLY by tests with `infra_only=True`, which stamps the
result NOT_FOR_FORECASTS; they never feed a forecast, a fit or a calibration.

PIT rules (matrix row 19): a game contributes to features/training for a target game only if its ET date is STRICTLY BEFORE the target's ET date
and (when the store has one) its `pit_known_at_ns` <= the cutoff. Features of a game are computed from that team's EARLIER games only; the
table is built chronologically by date group so a same-date game never sees another same-date game.

Pure numpy / stdlib + duckdb. No pandas.
"""
from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import numpy as np

SEASON = "2026-27"
BOX = ("points", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")
MIN_GAMES = 3                 # cold start: fewer earlier games than this -> no forecast (never filled)
NOT_FOR_FORECASTS = "NOT_FOR_FORECASTS"


class PitError(RuntimeError):
    """A PIT / season rule would be violated."""


def db_path() -> Path:
    env = os.environ.get("NCAAB_M234_DB")
    if env:
        return Path(env)
    env = os.environ.get("NCAAB_STRYKE_DATA")
    root = Path(env) if env else (Path.home() / "MomentoArchive" / "ncaab" / "stryke" if sys.platform == "darwin" else Path("/var/lib/momento/ncaab/stryke"))
    return root / "db" / "ncaab_stryke.duckdb"          # same layout as supervisor.stryke_db_path


def _d(x) -> dt.date:
    return x if isinstance(x, dt.date) and not isinstance(x, dt.datetime) else dt.date.fromisoformat(str(x)[:10])


def poss_of(b: dict, o: dict) -> float:
    """Dean-Oliver style possession estimate averaged over both teams (symmetric)."""
    p1 = b["fga"] - b["oreb"] + b["tov"] + 0.475 * b["fta"]
    p2 = o["fga"] - o["oreb"] + o["tov"] + 0.475 * o["fta"]
    return 0.5 * (p1 + p2)


@dataclass
class G:
    """One completed game with both box scores (box values are the final totals: usable ONLY for games strictly before the target)."""
    gid: str
    date: dt.date
    pit_ns: int | None
    home: str
    away: str
    neutral: bool
    hp: int
    ap: int
    periods: int
    bh: dict
    ba: dict

    @property
    def poss(self) -> float:
        return poss_of(self.bh, self.ba)


@dataclass
class Hist:
    """All completed games of one season (chronological) + per-team logs + participation rows."""
    season: str
    games: list[G]
    infra_only: bool = False
    db: str | None = None
    players: list[dict] = field(default_factory=list)
    log: dict = field(default_factory=dict)         # team -> list[(date, gid_index, side)] chronological
    _idx: dict = field(default_factory=dict)        # team -> (dates list) for bisect

    def build_index(self) -> "Hist":
        self.games.sort(key=lambda g: (g.date, g.gid))
        log: dict[str, list] = {}
        for i, g in enumerate(self.games):
            log.setdefault(g.home, []).append((g.date, i, "h"))
            log.setdefault(g.away, []).append((g.date, i, "a"))
        self.log = log
        self._idx = {t: [x[0] for x in v] for t, v in log.items()}
        return self

    def rows_before(self, team: str, date: dt.date, cutoff_ns: int | None = None) -> list[tuple[G, str]]:
        """The team's games dated strictly before `date` (ET), PIT-known by cutoff_ns, oldest first."""
        v = self.log.get(team, [])
        k = bisect.bisect_left(self._idx.get(team, []), date)
        out = []
        for (_, i, side) in v[:k]:
            g = self.games[i]
            if cutoff_ns is not None and g.pit_ns is not None and g.pit_ns > cutoff_ns:
                continue
            out.append((g, side))
        return out

    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for g in self.games[-50:]:
            h.update(f"{g.gid}|{g.hp}|{g.ap}".encode())
        return h.hexdigest()[:16] + f":{len(self.games)}"


_CACHE: dict = {}


def load_history(db: Path | None = None, season: str = SEASON, *, infra_only: bool = False, with_players: bool = True) -> Hist:
    """Load completed games + box scores (+ player participation) read-only. Cached per (path, mtime, season)."""
    if season != SEASON and not infra_only:
        raise PitError(f"season {season} refused: NCAAB models train/calibrate on {SEASON} only (infra_only=True is for infrastructure tests, output is {NOT_FOR_FORECASTS})")
    import duckdb
    p = Path(db) if db else db_path()
    if not p.exists():
        raise FileNotFoundError(f"STRYKE-NCAAB store not found: {p}")
    key = (str(p), p.stat().st_mtime_ns, season, with_players)
    if key in _CACHE:
        return _CACHE[key]
    con = duckdb.connect(str(p), read_only=True)
    try:
        con.execute("SET memory_limit='1GB'")
        con.execute("SET threads=2")
        rows = con.execute("""SELECT g.game_id, g.date_et, g.pit_known_at_ns, g.neutral_site, g.home_team_id, g.away_team_id, g.home_score, g.away_score, g.periods,
                                     t.team_id, t.home, t.points, t.fgm, t.fga, t.fg3m, t.fg3a, t.ftm, t.fta, t.oreb, t.dreb, t.ast, t.stl, t.blk, t.tov, t.pf
                              FROM games g JOIN team_game t ON t.game_id = g.game_id
                              WHERE g.season = ? AND g.completed AND g.home_score IS NOT NULL AND g.home_team_id IS NOT NULL AND g.away_team_id IS NOT NULL""",
                           [season]).fetchall()
        per: dict[str, dict] = {}
        for r in rows:
            gid = r[0]
            e = per.setdefault(gid, {"meta": r[:9], "box": {}})
            e["box"][str(r[9])] = {k: (v or 0) for k, v in zip(BOX, r[11:])}
        games = []
        for gid, e in per.items():
            _, date, pit, neu, h, a, hs, as_, per_ = e["meta"]
            h, a = str(h), str(a)
            if h not in e["box"] or a not in e["box"] or h == a:
                continue
            g = G(str(gid), _d(date), int(pit) if pit is not None else None, h, a, bool(neu), int(hs), int(as_), int(per_ or 2), e["box"][h], e["box"][a])
            if g.poss < 45 or g.bh["fga"] < 20 or g.ba["fga"] < 20:      # defective feed (same rule as the M1 release)
                continue
            games.append(g)
        players = []
        if with_players:
            pr = con.execute("""SELECT p.game_id, g.date_et, p.team_id, p.athlete_id, p.minutes, p.starter, p.did_not_play
                                FROM player_game p JOIN games g ON g.game_id = p.game_id WHERE p.season = ? AND g.completed""", [season]).fetchall()
            players = [{"game_id": str(a), "date": str(b), "team_id": str(c), "athlete_id": str(d), "minutes": float(e or 0.0), "starter": bool(f), "did_not_play": bool(g_)}
                       for (a, b, c, d, e, f, g_) in pr]
    finally:
        con.close()
    h = Hist(season, games, infra_only, str(p), players).build_index()
    _CACHE[key] = h
    return h


# ----------------------------------------------------------------------------------------------------------- team form (PIT)
FORM_NAMES = ("net10", "net5", "ortg10", "drtg10", "pace10", "efg10", "oefg10", "tov10", "otov10", "orb10", "ftr10", "fg3r10", "margin10")


def _side(g: G, side: str):
    return (g.bh, g.ba, g.hp, g.ap) if side == "h" else (g.ba, g.bh, g.ap, g.hp)


def game_vec(g: G, side: str) -> dict:
    """Per-game per-team rates (this team's perspective), from FINAL box totals of g. Regulation-equivalent pace."""
    b, o, pts, opts = _side(g, side)
    pos = g.poss
    ot = max(g.periods - 2, 0)
    return {"ortg": 100.0 * pts / pos, "drtg": 100.0 * opts / pos, "pace": pos * 40.0 / (40.0 + 5.0 * ot),
            "efg": (b["fgm"] + 0.5 * b["fg3m"]) / max(b["fga"], 1), "oefg": (o["fgm"] + 0.5 * o["fg3m"]) / max(o["fga"], 1),
            "tov": b["tov"] / pos, "otov": o["tov"] / pos, "orb": b["oreb"] / max(b["oreb"] + o["dreb"], 1), "ftr": b["fta"] / max(b["fga"], 1),
            "fg3r": b["fg3a"] / max(b["fga"], 1), "margin": float(pts - opts), "pts": float(pts), "opts": float(opts)}


def team_form(rows: list[tuple[G, str]]) -> dict | None:
    """Rolling-form vector from a team's EARLIER games (oldest first). None = cold start (< MIN_GAMES): never filled."""
    if len(rows) < MIN_GAMES:
        return None
    vs = [game_vec(g, s) for (g, s) in rows]
    w10, w5 = vs[-10:], vs[-5:]
    m = lambda arr, k: float(np.mean([v[k] for v in arr]))
    f = {"net10": m(w10, "ortg") - m(w10, "drtg"), "net5": m(w5, "ortg") - m(w5, "drtg"), "ortg10": m(w10, "ortg"), "drtg10": m(w10, "drtg"),
         "pace10": m(w10, "pace"), "efg10": m(w10, "efg"), "oefg10": m(w10, "oefg"), "tov10": m(w10, "tov"), "otov10": m(w10, "otov"),
         "orb10": m(w10, "orb"), "ftr10": m(w10, "ftr"), "fg3r10": m(w10, "fg3r"), "margin10": m(w10, "margin"), "n_games": float(len(vs))}
    return f


def rest_days(rows: list[tuple[G, str]], date: dt.date) -> float:
    return float(min((date - rows[-1][0].date).days, 7)) if rows else 7.0


# ----------------------------------------------------------------------------------------------------------- availability (participation proxy)
def miss_shares(hist: Hist, team: str, date: dt.date) -> dict:
    """Participation-based availability proxy, PIT (games dated before `date`). NOT an injury report (none exists for college):
    share of the team's usual minutes (avg minutes over its last 10 games / 200) held by REGULAR players (avg >= 15) who missed the
    team's last game / last 2+ games. Outcome-free, no fitted parameters. Players never seen playing are not candidates."""
    key = ("_pl", id(hist))
    if key not in _CACHE:
        idx: dict[str, dict] = {}
        for r in hist.players:
            idx.setdefault(r["team_id"], {}).setdefault(r["date"], {})[r["athlete_id"]] = r
        _CACHE[key] = idx
    idx = _CACHE[key]
    days = sorted(d for d in idx.get(team, {}) if d < date.isoformat())
    if len(days) < MIN_GAMES:
        return {"miss_last": 0.0, "miss_2plus": 0.0, "known": 0.0}
    # a team's games are keyed by date (double-headers do not occur in D1)
    ath: dict[str, list] = {}
    for gi, d in enumerate(days):
        for a, r in idx[team][d].items():
            if r["minutes"] > 0 and not r["did_not_play"]:
                ath.setdefault(a, []).append((gi, r["minutes"]))
    n = len(days)
    ml = m2 = 0.0
    for a, lst in ath.items():
        l10 = [m for (gi, m) in lst if gi >= n - 10]
        avg = sum(l10) / min(n, 10)
        if avg < 15.0:
            continue
        last = lst[-1][0]
        streak = n - 1 - last
        if streak >= 1:
            ml += avg / 200.0
        if streak >= 2:
            m2 += avg / 200.0
    return {"miss_last": ml, "miss_2plus": m2, "known": 1.0}


# ----------------------------------------------------------------------------------------------------------- pregame feature vector (M2)
M2_FEATURES = tuple(f"d_{k}" for k in FORM_NAMES) + ("s_pace10", "s_ortg10", "s_drtg10", "d_rest", "neutral", "d_miss_last", "d_miss_2plus", "min_games")


def pregame_features(hist: Hist, home: str, away: str, date: dt.date, neutral: bool, cutoff_ns: int | None = None, *, with_avail: bool = True) -> dict | None:
    rh, ra = hist.rows_before(home, date, cutoff_ns), hist.rows_before(away, date, cutoff_ns)
    fh, fa = team_form(rh), team_form(ra)
    if fh is None or fa is None:
        return None
    x = {f"d_{k}": fh[k] - fa[k] for k in FORM_NAMES}
    x.update({"s_pace10": fh["pace10"] + fa["pace10"], "s_ortg10": fh["ortg10"] + fa["ortg10"], "s_drtg10": fh["drtg10"] + fa["drtg10"],
              "d_rest": rest_days(rh, date) - rest_days(ra, date), "neutral": 1.0 if neutral else 0.0, "min_games": min(fh["n_games"], fa["n_games"])})
    if with_avail:
        mh, ma = miss_shares(hist, home, date), miss_shares(hist, away, date)
        x["d_miss_last"], x["d_miss_2plus"] = mh["miss_last"] - ma["miss_last"], mh["miss_2plus"] - ma["miss_2plus"]
    else:
        x["d_miss_last"] = x["d_miss_2plus"] = 0.0
    return x


def training_table(hist: Hist, before: dt.date, feat_fn, cutoff_ns: int | None = None) -> dict:
    """Rows for every completed game dated < `before`, features from EARLIER games only (as-of), plus the three targets.
    Returns {X: list[dict], y_win, y_margin, y_total, dates, gids}. Games with a cold-start side are absent (not imputed)."""
    X, yw, ym, yt, dates, gids = [], [], [], [], [], []
    for g in hist.games:
        if g.date >= before:
            break
        if cutoff_ns is not None and g.pit_ns is not None and g.pit_ns > cutoff_ns:
            continue
        x = feat_fn(hist, g.home, g.away, g.date, g.neutral, cutoff_ns)
        if x is None:
            continue
        X.append(x); yw.append(1.0 if g.hp > g.ap else 0.0); ym.append(float(g.hp - g.ap)); yt.append(float(g.hp + g.ap)); dates.append(g.date); gids.append(g.gid)
    return {"X": X, "y_win": np.array(yw), "y_margin": np.array(ym), "y_total": np.array(yt), "dates": dates, "gids": gids}


def matrix(rows: Iterable[dict], names: tuple[str, ...]) -> np.ndarray:
    return np.array([[r[k] for k in names] for r in rows], dtype=float).reshape(-1, len(names))


# ----------------------------------------------------------------------------------------------------------- output helpers
def quantiles(samples: np.ndarray) -> dict:
    qs = {f"q{int(p*100):02d}": float(np.quantile(samples, p)) for p in (0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95)}
    return {"mean": float(np.mean(samples)), "sd": float(np.std(samples)), **qs}


def resid_dist(mean: float, resid: np.ndarray) -> dict:
    """Predictive distribution = point forecast + empirical out-of-fold residual quantiles (no Gaussian assumption)."""
    return quantiles(mean + resid)


def season_gate(hist: Hist) -> dict:
    return {"season": hist.season, "status": NOT_FOR_FORECASTS if hist.infra_only else "ok"}


def code_fingerprint(*paths: str) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(Path(p).read_bytes())
    return h.hexdigest()[:16]


def jsonable(o):
    return json.loads(json.dumps(o, default=lambda x: float(x) if hasattr(x, "__float__") else str(x)))


def platt_fit(p: np.ndarray, y: np.ndarray):
    """1-D logistic (Platt) calibrator on logit(p). Returns (a, b) with p' = sigmoid(a*logit(p)+b). Needs both classes."""
    from sklearn.linear_model import LogisticRegression
    z = np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4))).reshape(-1, 1)
    m = LogisticRegression(C=1e4, solver="lbfgs").fit(z, y)
    return float(m.coef_[0, 0]), float(m.intercept_[0])


def platt_apply(p: np.ndarray, a: float, b: float) -> np.ndarray:
    z = np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4)))
    return 1.0 / (1.0 + np.exp(-(a * z + b)))


def history_for(inputs, loader=None) -> Hist:
    """History for a forecast: an injected loader wins (tests); else the provider's store (`inputs.provider.db`); else db_path()."""
    if loader is not None:
        return loader()
    db = getattr(getattr(inputs, "provider", None), "db", None)
    return load_history(Path(db) if db else None)
