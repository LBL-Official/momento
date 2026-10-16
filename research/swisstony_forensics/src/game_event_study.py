"""H6: does SwissTony trade on live game events before the market reprices?

World Cup goals (ESPN keyEvents, 308 scoring events) and NFL scores (ESPN
plays: touchdowns, field goals, safeties). Event time T is ESPN's `wallclock`
(for soccer it equals kickoff wallclock + match clock, i.e. pitch time, not
ESPN publication time). Because that clock can be off by tens of seconds, the
market's own reaction is measured too:

  P_pre(m)  = trade-implied mid of market m as of T - 60 s
  P_post(m) = trade-implied mid as of T + 300 s,  Delta(m) = P_post - P_pre (outcome-0 space)
  tau_half  = first public trade after T - 60 s in the game's most-moved
              moneyline market whose price covered half of its Delta

A SwissTony fill in a moved market (|Delta| >= 3c) is ALIGNED when it bought
the token whose value rose. Alignment is judged with hindsight on the 5-minute
move, so it measures whether his flow anticipated / chased the repricing, not
whether a rule knew it in advance.

Outputs data/normalized/event_study_fills.parquet, event_study_goals.parquet.
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402

WC_KINDS = ("goal", "goal---header", "penalty---scored", "own-goal", "goal---free-kick", "goal---volley")
NFL_SCORING = True


def main() -> None:
    con = duckdb.connect()
    con.execute(f"create view st as select * from read_parquet('{NORM / 'state0.parquet'}')")
    con.execute(f"create view t0 as select * from read_parquet('{NORM / 'tape0.parquet'}')")
    con.execute(f"create view gm as select * from read_parquet('{NORM / 'game_map.parquet'}')")
    con.execute(f"create view mk as select * from read_parquet('{NORM / 'markets.parquet'}')")
    con.execute(f"create view fe as select * from read_parquet('{NORM / 'fills_enriched.parquet'}')")
    ev = con.execute(f"""
        select g.game_key, e.league, e.ts T, e.kind, e.text
        from read_parquet('{NORM / 'game_events.parquet'}') e join gm g on g.espn_id = e.espn_id and g.league = e.league
        where (e.league='WORLD_CUP' and e.kind in {WC_KINDS}) or (e.league='NFL' and e.scoring)
        order by 1, 3""").df()
    ev["event_id"] = np.arange(len(ev))
    con.register("ev", ev)
    # per event x market: pre / post state
    con.execute("""create temp table em as
        select ev.event_id, ev.game_key, ev.league, ev.T, mk.condition_id, mk.market_type, mk.group_item
        from ev join mk using (game_key)
        where mk.condition_id in (select distinct condition_id from st)""")
    con.execute("""create temp table emp as
        select em.*, pre.mid0 p_pre, post.mid0 p_post, post.mid0 - pre.mid0 delta
        from em
        asof left join st pre on em.condition_id = pre.condition_id and em.T - 60 >= pre.ts
        asof left join st post on em.condition_id = post.condition_id and em.T + 300 >= post.ts""")
    # reaction time in the most-moved moneyline market per event
    lead = con.execute("""select * from (select *, row_number() over (partition by event_id order by abs(delta) desc) r
                          from emp where market_type='moneyline' and delta is not null) where r=1""").df()
    taus = []
    for row in lead.itertuples():
        if abs(row.delta) < 0.03:
            taus.append((row.event_id, None, row.condition_id, row.delta))
            continue
        tr = con.execute("""select ts, px0 from t0 where condition_id=? and ts between ? and ? order by ts, seq desc""",
                         [row.condition_id, row.T - 60, row.T + 600]).fetchall()
        tau = next((ts - row.T for ts, px in tr if abs(px - row.p_pre) >= abs(row.delta) / 2
                    and np.sign(px - row.p_pre) == np.sign(row.delta)), None)
        taus.append((row.event_id, tau, row.condition_id, row.delta))
    tau_df = pd.DataFrame(taus, columns=["event_id", "tau_half", "lead_condition", "lead_delta"])
    con.register("tau_df", tau_df)
    goals = con.execute("""select ev.*, tau_df.tau_half, tau_df.lead_delta from ev left join tau_df using (event_id)""").df()
    goals.to_parquet(NORM / "event_study_goals.parquet", index=False)
    # SwissTony fills around each event in moved markets
    con.execute("""create temp table ef as
        select emp.event_id, emp.league, emp.T, emp.market_type, emp.delta, emp.p_pre, emp.p_post,
               fe.ts, fe.ts - emp.T rel_T, fe.tok_side, fe.price, fe.size, fe.notional, fe.role, fe.fee, fe.payout,
               case when (fe.tok_side=0) = (emp.delta>0) then 1 else -1 end aligned,
               case when fe.tok_side=0 then emp.p_post else 1-emp.p_post end v_post,
               case when fe.tok_side=0 then emp.p_pre else 1-emp.p_pre end v_pre
        from emp join fe on fe.condition_id = emp.condition_id and fe.ts between emp.T - 300 and emp.T + 600
        where abs(emp.delta) >= 0.03""")
    con.execute(f"""copy (select ef.*, tau_df.tau_half, ef.rel_T - tau_df.tau_half rel_tau
                         from ef left join tau_df using (event_id))
                    to '{NORM / 'event_study_fills.parquet'}' (format parquet)""")
    con.execute(f"create or replace view es as select * from read_parquet('{NORM / 'event_study_fills.parquet'}')")
    print(con.sql("""select league, count(*) events, count(tau_half) with_move, median(tau_half) med_tau_half_s,
                     quantile_cont(tau_half, 0.1) p10, quantile_cont(tau_half,0.9) p90
                     from read_parquet('data/normalized/event_study_goals.parquet') group by 1"""))
    print(con.sql("""
      select league, case when rel_tau < -60 then 'a <-60' when rel_tau < -10 then 'b -60..-10' when rel_tau < 0 then 'c -10..0'
                  when rel_tau < 10 then 'd 0..10' when rel_tau < 30 then 'e 10..30' when rel_tau < 60 then 'f 30..60'
                  when rel_tau < 300 then 'g 60..300' else 'h 300+' end bin_vs_tau,
             count(*) fills, round(sum(notional)) usd, round(sum(notional*(aligned=1)::int)/sum(notional),3) aligned_share,
             round(sum(size*(v_post-price))) mk_post, round(avg((role='TAKER')::int),3) taker_share
      from es where rel_tau is not null group by 1,2 order by 1,2""").df().to_string())


if __name__ == "__main__":
    main()
