"""Export per-game JSON for the trade explorer (dashboards/index.html).

dashboards/data/index.json            every game with its summary metrics
dashboards/data/games/<game_key>.json markets, every SwissTony fill, merges, game events,
                                      and a trade-implied mid series per market

Reference values are TRADE-IMPLIED (last buyer/seller-initiated prints), never
observed quotes; a market-second with no recent trade has no reference and is
exported as null, not interpolated. Each fill carries a rule-based label that
states the inference and the numbers behind it.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, NORM, ROOT  # noqa: E402

OUT = ROOT / "dashboards" / "data"


def _r(x, n=4):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), n)


def label(row, ev_ctx) -> str:
    parts = []
    rel = ev_ctx
    if row.role == "MAKER":
        parts.append("Resting bid filled (maker)")
        if rel is not None and 0 <= rel < 5:
            parts.append("hit within 5 s of a score repricing (pick-off window)")
    else:
        if rel is not None and 0 <= rel < 5:
            parts.append("Taker buy inside the 5 s score repricing (stale-anchor window)")
        elif rel is not None and 35 <= rel < 300:
            parts.append("Taker re-entry after the post-score pause")
        else:
            parts.append("Taker buy")
    if row.info60 is not None and not pd.isna(row.info60):
        parts.append(f"60 s later the reference moved {100 * row.info60:+.1f}c for this token")
    if row.pair_cost is not None and not pd.isna(row.pair_cost):
        parts.append(f"completes {row.pair_qty:,.0f} YES+NO pairs at {row.pair_cost:.3f}")
    return "; ".join(parts)


def main() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    (OUT / "games").mkdir(parents=True, exist_ok=True)
    gs = pd.read_parquet(DATA / "games" / "game_summary.parquet")
    idx_cols = ["game_key", "league", "title", "game_start", "markets_traded", "fills", "gross_notional",
                "peak_capital", "paired_qty", "avg_pair_cost", "unpaired_cost", "pnl_pair", "pnl_directional",
                "pnl_gross", "fees", "pnl_net", "net_pregame", "net_live", "maker_share_notional", "mechanism"]
    index = [{c: (_r(v) if isinstance(v, float) else v) for c, v in r.items()} for r in gs[idx_cols].to_dict("records")]
    (OUT / "index.json").write_text(json.dumps(index))
    has_mk = (NORM / "fill_markouts.parquet").exists()
    con.execute(f"""create temp table f as
      select e.fill_uid, e.game_key, e.condition_id, e.ts, e.tok_side, e.price, e.size, e.role, e.fee, e.phase,
             {'m.mid_pre, m.info_60 info60' if has_mk else 'null mid_pre, null info60'},
             p.qty pair_qty, p.pc pair_cost, i.net0, i.unpaired_cost
      from read_parquet('{NORM / 'fills_enriched.parquet'}') e
      {"left join read_parquet('" + str(NORM / 'fill_markouts.parquet') + "') m using (fill_uid)" if has_mk else ''}
      left join (select uid2 fill_uid, sum(qty) qty, sum(qty*pair_cost)/sum(qty) pc
                 from read_parquet('{NORM / 'pair_matches.parquet'}') group by 1) p using (fill_uid)
      left join read_parquet('{NORM / 'inventory_path.parquet'}') i using (fill_uid)
      where e.game_key is not null""")
    ev = con.execute(f"""
      select g.game_key, e.ts, e.kind, e.team, e.text, e.scoring
      from read_parquet('{NORM / 'game_events.parquet'}') e
      join read_parquet('{NORM / 'game_map.parquet'}') g on g.espn_id = e.espn_id and g.league = e.league
      where e.scoring or e.kind in ('kickoff','halftime','start-2nd-half','end-regular-time','red-card',
                                   'period','game')""").df()
    taus = {}
    if (NORM / "event_study_goals.parquet").exists():
        for r in pd.read_parquet(NORM / "event_study_goals.parquet").itertuples():
            if r.tau_half is not None and not pd.isna(r.tau_half):
                taus.setdefault(r.game_key, []).append(r.T + r.tau_half)
    mk = pd.read_parquet(NORM / "condition_pnl.parquet")
    st_exists = (NORM / "state0.parquet").exists()
    for gk in gs.game_key:
        fills = con.execute("select * from f where game_key = ? order by ts, fill_uid", [gk]).df()
        mkts = mk[mk.game_key == gk]
        cids = list(mkts.condition_id)
        ci = {c: i for i, c in enumerate(cids)}
        rep = sorted(taus.get(gk, []))
        rows = []
        for r in fills.itertuples():
            rel = None
            for t in rep:
                if t <= r.ts < t + 300:
                    rel = r.ts - t
            rows.append([int(r.ts), ci.get(r.condition_id), int(r.tok_side) if not pd.isna(r.tok_side) else None,
                         _r(r.price), _r(r.size, 2), "M" if r.role == "MAKER" else "T", _r(r.fee, 4),
                         _r(r.mid_pre), _r(r.info60), _r(r.net0, 2), _r(r.unpaired_cost, 2), _r(r.pair_cost),
                         label(r, rel)])
        markets = [{"i": ci[m.condition_id], "q": m.question, "type": m.market_type, "o0": m.outcome0, "o1": m.outcome1,
                    "pay0": _r(m.payout0), "pay1": _r(m.payout1), "h0": _r(m.h0, 2), "h1": _r(m.h1, 2),
                    "c0": _r(m.c0), "c1": _r(m.c1), "pair_qty": _r(m.pair_qty, 2), "pair_cost": _r(m.pair_cost),
                    "pnl_pair": _r(m.pnl_pair, 2), "pnl_dir": _r(m.pnl_directional, 2), "fee": _r(m.fee_total, 2),
                    "net": _r(m.pnl_gross - m.fee_total, 2), "merged": _r(m.merged, 2)} for m in mkts.itertuples()]
        merges = con.execute(f"""select a.ts, a.condition_id, a.size from read_parquet('{NORM / 'activity.parquet'}') a
                                 where a.type='MERGE' and a.condition_id in (select unnest(?::varchar[])) order by ts""",
                             [cids]).fetchall()
        price = {}
        if st_exists and len(fills):
            t0, t1 = int(fills.ts.min()) - 1800, int(fills.ts.max()) + 1800
            sp = con.execute(f"""select condition_id, (ts//30)*30 b, last(mid0 order by ts) mid
                                 from read_parquet('{NORM / 'state0.parquet'}')
                                 where condition_id in (select unnest(?::varchar[])) and ts between ? and ?
                                 group by 1,2 order by 1,2""", [cids, t0, t1]).df()
            for cid, g in sp.groupby("condition_id"):
                price[ci[cid]] = [[int(b), _r(v)] for b, v in zip(g.b, g.mid)]
        gev = ev[ev.game_key == gk]
        doc = {"game": {k: (_r(v) if isinstance(v, float) else v) for k, v in
                        gs[gs.game_key == gk].iloc[0].to_dict().items() if k in idx_cols + ["first_ts", "last_ts"]},
               "markets": markets,
               "fill_cols": ["ts", "m", "side", "price", "size", "role", "fee", "ref_mid_pre", "info60", "net0_after",
                             "unpaired_cost_after", "pair_cost", "label"],
               "fills": rows,
               "merges": [[int(t), ci.get(c), _r(s, 2)] for t, c, s in merges],
               "events": [[int(r.ts), r.kind, r.team, (r.text or "")[:140]] for r in gev.itertuples()],
               "repricings": [int(t) for t in rep],
               "price": price}
        (OUT / "games" / f"{gk}.json").write_text(json.dumps(doc, separators=(",", ":")))
    print(f"exported {len(gs)} games to {OUT}")


if __name__ == "__main__":
    main()
