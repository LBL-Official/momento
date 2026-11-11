"""Execution-infrastructure audit on the archive's event stream (read-only, local extract; one hour file at a time).

Per series family (team total / total / spread):
  A  clock: collector receipt (wall_ns) minus exchange trade time (src_ts_ms). Top-of-book rows have receipt time only.
  B  taker side: where each print sits against the book row that precedes it in the tape (rec_idx order).
  C  print vs book: delay between a print and the neighbouring book rows of the same ticker.
  D  what removes displayed size at an unchanged best level: prints or cancellations (drives CONS / BASE / OPT).
  E  duplicates, block trades, untrusted and crossed book rows, fractional prints.
Output: out/audit.json
"""
import collections, glob, json, os

import duckdb
import numpy as np

DATA = os.path.expanduser("~/MomentoArchive/rv_mm/data")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "out")
HOURS = [f for f in sorted(glob.glob(f"{DATA}/trades/date=2026-1*/hour=0[1-3].parquet")) if "2026-11-11" not in f][::4]
FAM = ("case when ticker like 'KXNBATEAMTOTAL%' then 'TEAM_TOTAL' when ticker like 'KXNBATOTAL%' then 'TOTAL' "
       "when ticker like 'KXNBASPREAD%' then 'SPREAD' else 'WINNER' end")


