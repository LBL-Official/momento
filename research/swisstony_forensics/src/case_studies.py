"""Phase VIII case studies: deterministic selection, full reconstruction facts per game.

Selection per league (no hand-picking): the largest net winner, the largest
net loser, the game with median net P&L, and the game with the largest peak
capital. Duplicates collapse, so a league yields 3-4 games.

For each game: timeline by phase, fills by role and side, inventory and pair
facts per main market, merges, the exact P&L arithmetic, score events, and
SwissTony's activity around each score repricing (taker count in the 5-35 s
window after it). Output data/games/case_studies.json (consumed by the league
reports).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, NORM  # noqa: E402


def pick(gs: pd.DataFrame) -> list[tuple[str, str]]:
    out = []
    for lg, g in gs.groupby("league"):
        g = g[g.all_resolved].sort_values("pnl_net")
        sel = {"largest_loser": g.iloc[0].game_key, "largest_winner": g.iloc[-1].game_key,
               "median_game": g.iloc[len(g) // 2].game_key,
               "largest_peak_capital": g.sort_values("peak_capital").iloc[-1].game_key}
        seen = set()
        for why, gk in sel.items():
            if gk not in seen:
                out.append((gk, why))
                seen.add(gk)
    return out


def main() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    gs = pd.read_parquet(DATA / "games" / "game_summary.parquet")
    cp = pd.read_parquet(NORM / "condition_pnl.parquet")
    goals = pd.read_parquet(NORM / "event_study_goals.parquet") if (NORM / "event_study_goals.parquet").exists() else None
    res = []
    for gk, why in pick(gs):
        g = gs[gs.game_key == gk].iloc[0]
        m = cp[cp.game_key == gk].copy()
        m["net"] = m.pnl_gross - m.fee_total
        top = m.reindex(m.net.abs().sort_values(ascending=False).index).head(6)
        fills = con.execute(f"""
          select phase, role, tok_side, count(*) n, sum(notional) usd, sum(size) shares, sum(size*price)/sum(size) vwap,
                 min(to_timestamp(ts))::varchar first_utc, max(to_timestamp(ts))::varchar last_utc
          from read_parquet('{NORM / 'fills_enriched.parquet'}') where game_key = ? group by all order by 1,2,3""", [gk]).df()
        hourly = con.execute(f"""
          select ((ts - ?)//900)*15 min_from_start, count(*) n, sum(notional) usd,
                 sum(size*(payout-price) - fee) net_to_res
          from read_parquet('{NORM / 'fills_enriched.parquet'}') where game_key = ? group by 1 order by 1""",
                             [int(pd.Timestamp(g.game_start).timestamp()) if g.game_start else 0, gk]).df()
        ev_rows = []
        if goals is not None:
            for e in goals[goals.game_key == gk].itertuples():
                if e.tau_half is None or pd.isna(e.tau_half):
                    continue
                rep = e.T + e.tau_half
                c = con.execute(f"""select count(*) filter (where ts between ? and ?) n_0_5,
                                          count(*) filter (where ts between ? and ? and role='TAKER') n_taker_5_35,
                                          count(*) filter (where ts between ? and ?) n_35_120
                                   from read_parquet('{NORM / 'fills_enriched.parquet'}') where game_key = ?""",
                                [rep, rep + 4, rep + 5, rep + 34, rep + 35, rep + 120, gk]).fetchone()
                ev_rows.append({"utc": pd.Timestamp(e.T, unit="s").isoformat(), "kind": e.kind, "text": (e.text or "")[:90],
                                "repricing_vs_wallclock_s": float(e.tau_half), "lead_move_c": round(100 * float(e.lead_delta), 1),
                                "swiss_fills_0_5s": c[0], "swiss_taker_fills_5_35s": c[1], "swiss_fills_35_120s": c[2]})
        res.append({
            "game_key": gk, "why_selected": why, "league": g.league, "title": g.title, "game_start": g.game_start,
            "summary": {k: (float(g[k]) if isinstance(g[k], (int, float)) and not pd.isna(g[k]) else g[k]) for k in
                        ("markets_traded", "fills", "maker_fills", "gross_notional", "peak_capital", "peak_unpaired_cost",
                         "paired_qty", "avg_pair_cost", "unpaired_qty", "unpaired_cost", "merged_shares", "pnl_pair",
                         "pnl_directional", "pnl_gross", "fees", "pnl_net", "net_pregame", "net_live",
                         "maker_share_notional", "mechanism")},
            "top_markets": [{"question": r.question, "type": r.market_type, "outcome0": r.outcome0, "outcome1": r.outcome1,
                             "resolved_to": r.outcome0 if r.payout0 == 1 else (r.outcome1 if r.payout1 == 1 else "split"),
                             "shares0": round(r.h0), "avg0": round(r.c0, 4) if pd.notna(r.c0) else None,
                             "shares1": round(r.h1), "avg1": round(r.c1, 4) if pd.notna(r.c1) else None,
                             "pair_qty": round(r.pair_qty), "pair_cost": round(r.pair_cost, 4) if pd.notna(r.pair_cost) else None,
                             "resid_qty": round(r.resid_qty), "resid_side": r.outcome0 if r.resid_side == 0 else r.outcome1,
                             "merged": round(r.merged), "pnl_pair": round(r.pnl_pair), "pnl_directional": round(r.pnl_directional),
                             "fees": round(r.fee_total), "net": round(r.net)} for r in top.itertuples()],
            "fills_by_phase_role_side": fills.round(4).to_dict("records"),
            "activity_by_15min_from_start": hourly.round(2).to_dict("records"),
            "score_events": ev_rows,
        })
    (DATA / "games" / "case_studies.json").write_text(json.dumps(res, indent=1, default=str))
    for r in res:
        s = r["summary"]
        print(r["league"], r["why_selected"], r["title"], round(s["pnl_net"]), s["mechanism"])


if __name__ == "__main__":
    main()
