"""Shared loaders. Reuses the v1 study's read-only loaders (catalog, registry, top-of-book, trades, game state).

Research only. Reads the local extract of the cloud archive (~/MomentoArchive/rv_mm/data, extracted read-only from
s3://.../kalshi-archive/2026-27/normalized). Submits nothing; touches no bot, collector or host.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
V1 = os.path.join(os.path.dirname(PKG), "v1")
if V1 not in sys.path:
    sys.path.insert(0, V1)

from rvmm.backtest import game_date, games_registry, hours_for, split_games  # noqa: E402
from rvmm.fees import fee  # noqa: E402
from rvmm.inventory import Contract, game_summary, load_contracts  # noqa: E402
from rvmm.replay import Trades, load_trades, simulate_resting, top_at  # noqa: E402
from rvmm.signal import NS, Game, Quotes, build_grid, load_game  # noqa: E402

OUT = os.path.join(PKG, "out")
WORK = os.path.expanduser("~/MomentoArchive/rv_mm/jd1")      # large intermediates (outside ~/Desktop)
DATA = os.path.expanduser("~/MomentoArchive/rv_mm/data")

_cache: dict = {}

# Forward mode (JD_FORWARD=1): a SEPARATE data root holding only games that tipped after the freeze, so the
# development universe, its split and the v1 study's data directory are never touched.
FORWARD = os.environ.get("JD_FORWARD") == "1"
FROOT = os.path.join(WORK, "forward")
if FORWARD:
    import rvmm.backtest as _bt, rvmm.replay as _rp, rvmm.signal as _sg
    _bt.ROOT = FROOT
    _sg.DATA = _rp.DATA = DATA = os.path.join(FROOT, "data")
    WORK = FROOT


def universe():
    """(contracts, registry, usable NBA game keys sorted chronologically, split dict)."""
    if "u" not in _cache:
        cs = load_contracts(os.path.join(FROOT, "catalog")) if FORWARD else load_contracts()
        gs = game_summary(cs)
        reg = games_registry()
        keys = [k for k, v in gs.items() if v["league"] == "NBA" and v["eligible_signal"] and k in reg]
        keys = sorted(keys, key=lambda k: (game_date(k), k))
        _cache["u"] = (cs, reg, keys, {"forward": keys} if FORWARD else split_games(keys, "NBA"))
    return _cache["u"]


def have_data(gk: str, reg: dict) -> bool:
    hrs = hours_for(reg[gk])
    if FORWARD:      # the normalizer lags by about an hour: require every hour up to tip + 3 h
        hrs = hrs[:5]
    return all(os.path.exists(f"{DATA}/topbook/date={d}/hour={h:02d}.parquet") for d, h in hrs)


def load(gk: str) -> Game:
    cs, reg, _, _ = universe()
    return load_game(gk, cs, reg[gk], hours_for(reg[gk]))


def split_of(gk: str) -> str:
    _, _, _, sp = universe()
    for k, v in sp.items():
        if gk in v:
            return k
    return "none"
