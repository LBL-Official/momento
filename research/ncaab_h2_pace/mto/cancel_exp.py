"""Paper-only CANCELLATION experiment (PROTOCOL_CANCEL.md). Mid-major games, first 2H media-timeout receipt, frozen
BASELINE strike selection (frozen_models.json), 100-contract NO bid, 300 s expiry. Two arms on the same signal:

  CONTROL : order rests until filled or expired.
  CANCEL  : cancel the unfilled quantity when the neighbouring-strike measure has moved >= 2c toward the over since
            posting (1c crossings: secondary diagnostic).

Neighbour measure = the exact definition behind FILLSTUDY's -6.3c / +1.7c split: the next lower and next higher strike
among the strikes validly quoted at the decision instant; for each, the LATEST ticker update at or before the time
(no staleness limit; a neighbour with no update is dropped; no neighbours -> never triggers); mid = (yes bid + yes ask)/2
averaged over available neighbours; move = 100 * (mid now - mid at posting), + = toward the over.
FILLSTUDY evaluated it on a 15 s grid; here the primary detects it on every neighbour quote receipt (what a bot sees);
the 15 s grid is reported as the reproduction diagnostic.

Race: crossing = receipt (archive wall_ns) of the neighbour quote that completes the move, with its exchange ts.
Cancel send = crossing + 50 ms; effective cancel = send + L (primary L = 1.0 s; sensitivity 0.1/0.25/0.5/2/5 s).
A control fill is AVOIDED only if it is later than the effective cancel on BOTH clocks (receipt wall_ns and exchange
ts_ms); otherwise (earlier on either, or a timestamp missing) the fill stands: no credit when ordering is unresolved.

  --dev                      dry-run on the dev out-of-fold signals (Nov 11-23; mechanics check, not a result)
  --coverage F T             count eligible games / signals after registration, capture displayed top-of-book sizes;
                             reads no outcome column
  --score F T                score once (writes CANCEL_SCORED.lock)
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mto_models import prep  # noqa: E402

A = Path.home() / "MomentoArchive/ncaab/h2pace"
EXT = A / "ext"
S3N = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/normalized"
CFG = json.loads((HERE / "cancel_config.json").read_text())
NS, MS = 1_000_000_000, 1_000_000
RNG = np.random.default_rng(4242)
LOCK = HERE / "CANCEL_SCORED.lock"


def fee_pc(p, n=100):
    return math.ceil(0.0175 * n * p * (1 - p) * 100 - 1e-9) / 100 / n


# ---------------------------------------------------------------- signals (no outcomes needed)
def baseline_p(g: pd.DataFrame, k: pd.DataFrame) -> pd.Series:
    fz = json.loads((HERE / "frozen_models.json").read_text())["baseline"]
    X = g.set_index("espn_id")[fz["cols"]].astype(float)
    pred = X.fillna(X.median()) @ np.array(fz["coef"]) + fz["icpt"]
    resid = np.array(fz["resid"])
    return pd.Series(np.searchsorted(resid, k.H.to_numpy() - 1 - pred.reindex(k.espn_id).to_numpy(), side="right") / len(resid), index=k.index)


def signals(tag: str, after_ns: int | None):
    g = prep(pd.read_parquet(A / f"mto/games_{tag}.parquet"))
    g = g[g.mid_major.fillna(False)]
    if after_ns is not None:
        g = g[g.t_dec > after_ns]
    k = pd.read_parquet(A / f"mto/strikes_{tag}.parquet")
    k = k[k.espn_id.isin(g.espn_id)].copy()
    k["p_b"] = baseline_p(g, k)
    x = k[k.no_bid.between(*CFG["band"])].copy()
    x["edge"] = x.p_b - x.no_bid - x.no_bid.map(fee_pc)
    x = x.sort_values(["espn_id", "edge"], ascending=[True, False]).groupby("espn_id").head(1)
    sig = x[x.edge >= CFG["edge_min"]]
    nb = {}
    for r in sig.itertuples():
        s = k[k.espn_id == r.espn_id].sort_values("strike")
        nb[r.Index] = s[s.strike < r.strike].tail(1).ticker.tolist() + s[s.strike > r.strike].head(1).ticker.tolist()
    return g, k, sig, nb


# ---------------------------------------------------------------- tape
def tape(con, d, tickers):
    days = [str((pd.Timestamp(d) + pd.Timedelta(days=i)).date()) for i in (0, 1)]
    tp = [str(EXT / "trades" / f"date={x}" / "*.parquet") for x in days if (EXT / "trades" / f"date={x}").exists()]
    qp = [str(EXT / "ticker_updates" / f"date={x}" / "*.parquet") for x in days if (EXT / "ticker_updates" / f"date={x}").exists()]
    con.execute("create or replace temp table tk(t varchar)"); con.executemany("insert into tk values (?)", [(t,) for t in tickers])
    tr = con.sql(f"select ticker, wall_ns, src_ts_ms, yes_price_e4, count_h, taker_side from read_parquet({tp!r}) where ticker in (select t from tk)").df()
    q = con.sql(f"select ticker, wall_ns, src_ts_ms, yes_bid_e4, yes_ask_e4 from read_parquet({qp!r}) where ticker in (select t from tk) "
                f"and yes_bid_e4 is not null and yes_ask_e4 is not null").df()
    return ({t: x.sort_values("wall_ns") for t, x in tr.groupby("ticker")}, {t: x.sort_values("wall_ns") for t, x in q.groupby("ticker")})


def last_row(q, ns):
    if q is None or not len(q):
        return None
    i = np.searchsorted(q.wall_ns.to_numpy(), ns, side="right") - 1
    return q.iloc[i] if i >= 0 else None


def nb_state(qd, tks, ns):
    rows = {t: last_row(qd.get(t), ns) for t in tks}
    rows = {t: r for t, r in rows.items() if r is not None}
    mid = np.mean([(r.yes_bid_e4 + r.yes_ask_e4) / 2e4 for r in rows.values()]) if rows else np.nan
    return mid, rows


def crossing(qd, tks, t, thr_c):
    """First neighbour quote receipt in (t, t+expiry] where the measure moved >= thr_c toward the over."""
    mid0, rows0 = nb_state(qd, tks, t)
    if np.isnan(mid0):
        return None
    ups = pd.concat([qd[x][(qd[x].wall_ns > t) & (qd[x].wall_ns <= t + CFG["expiry_s"] * NS)] for x in tks if x in qd]) if any(x in qd for x in tks) else pd.DataFrame()
    if not len(ups):
        return None
    for u in ups.sort_values("wall_ns").itertuples():
        mid, rows = nb_state(qd, tks, u.wall_ns)
        if 100 * (mid - mid0) >= thr_c - 1e-9:
            bid_up = [rows[x].yes_bid_e4 > rows0[x].yes_bid_e4 for x in rows if x in rows0]
            ask_up = [rows[x].yes_ask_e4 > rows0[x].yes_ask_e4 for x in rows if x in rows0]
            both = any(b and a for b, a in zip(bid_up, ask_up))
            widen = (not any(bid_up)) and any(ask_up)
            return {"wall_ns": int(u.wall_ns), "src_ms": int(u.src_ts_ms) if pd.notna(u.src_ts_ms) else None,
                    "move_c": 100 * (mid - mid0), "both_sides": both, "spread_widening": widen,
                    "quote_lag_ms": (u.wall_ns / MS - u.src_ts_ms) if pd.notna(u.src_ts_ms) else None}
    return None


def grid_crossing(qd, tks, t, thr_c):
    """FILLSTUDY reproduction: evaluated only at 15 s slice starts."""
    mid0, _ = nb_state(qd, tks, t)
    if np.isnan(mid0):
        return None
    for s0 in range(15, CFG["expiry_s"], 15):
        mid, _ = nb_state(qd, tks, t + s0 * NS)
        if 100 * (mid - mid0) >= thr_c - 1e-9:
            return {"wall_ns": t + s0 * NS, "src_ms": None}
    return None


def fills(tr, t, no_bid, size, strict=True):
    if tr is None:
        return []
    lvl = round((1 - no_bid) * 1e4)
    w = tr[(tr.wall_ns > t) & (tr.wall_ns <= t + CFG["expiry_s"] * NS) & (tr.taker_side == "yes")]
    w = w[w.yes_price_e4 > lvl + 0.5] if strict else w[w.yes_price_e4 >= lvl - 0.5]
    out, rem = [], float(size)
    for r in w.itertuples():
        if rem <= 0:
            break
        qq = min(rem, r.count_h / 100)
        out.append({"wall_ns": int(r.wall_ns), "src_ms": int(r.src_ts_ms) if pd.notna(r.src_ts_ms) else None, "qty": qq}); rem -= qq
    return out


def avoided(f, cx, lat_s, grid=False):
    """True only if the fill is after the effective cancel on both clocks (grid diagnostic: receipt clock only)."""
    if cx is None:
        return False
    eff_wall = cx["wall_ns"] + CFG["proc_ms"] * MS + lat_s * NS
    if grid:
        return f["wall_ns"] > eff_wall
    if cx["src_ms"] is None or f["src_ms"] is None:
        return False
    return f["wall_ns"] > eff_wall and f["src_ms"] > cx["src_ms"] + CFG["proc_ms"] + lat_s * 1000


# ---------------------------------------------------------------- evaluate
def evaluate(g, sig, nb, size=100):
    con = duckdb.connect(); con.sql("set memory_limit='1500MB'; set threads=2")
    rows = []
    for d, sd in sig.groupby("sched_date"):
        tks = sorted(set(sd.ticker) | {t for i in sd.index for t in nb[i]})
        trd, qd = tape(con, d, tks)
        for r in sd.itertuples():
            pnl_c = 100 * (r.under - r.no_bid - fee_pc(r.no_bid))
            fc = fills(trd.get(r.ticker), r.t_dec, r.no_bid, size)
            fo = fills(trd.get(r.ticker), r.t_dec, r.no_bid, size, strict=False)
            c2, c1 = crossing(qd, nb[r.Index], r.t_dec, 2.0), crossing(qd, nb[r.Index], r.t_dec, 1.0)
            g2 = grid_crossing(qd, nb[r.Index], r.t_dec, 2.0)
            base = {"espn_id": r.espn_id, "sched_date": d, "ticker": r.ticker, "no_bid": r.no_bid, "under": r.under, "pnl_c": pnl_c,
                    "n_neighbours": len(nb[r.Index]), "ctrl_qty": sum(f["qty"] for f in fc), "ctrl_qty_opt": sum(f["qty"] for f in fo),
                    "cross2": c2 is not None, "cross1": c1 is not None,
                    "cross2_both_sides": bool(c2 and c2["both_sides"]), "cross2_widening": bool(c2 and c2["spread_widening"]),
                    "cross2_secs": (c2["wall_ns"] - r.t_dec) / NS if c2 else np.nan,
                    "actionable2": bool(c2 and any(f["wall_ns"] > c2["wall_ns"] for f in fc)),
                    "first_fill_secs": (fc[0]["wall_ns"] - r.t_dec) / NS if fc else np.nan}
            for L in CFG["latency_grid_s"]:
                for lab, cx, fl, grid in (("c2", c2, fc, False), ("c1", c1, fc, False), ("c2opt", c2, fo, False), ("g2", g2, fc, True)):
                    av = [f for f in fl if avoided(f, cx, L, grid)]
                    unresolved = [f for f in fl if cx is not None and not avoided(f, cx, L, grid) and f["wall_ns"] > cx["wall_ns"]]
                    base[f"{lab}_L{L}_avoided_qty"] = sum(f["qty"] for f in av)
                    base[f"{lab}_L{L}_unresolved_qty"] = sum(f["qty"] for f in unresolved)
            rows.append(base)
        print(d, len(sd), flush=True)
    return pd.DataFrame(rows)


def report(R: pd.DataFrame, n_elig: int, title: str) -> str:
    out = [f"# {title}\n", f"Eligible mid-major games {n_elig}; baseline signals {len(R)} ({R.espn_id.nunique()} unique games); "
           f"100 contracts, strict print fills, expiry {CFG['expiry_s']} s.\n"]
    usd = lambda q, p: q * p / 100  # noqa: E731
    R = R.assign(ctrl_usd=usd(R.ctrl_qty, R.pnl_c))
    def arm(lab, L):
        av = R[f"{lab}_L{L}_avoided_qty"]
        canc_qty = (R.ctrl_qty if lab != "c2opt" else R.ctrl_qty_opt) - av
        ctrl = usd(R.ctrl_qty if lab != "c2opt" else R.ctrl_qty_opt, R.pnl_c)
        canc = usd(canc_qty, R.pnl_c)
        diff = (canc - ctrl).to_numpy()
        pad = np.concatenate([diff, np.zeros(max(n_elig - len(R), 0))])
        bs = [pad[RNG.integers(0, len(pad), len(pad))].mean() for _ in range(2000)]
        win = usd(av, R.pnl_c)
        return {"rule": lab, "latency_s": L, "paired $ (cancel − control)": diff.sum(),
                "paired $ per eligible game": pad.mean(), "CI lo": np.percentile(bs, 2.5), "CI hi": np.percentile(bs, 97.5),
                "losses avoided $": -win[win < 0].sum(), "profitable fills forfeited $": win[win > 0].sum(),
                "avoided contracts": av.sum(), "unresolved contracts (no credit)": R[f"{lab}_L{L}_unresolved_qty"].sum(),
                "cancel arm $": canc.sum(), "cancel arm $ per eligible game": canc.sum() / max(n_elig, 1),
                "cancel arm ¢ per filled contract": 100 * canc.sum() / max(canc_qty.sum(), 1),
                "cancel arm $ excl. largest winning game": canc.sum() - max(canc.groupby(R.espn_id).sum().max(), 0)}
    tab = pd.DataFrame([arm("c2", L) for L in CFG["latency_grid_s"]] + [arm("c1", CFG["primary_latency_s"]),
                        arm("c2opt", CFG["primary_latency_s"]), arm("g2", CFG["primary_latency_s"])])
    out.append(f"Control: {R.ctrl_qty.sum():,.0f} contracts filled in {int((R.ctrl_qty > 0).sum())} signals, ${R.ctrl_usd.sum():+.2f} "
               f"({100 * R.ctrl_usd.sum() / max(R.ctrl_qty.sum(), 1):+.2f}¢ per filled contract, ${R.ctrl_usd.sum() / max(n_elig, 1):+.3f} per eligible game).\n")
    out.append(f"Crossings ≥ 2¢: {int(R.cross2.sum())} signals ({int(R.actionable2.sum())} actionable: before at least one control fill); "
               f"both neighbour sides repriced {int(R.cross2_both_sides.sum())}, spread-widening only {int(R.cross2_widening.sum())}; "
               f"≥ 1¢ crossings {int(R.cross1.sum())}. Signals with no neighbour quoted: {int((R.n_neighbours == 0).sum())}.\n")
    out.append("Rows: c2 = primary (2¢, receipt-time detection, both-clock ordering), latency sensitivity; c1 = 1¢ diagnostic; "
               "c2opt = optimistic fills; g2 = FILLSTUDY 15-s grid reproduction (receipt clock only).\n")
    out.append(tab.round(3).to_markdown(index=False))
    return "\n".join(out)


def depth_capture(sig, nb, out_path):
    """Displayed top-of-book sizes (yes bid/ask size) at posting for the strike and its neighbours, from the S3
    normalized ticker_updates raw messages (one hour partition per signal; no outcome columns)."""
    con = duckdb.connect(); con.sql("install httpfs; load httpfs; create secret (type s3, provider credential_chain, region 'us-east-1'); "
                                    "set memory_limit='1500MB'; set threads=2")
    old = pd.read_parquet(out_path) if Path(out_path).exists() else pd.DataFrame(columns=["espn_id"])
    done = set(old.espn_id)
    rows = []
    for r in sig.itertuples():
        if r.espn_id in done:
            continue
        ts = pd.Timestamp(r.t_dec, unit="ns", tz="UTC")
        part = f"{S3N}/ticker_updates/date={ts.date()}/hour={ts.hour:02d}/*.parquet"
        tks = [r.ticker] + nb[r.Index]
        lst = ",".join(f"'{t}'" for t in tks)
        try:
            d = con.sql(f"select ticker, wall_ns, raw_msg_json from read_parquet('{part}') where ticker in ({lst}) and wall_ns <= {r.t_dec} "
                        f"and wall_ns > {r.t_dec - 3600 * NS} order by wall_ns").df()
        except Exception as e:  # noqa: BLE001
            rows.append({"espn_id": r.espn_id, "error": str(e)[:120]}); continue
        for t in tks:
            x = d[d.ticker == t]
            if not len(x):
                continue
            m = json.loads(x.iloc[-1].raw_msg_json); m = m.get("msg", m)
            rows.append({"espn_id": r.espn_id, "ticker": t, "role": "selected" if t == r.ticker else "neighbour",
                         "yes_bid_size": m.get("yes_bid_size_fp"), "yes_ask_size": m.get("yes_ask_size_fp"), "age_s": (r.t_dec - x.iloc[-1].wall_ns) / NS})
    allr = pd.concat([old, pd.DataFrame(rows)], ignore_index=True) if rows else old
    allr.to_parquet(out_path)
    return len(allr)


def main():
    mode = sys.argv[1]
    if mode == "--dev":
        g, k, sig, nb = signals("dev", None)
        oof = pd.read_parquet(A / "mto/oof_strikes.parquet")
        sig = sig[sig.espn_id.isin(oof[oof.mid_major].espn_id)]          # same OOS window as FILLSTUDY
        R = evaluate(g, sig, nb)
        n = oof[oof.mid_major].espn_id.nunique()
        md = report(R, n, "Cancellation experiment: DEV DRY RUN (Nov 11–23 out-of-fold; mechanics check, not a result)")
        (HERE / "CANCEL_DEV_DRYRUN.md").write_text(md); print(md)
    elif mode == "--coverage":
        d0, d1 = sys.argv[2], sys.argv[3]
        g, k, sig, nb = signals(f"tvto_{d0}_{d1}", CFG["registered_ns"])
        n = depth_capture(sig, nb, A / "mto/cancel_depth.parquet") if len(sig) else 0
        print(f"CANCEL coverage {d0}..{d1}: eligible {g.espn_id.nunique()} games, baseline signals {len(sig)}; depth rows {n} (outcomes not read)")
    elif mode == "--score":
        if LOCK.exists():
            sys.exit(f"already scored: {LOCK.read_text()}")
        d0, d1 = sys.argv[2], sys.argv[3]
        g, k, sig, nb = signals(f"tvto_{d0}_{d1}", CFG["registered_ns"])
        R = evaluate(g, sig, nb)
        md = report(R, g.espn_id.nunique(), f"Cancellation experiment: HOLDOUT score (single use), games after registration, {d0} … {d1}")
        n8 = evaluate(g, sig, nb, size=800)
        md += f"\n\n800-contract capacity (separate, control arm only): {n8.ctrl_qty.sum():,.0f} contracts, ${(n8.ctrl_qty * n8.pnl_c / 100).sum():+.2f}."
        (HERE / f"CANCEL_HOLDOUT_{d0}_{d1}.md").write_text(md)
        LOCK.write_text(f"scored {d0}..{d1} signals={len(sig)}\n"); print(md)


if __name__ == "__main__":
    main()