def main():
    lag = collections.defaultdict(list); gap_prev = collections.defaultdict(list); gap_next = collections.defaultdict(list)
    cls = collections.defaultdict(lambda: np.zeros(10)); D = collections.defaultdict(lambda: np.zeros(4)); PS = collections.defaultdict(lambda: np.zeros(2))
    integ = np.zeros(8); n_files = 0; tt_rate = []
    for f in HOURS:
        fb = f.replace("/trades/", "/topbook/")
        if not os.path.exists(fb):
            continue
        n_files += 1
        con = duckdb.connect()
        con.sql("SET threads=6; SET enable_progress_bar=false; SET memory_limit='6GB'")
        con.sql(f"create table t as select *, {FAM} fam from read_parquet('{f}') where source='ws' and ticker like 'KXNBA%'")
        con.sql(f"create table b as select rec_idx, ticker, wall_ns, best_bid_e4 bb, bid_qty_h bq, best_ask_e4 ba, ask_qty_h aq, trust, {FAM} fam, "
                f"lag(best_bid_e4) over w pb, lag(best_ask_e4) over w pa, lag(bid_qty_h) over w pbq, lag(ask_qty_h) over w paq, lag(wall_ns) over w pw "
                f"from read_parquet('{fb}') where ticker in (select distinct ticker from t) window w as (partition by ticker order by rec_idx)")
        con.sql("create table k as select t.fam, t.ticker, t.rec_idx, t.wall_ns, t.src_ts_ms, t.yes_price_e4 y, t.count_h n, t.taker_side s, p.bb, p.ba, p.bq, p.aq, p.wall_ns bw "
                "from t asof left join b p on t.ticker = p.ticker and t.rec_idx > p.rec_idx")
        con.sql("create table k2 as select k.*, n.wall_ns nw from k asof left join b n on k.ticker = n.ticker and k.rec_idx < n.rec_idx")
        r = con.sql("select fam, wall_ns/1e6 - src_ts_ms l, (wall_ns-bw)/1e6 gp, (nw-wall_ns)/1e6 gn, y, n, s, bb, ba, bq, aq from k2").fetchnumpy()
        fl = lambda c: np.ma.filled(np.ma.asarray(r[c], float), np.nan)
        fam = np.asarray(r["fam"]); y, bb, ba, bq, aq, cnt = fl("y"), fl("bb"), fl("ba"), fl("bq"), fl("aq"), fl("n")
        s_yes = np.asarray(r["s"]) == "yes"
        c1, c2, c3 = fl("l"), fl("gp"), fl("gn")
        for g in np.unique(fam):
            m = fam == g
            lag[g].append(c1[m]); gap_prev[g].append(c2[m]); gap_next[g].append(c3[m])
            yy, b_, a_, sy = y[m], bb[m], ba[m], s_yes[m]
            cls[g] += [m.sum(), (sy & (yy == a_)).sum(), (sy & (yy > a_)).sum(), (sy & (yy < a_) & (yy > b_)).sum(), (sy & (yy <= b_)).sum(),
                       (~sy & (yy == b_)).sum(), (~sy & (yy < b_)).sum(), (~sy & (yy > b_) & (yy < a_)).sum(), (~sy & (yy >= a_)).sum(), (np.isnan(b_) | np.isnan(a_)).sum()]
            at = (sy & (yy == a_)) | (~sy & (yy == b_))
            disp = np.where(sy, aq[m], bq[m])
            PS[g] += [at.sum(), (at & (cnt[m] >= disp)).sum()]
        # D: displayed size removed at an unchanged best level, and how much of it prints at that level explain
        con.sql("create table tp as select ticker, yes_price_e4 px, taker_side, wall_ns, sum(count_h) over (partition by ticker, yes_price_e4, taker_side order by wall_ns) cum from t")
        for side, px, pq, q_, tk in (("B", "bb", "pbq", "bq", "no"), ("A", "ba", "paq", "aq", "yes")):
            pp = "pb" if side == "B" else "pa"
            rows = con.sql(
                f"with d as (select fam, ticker, wall_ns + 250000000 hi, pw - 250000000 lo, {px} px, {pq} - {q_} drop_h from b where {pp} = {px} and {q_} < {pq}), "
                f"h as (select d.*, coalesce(x.cum,0) c_hi from d asof left join (select * from tp where taker_side='{tk}') x on d.ticker=x.ticker and d.px=x.px and d.hi >= x.wall_ns), "
                f"v as (select h.fam, h.drop_h, h.c_hi - coalesce(x.cum,0) tr from h asof left join (select * from tp where taker_side='{tk}') x on h.ticker=x.ticker and h.px=x.px and h.lo >= x.wall_ns) "
                f"select fam, count(*), sum(drop_h), sum(least(drop_h, tr)), sum((tr>0)::int) from v group by 1").fetchall()
            for g, n_, dr, ex, anyp in rows:
                D[f"{g}:{side}"] += [n_, dr / 100, ex / 100, anyp]
        e = con.sql("select (select count(*) - count(distinct trade_id) from t), (select coalesce(sum(is_block_trade::int),0) from t), (select count(*) from t), "
                    "(select sum((trust<>'TRUSTED')::int) from b), (select sum((bb >= ba)::int) from b), (select count(*) from b), "
                    "(select sum((count_h % 100 <> 0)::int) from t), (select sum((count_h < 100)::int) from t)").fetchall()[0]
        integ += np.array(e, float)
        tt_rate.append(con.sql("select count(*)::double / greatest(count(distinct ticker),1) from t where fam='TEAM_TOTAL'").fetchall()[0][0])
        con.close()
        print(os.path.basename(os.path.dirname(f)), os.path.basename(f), "ok", flush=True)
    qf = lambda a, qs: [round(float(x), 2) for x in np.nanquantile(np.concatenate(a), qs)]
    res = dict(hour_files=n_files, trades=int(integ[2]), book_rows=int(integ[5]))
    res["A_receipt_minus_exchange_ms"] = {g: dict(n=int(sum(len(x) for x in v)), q=dict(zip(("p01", "p50", "p95", "p99", "p999"), qf(v, [0.01, 0.5, 0.95, 0.99, 0.999]))),
                                                 negative_share=float(np.mean(np.concatenate(v) < 0))) for g, v in lag.items()}
    res["A_note"] = "Top-of-book rows carry only the collector receipt time; trades carry both. Every simulator clock is receipt time."
    names = ("yes_at_ask", "yes_above_ask", "yes_inside", "yes_at_or_below_bid", "no_at_bid", "no_below_bid", "no_inside", "no_at_or_above_ask", "no_book")
    res["B_print_vs_preceding_book"] = {g: dict(n=int(v[0]), **{nm: round(float(v[i + 1] / v[0]), 4) for i, nm in enumerate(names)}) for g, v in cls.items()}
    res["C_ms_between_print_and_book_rows"] = {g: dict(print_minus_previous_book=dict(zip(("p10", "p50", "p90"), qf(gap_prev[g], [0.1, 0.5, 0.9]))),
                                                       next_book_minus_print=dict(zip(("p10", "p50", "p90"), qf(gap_next[g], [0.1, 0.5, 0.9]))),
                                                       book_row_within_50ms_before_print=float(np.nanmean(np.concatenate(gap_prev[g]) < 50))) for g in lag}
    res["D_size_removed_at_unchanged_best"] = {k: dict(events=int(v[0]), contracts_removed=round(float(v[1])), explained_by_prints=round(float(v[2])),
                                                       share_by_prints=round(float(v[2] / v[1]), 4), events_with_a_print=round(float(v[3] / v[0]), 4)) for k, v in sorted(D.items())}
    res["D_prints_at_best_that_take_the_whole_displayed_size"] = {g: dict(n=int(v[0]), share=round(float(v[1] / v[0]), 4)) for g, v in PS.items()}
    res["E_integrity"] = dict(duplicate_trade_ids=int(integ[0]), block_trades=int(integ[1]), untrusted_book_rows_share=float(integ[3] / integ[5]),
                              crossed_or_locked_rows_share=float(integ[4] / integ[5]), fractional_contract_prints_share=float(integ[6] / integ[2]),
                              prints_under_one_contract_share=float(integ[7] / integ[2]))
    res["team_total_prints_per_traded_contract_per_hour"] = float(np.mean(tt_rate))
    json.dump(res, open(f"{OUT}/audit.json", "w"), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
