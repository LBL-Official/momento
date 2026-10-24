"""Strategy backtests on shock triggers with execution against the replayed composite book.

Execution model (all per contract, cents):
* Taker entry: the order reaches the book ``latency`` s after the signal; it walks the ask depth observed then
  (cumulative depth within 0/1/2/3/5/10 c; an increment is charged at the far end of its bucket = conservative).
  Unfilled size is a partial fill; no ask = missed entry. Fee 0.07 P (1 - P) per contract per fill.
* Maker entry: a bid at the side's best bid at signal + latency, behind the queue displayed there; filled only by
  taker sells at that price once the queue ahead has traded, or immediately by a trade through it; cancelled after
  ``maker_wait`` s. Fee 0.0175 P (1 - P). Queue position is an estimate (Kalshi does not publish it).
* Exits: taker at the bid (walking bid depth) at a fixed horizon, at a take-profit / stop on the bid path (exit order
  arrives ``latency`` s after the touch), or hold to settlement (no exit fee). A position still open after the final
  buzzer is valued at settlement.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data as D
from . import events as E
from . import grid as GR
from . import study as S

K = GR.DEPTH_K


def walk(touch: float, cum: list[float], size: float, buy: bool):
    filled = cost = prev = 0.0
    for k, c in zip(K, cum):
        take = min(max(c - prev, 0.0), size - filled)
        if take > 0:
            px = touch + k if buy else touch - k
            cost += take * px
            filled += take
        prev = max(prev, c)
        if filled >= size:
            break
    return filled, (cost / filled if filled else np.nan)


def _cum(r, side_key, i):
    return [r[side_key][k][i] for k in K]


def _trades_side(gk: str, side: str, purpose: str):
    tr = D.load_trades(gk, purpose)
    if tr.empty:
        return np.array([], np.int64), np.array([]), np.array([])
    f = GR._signed_flow(tr, D.games().loc[gk, "home"])
    px = f.px_home.to_numpy(float)
    fl = f.flow.to_numpy(float)
    if side == "away":
        px, fl = 100 - px, -fl
    return f.wall_ns.to_numpy(np.int64), px, fl


def simulate(ev: pd.DataFrame, spec: dict, purpose: str = "dev") -> pd.DataFrame:
    """One simulated trade per trigger row of ``ev`` (rows must carry game_key, side, t)."""
    lat = spec.get("latency", 0.25)
    size = spec.get("size", 1.0)
    mode = spec.get("mode", "follow")              # follow = buy the rising team; fade = buy the other team
    entry = spec.get("entry", "taker")
    ex = spec.get("exit", {"type": "time", "h": 5})
    out = []
    for gk, rows in ev.groupby("game_key"):
        end = S.end_ns(gk)
        close = end + 2_000_000_000
        sd = {s.side.iloc[0]: s for s in S.sides(gk, purpose)}
        trades = {}
        for _, e in rows.iterrows():
            side = e.side if mode == "follow" else ("away" if e.side == "home" else "home")
            s = sd[side]
            r = s.attrs["raw"]
            won = bool(s.won.iloc[0])
            settle = 100.0 if won else 0.0
            te = int(e.t) + int(lat * 1e9)
            rec = {"game_key": gk, "t": int(e.t), "side": side, "mode": mode, "filled": 0.0, "entry_px": np.nan,
                   "exit_px": np.nan, "fee": 0.0, "pnl": np.nan, "exit_reason": None, "hold_s": np.nan}
            if te >= close:
                rec["exit_reason"] = "after_close"
                out.append(rec)
                continue
            ie = E.asof(r, np.array([te]))[0]
            # ---- entry
            if entry == "taker":
                a = r["ask"][ie]
                if not np.isfinite(a):
                    rec["exit_reason"] = "missed_no_ask"
                    out.append(rec)
                    continue
                filled, px = walk(a, _cum(r, "ad", ie), size, True)
                fee_in = float(E.fee_c(px, E.TAKER))
                t_in, i_in = te, ie
            else:
                b = r["bid"][ie]
                if not np.isfinite(b):
                    rec["exit_reason"] = "missed_no_bid"
                    out.append(rec)
                    continue
                if side not in trades:
                    trades[side] = _trades_side(gk, side, purpose)
                tw, tpx, tfl = trades[side]
                wait = spec.get("maker_wait", 3.0)
                j0, j1 = np.searchsorted(tw, te, "right"), np.searchsorted(tw, te + int(wait * 1e9), "right")
                ahead = r["bid_q"][ie]
                need = ahead + size
                cum = 0.0
                t_fill = None
                for j in range(j0, j1):
                    if tfl[j] >= 0:
                        continue
                    if tpx[j] < b - 1e-9:
                        t_fill = tw[j]
                        break
                    if abs(tpx[j] - b) < 1e-9:
                        cum += -tfl[j]
                        if cum >= need:
                            t_fill = tw[j]
                            break
                if t_fill is None:
                    rec["exit_reason"] = "maker_unfilled"
                    out.append(rec)
                    continue
                filled, px = size, b
                fee_in = float(E.fee_c(px, E.MAKER))
                t_in = int(t_fill)
                i_in = E.asof(r, np.array([t_in]))[0]
            if filled <= 0:
                rec["exit_reason"] = "missed_no_depth"
                out.append(rec)
                continue
            # ---- exit
            if ex["type"] == "settle":
                x_px, fee_out, reason, t_out = settle, 0.0, "settle", close
            else:
                h = ex.get("h", 5)
                t_cap = t_in + int(h * 1e9)
                t_hit, reason = None, "time"
                if ex["type"] == "tpsl":
                    i1 = E.asof(r, np.array([min(t_cap, close)]))[0]
                    seg = r["bid"][i_in:i1 + 1]
                    tp, sl = px + ex["tp"], px - ex["sl"]
                    hit = np.flatnonzero((seg >= tp) | (seg <= sl))
                    if len(hit):
                        k = i_in + hit[0]
                        t_hit = int(r["w"][k])
                        reason = "tp" if r["bid"][k] >= tp else "sl"
                t_out = (t_hit + int(lat * 1e9)) if t_hit is not None else t_cap
                if t_out > close:
                    x_px, fee_out, reason = settle, 0.0, "settled_open"
                else:
                    ix = E.asof(r, np.array([t_out]))[0]
                    b = r["bid"][ix]
                    if not np.isfinite(b):
                        # no bid: cannot exit; hold to settlement (exit failure)
                        x_px, fee_out, reason = settle, 0.0, "exit_failed_held"
                    else:
                        got, x_px = walk(b, _cum(r, "bd", ix), filled, False)
                        if got < filled:              # remainder held to settlement
                            x_px = (got * x_px + (filled - got) * settle) / filled
                            reason += "+partial_exit_held"
                        fee_out = float(E.fee_c(x_px, E.TAKER)) * (got / filled)
            rec.update({"filled": filled, "entry_px": px, "exit_px": x_px, "fee": fee_in + fee_out,
                        "pnl": x_px - px - fee_in - fee_out, "gross": x_px - px, "exit_reason": reason,
                        "hold_s": (t_out - t_in) / 1e9})
            out.append(rec)
    return pd.DataFrame(out)


def stats(tr: pd.DataFrame, n_boot: int = 4000) -> dict:
    x = tr.dropna(subset=["pnl"])
    if x.empty:
        return {"trades": 0}
    est, lo, hi, p, n = S.cluster_boot(x, "pnl", n_boot)
    eq = x.sort_values("t").pnl.cumsum().to_numpy()
    dd = float(np.max(np.maximum.accumulate(eq) - eq)) if len(eq) else 0.0
    return {"signals": len(tr), "trades": n, "games": x.game_key.nunique(), "mean_pnl_c": est, "lo95": lo,
            "hi95": hi, "p_le0": p, "win_rate": float((x.pnl > 0).mean()),
            "gross_c": float(x.gross.mean()), "fee_c": float(x.fee.mean()), "total_c": float(x.pnl.sum()),
            "max_dd_c": dd, "missed": int(tr.pnl.isna().sum())}
