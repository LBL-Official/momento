"""Phase X: independent research replicas of the candidate mechanisms, run on the public tapes.

These are NOT SwissTony's fills. Each replica generates its own signals from
strictly past data, then "executes" as a taker at the first public
buyer-initiated print of the target token at or after signal + delay
(outcome-ask: a taker BUY of the token, or a taker SELL of its complement at
1 - q). There is no book, no queue and no impact, so every number is a
tape-executable UPPER BOUND. Fees are the nominal taker schedule. Exits:
the trade-implied mid at +60 s and +300 s (marked, no exit cost) and
resolution.

  A  complement set   when ask0 + ask1 <= 1 - theta (both prints <= 5 s old), buy BOTH
                      tokens at the next prints (+2 s); P&L = 1 - cost - fees
  C  mean reversion   live; the token fell >= X c over 300 s -> buy it (+2 s)
  E  Kalshi lead      NBA moneylines; Kalshi mid - Polymarket mid >= theta -> buy the cheap side (+2 s)
  G  score reaction   NBA moneylines; buy the scoring team at T + d (d = 1, 3, 6 s after timeActual)

Parameters are chosen on the chronologically first 70% of games (by mean
net P&L per trade, held to resolution) and evaluated on the last 30%. Signals
are de-duplicated to one per market per 30 s.

Output data/normalized/strategy_replicas.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402
from cross_venue_anchor import ALIAS, KALSHI  # noqa: E402

FEE = "case when {t} < 1771545600 then 0 when {t} < 1783641600 then 0.03 else 0.05 end"
DELAY = 2


def setup(con) -> None:
    con.execute(f"set temp_directory='{NORM / '_duckdb_tmp'}'")
    con.execute(f"""create temp table mk as select condition_id, league, game_key, market_type, payout0, payout1, fees_enabled,
                        epoch(try_cast(game_start as timestamptz)) gs from read_parquet('{NORM / 'markets.parquet'}')
                    where resolved and payout0 is not null""")
    con.execute(f"""create temp table st as select s.condition_id, s.ts, s.mid0, s.ask0, s.ask_ts, s.bid0, s.bid_ts
                    from read_parquet('{NORM / 'state0.parquet'}') s join mk using (condition_id)""")
    # executable asks per token side: side 0 buys at buyer-initiated px0; side 1 buys at 1 - seller-initiated px0
    con.execute(f"""create temp table ask_k as
        select condition_id, ts, case when aggr0 = 1 then 0 else 1 end side, case when aggr0 = 1 then px0 else 1 - px0 end px
        from read_parquet('{NORM / 'tape0.parquet'}') where condition_id in (select condition_id from mk)""")
    games = con.execute("select game_key, min(gs) from mk group by 1 order by 2").fetchall()
    cut = set(g for g, _ in games[: int(len(games) * 0.7)])
    con.execute("create temp table train_games(game_key varchar)")
    con.executemany("insert into train_games values (?)", [[g] for g in cut])


def execute(con, sig_table: str) -> None:
    """sig_table(condition_id, side, ts, param) -> trades table with entry, exits, fee, split."""
    con.execute(f"""create or replace temp table tr as
        select s.*, a.px entry, a.ts entry_ts from {sig_table} s
        asof join (select * from ask_k) a on a.condition_id = s.condition_id and a.side = s.side and a.ts >= s.ts + {DELAY}
        where a.ts <= s.ts + 300""")
    con.execute(f"""create or replace temp table tr2 as
        select tr.*, mk.league, mk.game_key, (tr.game_key_in_train) is_train,
               case when tr.side = 0 then mk.payout0 else mk.payout1 end payout,
               case when mk.fees_enabled then ({FEE.format(t='tr.entry_ts')}) * tr.entry * (1 - tr.entry) else 0 end fee,
               case when tr.side = 0 then e60.mid0 else 1 - e60.mid0 end v60,
               case when tr.side = 0 then e300.mid0 else 1 - e300.mid0 end v300
        from (select tr.*, mk.game_key in (select game_key from train_games) game_key_in_train from tr join mk using (condition_id)) tr
        join mk using (condition_id)
        asof left join st e60 on e60.condition_id = tr.condition_id and tr.entry_ts + 60 >= e60.ts
        asof left join st e300 on e300.condition_id = tr.condition_id and tr.entry_ts + 300 >= e300.ts""")


def summarize(con, name: str) -> dict:
    rows = con.execute("""
        select param, is_train, count(*) n, avg(payout - entry - fee) res_net, avg(v60 - entry - fee) m60_net,
               avg(v300 - entry - fee) m300_net, avg(entry) avg_entry, avg(fee) avg_fee, count(distinct game_key) games
        from tr2 group by 1,2 order by 1,2""").fetchall()
    keys = ["param", "is_train", "n", "net_res_per_share", "net_60s_per_share", "net_300s_per_share", "avg_entry",
            "avg_fee", "games"]
    table = [dict(zip(keys, r)) for r in rows]
    train = [r for r in table if r["is_train"] and r["n"] >= 30]
    best = max(train, key=lambda r: r["net_res_per_share"])["param"] if train else None
    test = [r for r in table if not r["is_train"] and r["param"] == best]
    out = {"grid": table, "chosen_on_train": best, "test": test[0] if test else None}
    print(name, "chosen", best, "test", {k: (round(v, 4) if isinstance(v, float) else v) for k, v in (test[0] if test else {}).items()})
    return out


def replica_A(con) -> dict:
    con.execute("""create or replace temp table sigA as
        with s as (select st.*, mk.game_key from st join mk using (condition_id)
                   where ts - ask_ts <= 5 and ts - bid_ts <= 5 and ask0 + (1 - bid0) <= 1)
        select condition_id, ts, ask0 + 1 - bid0 pair_sum from s""")
    out = {"seconds_with_sub1_prints": con.execute("select count(*) from sigA").fetchone()[0],
           "market_seconds_with_both_prints_recent": con.execute(
               "select count(*) from st where ts - ask_ts <= 5 and ts - bid_ts <= 5").fetchone()[0]}
    res = {}
    for theta in (0.0, 0.01, 0.02):
        con.execute(f"""create or replace temp table sA as select condition_id, ts from sigA where pair_sum <= 1 - {theta}
                        qualify row_number() over (partition by condition_id, ts//30 order by ts) = 1""")
        r = con.execute(f"""
            with legs as (
              select s.condition_id, s.ts, a0.px p0, a0.ts t0, a1.px p1, a1.ts t1 from sA s
              asof join (select * from ask_k where side=0) a0 on a0.condition_id=s.condition_id and a0.ts >= s.ts + {DELAY}
              asof join (select * from ask_k where side=1) a1 on a1.condition_id=s.condition_id and a1.ts >= s.ts + {DELAY})
            select count(*), avg(p0 + p1), avg(1 - p0 - p1 - 0.03*p0*(1-p0) - 0.03*p1*(1-p1)),
                   avg((p0 + p1 < 1)::int), median(greatest(t0, t1) - ts)
            from legs where t0 <= ts + 60 and t1 <= ts + 60""").fetchone()
        res[str(theta)] = dict(zip(["signals_executed", "avg_pair_cost", "avg_net_per_pair_at_3pct_fee",
                                    "share_executed_below_1", "median_seconds_to_both_legs"], r))
    out["by_theta"] = res
    print("A", out)
    return out


def replica_C(con) -> dict:
    con.execute("""create or replace temp table sigC as
        with s as (select st.condition_id, st.ts, st.mid0, b.mid0 mid_b from st
                   join mk using (condition_id)
                   asof join st b on b.condition_id = st.condition_id and st.ts - 300 >= b.ts
                   where st.ts >= mk.gs and st.ts <= mk.gs + 4*3600 and st.ts - b.ts <= 900)
        select condition_id, ts, case when mid0 - mid_b <= 0 then 0 else 1 end fell_side, abs(mid0 - mid_b) drop_c from s
        where abs(mid0 - mid_b) >= 0.03""")
    # buy the token that FELL: if mid0 fell, buy side 0; if mid0 rose (outcome 1 fell), buy side 1
    con.execute("""create or replace temp table sC as
        select condition_id, case when fell_side = 0 then 0 else 1 end side, ts,
               case when drop_c >= 0.08 then 8 when drop_c >= 0.05 then 5 else 3 end param
        from sigC qualify row_number() over (partition by condition_id, ts//30 order by ts) = 1""")
    execute(con, "sC")
    return summarize(con, "C")


def replica_E(con) -> dict:
    alias = " ".join(f"when '{k}' then '{v}'" for k, v in ALIAS.items())
    con.execute(f"""create or replace temp table kt as select ticker, event_id, floor(epoch(timestamp))::bigint ts,
                        yes_price_e4/10000.0 px from read_parquet('{KALSHI}/**/*.parquet', hive_partitioning=true)
                    where ticker like 'KXNBAGAME-%' and not is_duplicate""")
    cv = json.loads((NORM / "cross_venue.json").read_text())
    del cv
    # reuse the Polymarket->Kalshi mapping logic from cross_venue_anchor (team0 ticker on ET game date)
    import gzip

    import pandas as pd

    from game_state import NBA_RAW
    nick = {}
    for f in NBA_RAW.glob("*_box.json.gz"):
        b = json.load(gzip.open(f))
        for s in ("homeTeam", "awayTeam"):
            nick[b[s]["teamName"].lower()] = b[s]["teamTricode"]
    con.register("nick", pd.DataFrame(list(nick.items()), columns=["nick", "tri"]))
    con.execute(f"""create or replace temp table kmap as
        with pm as (select m.condition_id, n.tri team0, epoch(try_cast(m.game_start as timestamptz)) gs
                    from read_parquet('{NORM / 'markets.parquet'}') m join nick n on n.nick = lower(m.outcome0)
                    where m.league='NBA' and m.market_type='moneyline'),
             kk as (select ticker, any_value(event_id) event_id,
                       case regexp_extract(ticker, '-([A-Z]+)$', 1) {alias} else regexp_extract(ticker, '-([A-Z]+)$', 1) end team
                    from kt group by 1)
        select pm.condition_id, pm.gs, kk.ticker from pm join kk on kk.team = pm.team0
          and kk.event_id like '%' || upper(strftime(to_timestamp(pm.gs - 5*3600), '%y%b%d')) || '%'""")
    con.execute("""create or replace temp table kmid as select ticker, ts, last(px order by ts) km from kt
                   where ticker in (select ticker from kmap) group by 1,2""")
    con.execute("""create or replace temp table sigE as
        select st.condition_id, st.ts, k.km - st.mid0 gap from st join kmap using (condition_id)
        asof join kmid k on k.ticker = kmap.ticker and st.ts - 1 >= k.ts
        where st.ts between kmap.gs and kmap.gs + 4*3600 and st.ts - k.ts <= 10 and abs(k.km - st.mid0) >= 0.01""")
    con.execute("""create or replace temp table sE as
        select condition_id, case when gap > 0 then 0 else 1 end side, ts,
               case when abs(gap) >= 0.05 then 5 when abs(gap) >= 0.03 then 3 when abs(gap) >= 0.02 then 2 else 1 end param
        from sigE qualify row_number() over (partition by condition_id, ts//30 order by ts) = 1""")
    execute(con, "sE")
    return summarize(con, "E")


def replica_G(con) -> dict:
    import gzip

    import pandas as pd

    from game_state import NBA_RAW
    nick = {}
    for f in NBA_RAW.glob("*_box.json.gz"):
        b = json.load(gzip.open(f))
        for s in ("homeTeam", "awayTeam"):
            nick[b[s]["teamName"].lower()] = b[s]["teamTricode"]
    con.register("nick2", pd.DataFrame(list(nick.items()), columns=["nick", "tri"]))
    rows = []
    for d in (1, 3, 6):
        rows.append(f"""select m.condition_id, case when e.team = n.tri then 0 else 1 end side, e.ts + {d} - {DELAY} ts, {d} param
            from read_parquet('{NORM / 'game_events.parquet'}') e
            join read_parquet('{NORM / 'game_map.parquet'}') g on g.espn_id = e.espn_id and g.league = e.league
            join read_parquet('{NORM / 'markets.parquet'}') m on m.game_key = g.game_key and m.market_type = 'moneyline'
            join nick2 n on n.nick = lower(m.outcome0)
            where e.league = 'NBA' and e.scoring""")
    con.execute("create or replace temp table sG as " + " union all ".join(rows))
    execute(con, "sG")
    return summarize(con, "G")


def main() -> None:
    con = duckdb.connect()
    con.execute("set preserve_insertion_order=false")
    setup(con)
    out = {"execution": f"taker at first public print >= signal + {DELAY}s (outcome-ask), no impact, nominal fees",
           "A_complement_sets": replica_A(con), "C_mean_reversion": replica_C(con),
           "E_kalshi_lead_nba": replica_E(con), "G_score_reaction_nba": replica_G(con)}
    (NORM / "strategy_replicas.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
