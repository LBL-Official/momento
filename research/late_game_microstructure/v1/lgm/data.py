"""Games, game-state labels, the locked split and guarded loaders.

* ``games()``            one row per regular-season game: tickers, home/away, league gameId, Q4 start and final buzzer
                         (league ``timeActual``), final score, winner.
* ``actions(gk)``        latest non-removed revision of every play-by-play action (ex-post labels, ``timeActual``),
                         plus ``first_seen_ns`` of its first revision (live-observable timing).
* ``split()``            the locked split (``config/split_v1.json``); ``load_comp(gk, purpose)`` refuses an OOS game
                         unless ``purpose == "oos"`` and ``config/frozen_specs_v1.json`` exists.
"""

from __future__ import annotations

import json
from functools import lru_cache

import duckdb
import numpy as np
import pandas as pd

from . import DATA, V1

DER = DATA / "derived"
SPLIT = V1 / "config" / "split_v1.json"
FROZEN = V1 / "config" / "frozen_specs_v1.json"


def _con():
    return duckdb.connect()


@lru_cache(maxsize=1)
def registry() -> pd.DataFrame:
    rows = []
    for f in sorted((DATA / "registry").glob("2026-*.json")):
        for g in json.loads(f.read_text())["games"]:
            if g.get("sport") == "NBA":
                rows.append({"game_key": g["game_key"], "away": g["away_code"], "home": g["home_code"],
                             "tip_utc": pd.Timestamp(g["scheduled_start_utc"])})
    return pd.DataFrame(rows).drop_duplicates("game_key").set_index("game_key")


@lru_cache(maxsize=1)
def all_actions() -> pd.DataFrame:
    con = _con()
    a = con.sql(f"""
      with r as (
        select *, row_number() over (partition by game_id, action_number order by revision desc) rn,
               min(first_seen_ns) over (partition by game_id, action_number) fs0
        from read_parquet('{DER / "nba_actions.parquet"}'))
      select game_id, game_key, action_number, order_number, removed, fs0 as first_seen_ns, time_actual_ns, period,
             clock_ms, action_type, sub_type, team, person_id, score_home, score_away, shot_result, possession,
             description, raw_json
      from r where rn = 1""").df()
    a = a[~a.removed.astype(bool)].copy()
    tid = {}
    for raw in a.raw_json.values:
        d = json.loads(raw)
        if d.get("teamId") and d.get("teamTricode"):
            tid[int(d["teamId"])] = d["teamTricode"]
    a["poss_team"] = a.possession.map(lambda x: tid.get(int(x)) if pd.notna(x) and int(x) else None)
    a = a.drop(columns=["raw_json"])
    return a.sort_values(["game_key", "time_actual_ns", "order_number"]).reset_index(drop=True)


def actions(gk: str) -> pd.DataFrame:
    a = all_actions()
    return a[a.game_key == gk].reset_index(drop=True)


@lru_cache(maxsize=1)
def games() -> pd.DataFrame:
    reg = registry()
    a = all_actions()
    out = []
    for gk, g in a.groupby("game_key"):
        if gk not in reg.index or not str(g.game_id.iloc[0]).startswith("002"):
            continue
        end = g[(g.action_type == "game") & (g.sub_type == "end")]
        q4 = g[(g.action_type == "period") & (g.sub_type == "start") & (g.period == 4)]
        last = g.dropna(subset=["score_home"]).iloc[-1]
        r = reg.loc[gk]
        sh, sa = int(last.score_home), int(last.score_away)
        out.append({"game_key": gk, "game_id": g.game_id.iloc[0], "away": r.away, "home": r.home,
                    "tip_utc": r.tip_utc, "q4_start_ns": int(q4.time_actual_ns.min()) if len(q4) else None,
                    "end_ns": int(end.time_actual_ns.max()) if len(end) else None,
                    "end_first_seen_ns": int(end.first_seen_ns.max()) if len(end) else None,
                    "final": bool(len(end)), "max_period": int(g.period.max()),
                    "score_home": sh, "score_away": sa,
                    "home_won": (sh > sa) if len(end) else None})
    return pd.DataFrame(out).set_index("game_key").sort_values("tip_utc")


