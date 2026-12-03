"""Shared loaders and the DEV / EVAL split for the NCAAB V1 model work. The split date is fixed here, before any
evaluation-block result exists: DEV tunes every hyperparameter and constant, EVAL is only ever scored walk-forward."""
from __future__ import annotations
import pathlib, sys
import pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
ROOT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1"
PREP = ROOT / "prep"
DEV_LAST = "2026-11-17"          # DEV = games dated <= this ET date (inclusive); EVAL = 2026-11-18 onward
MIN_TEAM_POSS = 45               # drops defective feeds (partial plays) -- reported in the report


def team_rows() -> list[dict]:
    t = pd.read_parquet(PREP / "team_game.parquet")
    bad_games = set(t.loc[t.poss < MIN_TEAM_POSS, "game_id"])
    t = t[~t.game_id.isin(bad_games)].copy()
    t["date"] = t["date"].astype(str).str[:10]
    return t.to_dict("records")


def games() -> pd.DataFrame:
    g = pd.read_parquet(PREP / "games.parquet")
    t = pd.read_parquet(PREP / "team_game.parquet")
    bad = set(t.loc[t.poss < MIN_TEAM_POSS, "game_id"])
    g = g[~g.game_id.isin(bad)].reset_index(drop=True)
    g["date"] = g["date"].astype(str).str[:10]
    return g
