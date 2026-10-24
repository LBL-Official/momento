"""Per-game 100 ms grid of the composite (HOME-exposure) book, order flow and game state.

Prices are in cents (float). The composite book merges both winner markets (``book.composite``): best bid = best
of HOME YES bids and AWAY NO bids; best ask = best of HOME YES asks and AWAY NO asks (1 - AWAY YES bid).
The grid is as-of: the value at grid time t is the last book state received at or before t (receive clock).

Output: $LGM_DATA/grid/<game_key>.parquet (grid) and <game_key>.raw.parquet (book events in the window, for exact
execution lookups).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import DATA
from . import data as D

STEP_NS = 100_000_000
DEPTH_K = (0, 1, 2, 3, 5, 10)
GRID = DATA / "grid"


def _signed_flow(tr: pd.DataFrame, home: str) -> pd.DataFrame:
    """Taker flow in HOME-exposure terms: +contracts = someone bought HOME exposure by crossing."""
    code = tr.ticker.str.rsplit("-", n=1).str[1]
    is_h = code == home
    buy_yes = tr.taker_side == "yes"
    sign = np.where(is_h, np.where(buy_yes, 1, -1), np.where(buy_yes, -1, 1))
    px = np.where(is_h, tr.yes_price, 10_000 - tr.yes_price) / 100.0
    return pd.DataFrame({"wall_ns": tr.wall_ns.to_numpy(), "flow": sign * tr["count"].to_numpy() / 100.0,
                         "px_home": px, "qty": tr["count"].to_numpy() / 100.0})


def build(gk: str, purpose: str = "dev", pre_s: float = 0.0) -> pd.DataFrame:
    g = D.games().loc[gk]
    a = D.actions(gk)
    t_start = int(a.time_actual_ns.min()) - int(pre_s * 1e9)
    t_end = int(g.end_ns) + 30_000_000_000
    raw = D.load_comp(gk, purpose, t_start - 600_000_000_000, t_end + 120_000_000_000)
    raw = raw[raw.bid.notna() | raw.ask.notna()].reset_index(drop=True)
    w = raw.wall_ns.to_numpy(np.int64)
    bid = raw.bid.to_numpy(float) / 100.0
    ask = raw.ask.to_numpy(float) / 100.0
    bq = raw.bid_q.to_numpy(float) / 100.0
    aq = raw.ask_q.to_numpy(float) / 100.0
    # Cont-Kukanov-Stoikov order-flow imbalance per book event (composite touch), HOME terms
    pb, pa_ = np.r_[np.nan, bid[:-1]], np.r_[np.nan, ask[:-1]]
    qb_, qa_ = np.r_[0, bq[:-1]], np.r_[0, aq[:-1]]
    e = (np.where(bid >= pb, bq, 0) - np.where(bid <= pb, qb_, 0)
         - np.where(ask <= pa_, aq, 0) + np.where(ask >= pa_, qa_, 0))
    e = np.nan_to_num(e)
    # grid
    tg = np.arange(t_start - t_start % STEP_NS + STEP_NS, t_end, STEP_NS, dtype=np.int64)
    j = np.searchsorted(w, tg, side="right") - 1
    ok = j >= 0
    jj = np.where(ok, j, 0)
    out = pd.DataFrame({"t": tg})
    for name, arr in (("bid", bid), ("ask", ask), ("bid_q", bq), ("ask_q", aq)):
        out[name] = np.where(ok, arr[jj], np.nan)
    for k in DEPTH_K:
        out[f"bd{k}"] = np.where(ok, raw[f"bd{k}"].to_numpy(float)[jj] / 100.0, np.nan)
        out[f"ad{k}"] = np.where(ok, raw[f"ad{k}"].to_numpy(float)[jj] / 100.0, np.nan)
    for name in ("h_bid", "h_ask", "a_bid", "a_ask"):
        out[name] = np.where(ok, raw[name].to_numpy(float)[jj] / 100.0, np.nan)
    out["mid"] = (out.bid + out.ask) / 2
    out["spread"] = out.ask - out.bid
    out["micro"] = (out.bid * out.ask_q + out.ask * out.bid_q) / (out.bid_q + out.ask_q)
    out["last_upd_ns"] = np.where(ok, w[jj], 0)
    # per-bucket aggregates: book events, OFI
    bkt = np.searchsorted(tg, w, side="left")           # event at w belongs to bucket ending at tg[bkt] (t-0.1, t]
    inb = (bkt < len(tg)) & (w > tg[0] - STEP_NS)
    out["n_upd"] = np.bincount(bkt[inb], minlength=len(tg))[:len(tg)]
    out["ofi"] = np.bincount(bkt[inb], weights=e[inb], minlength=len(tg))[:len(tg)]
    # trades
    tr = D.load_trades(gk, purpose, t_start - 600_000_000_000, t_end)
    if len(tr):
        f = _signed_flow(tr, g.home)
        tb = np.searchsorted(tg, f.wall_ns.to_numpy(np.int64), side="left")
        m = (tb < len(tg)) & (f.wall_ns.to_numpy() > tg[0] - STEP_NS)
        out["flow"] = np.bincount(tb[m], weights=f.flow.to_numpy()[m], minlength=len(tg))[:len(tg)]
        out["vol"] = np.bincount(tb[m], weights=f.qty.to_numpy()[m], minlength=len(tg))[:len(tg)]
        out["n_tr"] = np.bincount(tb[m], minlength=len(tg))[:len(tg)]
    else:
        out["flow"] = out["vol"] = out["n_tr"] = 0.0
    # game state (ex post labels and live-observable labels)
    st = D.state_at(gk, tg, observable=False)
    so = D.state_at(gk, tg, observable=True)
    for c in st.columns:
        out[c] = st[c].to_numpy()
    out["obs_period"] = so.period.to_numpy()
    out["obs_clock_s"] = so.clock_s.to_numpy()
    out["obs_margin_home"] = (so.score_home - so.score_away).to_numpy()
    out["margin_home"] = out.score_home - out.score_away
    out["after_end"] = tg > int(g.end_ns)
    out["home_won"] = bool(g.home_won)
    out["game_key"] = gk
    GRID.mkdir(parents=True, exist_ok=True)
    out.to_parquet(GRID / f"{gk}.parquet", index=False)
    rw = pd.DataFrame({"wall_ns": w, "bid": bid, "ask": ask, "bid_q": bq, "ask_q": aq,
                       **{f"bd{k}": raw[f"bd{k}"].to_numpy(float) / 100.0 for k in DEPTH_K},
                       **{f"ad{k}": raw[f"ad{k}"].to_numpy(float) / 100.0 for k in DEPTH_K}})
    rw = rw[(rw.wall_ns >= t_start - 60_000_000_000) & (rw.wall_ns <= t_end + 60_000_000_000)]
    rw.to_parquet(GRID / f"{gk}.raw.parquet", index=False)
    return out


def load(gk: str, purpose: str = "dev") -> tuple[pd.DataFrame, pd.DataFrame]:
    D._check(gk, purpose)
    return pd.read_parquet(GRID / f"{gk}.parquet"), pd.read_parquet(GRID / f"{gk}.raw.parquet")