def split() -> dict:
    return json.loads(SPLIT.read_text())


def dev_games(include_source: bool = True) -> list[str]:
    s = split()
    return [g for g in s["dev"] if include_source or g not in s.get("hypothesis_source", [])]


def _check(gk: str, purpose: str):
    if not SPLIT.exists():
        raise RuntimeError("split not locked yet")
    s = split()
    if gk in s["oos"] and not (purpose == "oos" and FROZEN.exists()):
        raise PermissionError(f"{gk} is an OOS game; load it only for the frozen OOS evaluation")


def load_comp(gk: str, purpose: str = "dev", t0: int | None = None, t1: int | None = None) -> pd.DataFrame:
    _check(gk, purpose)
    return _load("comp", "event", gk, t0, t1)


def load_trades(gk: str, purpose: str = "dev", t0: int | None = None, t1: int | None = None) -> pd.DataFrame:
    _check(gk, purpose)
    con = _con()
    w = f"ticker like '{gk}-%'"
    if t0 is not None:
        w += f" and wall_ns >= {t0}"
    if t1 is not None:
        w += f" and wall_ns <= {t1}"
    return con.sql(f"select * from read_parquet('{DER / 'trades.parquet'}') where {w} order by rec_idx").df()


def _load(table, keycol, gk, t0, t1) -> pd.DataFrame:
    con = _con()
    w = f"{keycol} = '{gk}'"
    if t0 is not None:
        w += f" and wall_ns >= {t0}"
    if t1 is not None:
        w += f" and wall_ns <= {t1}"
    return con.sql(f"select * from read_parquet('{DER / (table + '.parquet')}') where {w} order by rec_idx").df()


# ----------------------------------------------------------------------------- game-state labels

def state_at(gk: str, times_ns: np.ndarray, observable: bool = False) -> pd.DataFrame:
    """Game state at each wall time: period, seconds left in the period, score, possession, and the type of the last
    action. ``observable=False`` labels from league ``timeActual`` (ex post, ~1-2 s accuracy); ``True`` uses the
    first-seen time of each action (what the archive's poller knew live)."""
    a = actions(gk)
    a = a[a.period.notna()].copy()
    tcol = "first_seen_ns" if observable else "time_actual_ns"
    a = a.dropna(subset=[tcol]).sort_values([tcol, "order_number"]).reset_index(drop=True)
    t = a[tcol].to_numpy(np.int64)
    i = np.searchsorted(t, times_ns, side="right") - 1
    ok = i >= 0
    ii = np.where(ok, i, 0)
    clock = a.clock_ms.to_numpy(float) / 1000.0
    # clock between action i and i+1: runs down in real time toward the next action's clock (ex post only)
    nxt = np.minimum(ii + 1, len(a) - 1)
    c_now = clock[ii]
    if not observable:
        same_p = a.period.to_numpy()[nxt] == a.period.to_numpy()[ii]
        run = same_p & (clock[nxt] < c_now)
        until_next = (t[nxt] - times_ns) / 1e9
        c_est = np.where(run, np.clip(clock[nxt] + np.maximum(until_next, 0), clock[nxt], c_now), c_now)
    else:
        c_est = c_now
    sh = a.score_home.ffill().fillna(0).to_numpy(float)
    sa = a.score_away.ffill().fillna(0).to_numpy(float)
    return pd.DataFrame({
        "period": np.where(ok, a.period.to_numpy(float)[ii], np.nan),
        "clock_s": np.where(ok, c_est, np.nan),
        "score_home": np.where(ok, sh[ii], 0), "score_away": np.where(ok, sa[ii], 0),
        "poss_team": np.where(ok, a.poss_team.to_numpy(object)[ii], None),
        "last_action": np.where(ok, a.action_type.to_numpy(object)[ii], None),
        "last_sub": np.where(ok, a.sub_type.to_numpy(object)[ii], None),
        "last_action_ns": np.where(ok, t[ii], 0),
    })
