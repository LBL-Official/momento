"""How fast do Kalshi and Polymarket NBA moneylines reprice after an official scoring action?

Event = NBA liveData scoring action (timeActual, 1 s). For the scoring team's
"wins" price on each venue, the average move from T-5 s to T+k s (k = -5..60)
across events, signed so that a move toward the scorer is positive. The time
at which the average move reaches half of its T+60 s value is each venue's
half-life of reaction. Kalshi prices: tick trades (ms) from the local research
warehouse; Polymarket: trade-implied mid (state0). Live game windows only.

Output data/normalized/score_reaction_speed.json
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import duckdb
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402
from cross_venue_anchor import ALIAS, KALSHI  # noqa: E402
from game_state import NBA_RAW  # noqa: E402

OFFS = list(range(-5, 61))


def main() -> None:
    con = duckdb.connect()
    con.execute(f"set temp_directory='{NORM / '_duckdb_tmp'}'")
    nick = {}
    for f in NBA_RAW.glob("*_box.json.gz"):
        b = json.load(gzip.open(f))
        for s in ("homeTeam", "awayTeam"):
            nick[b[s]["teamName"].lower()] = b[s]["teamTricode"]
    import pandas as pd
    con.register("nick", pd.DataFrame(list(nick.items()), columns=["nick", "tri"]))
    con.execute(f"""create temp table pm as select m.condition_id, m.game_key, n.tri team0,
                        epoch(try_cast(m.game_start as timestamptz)) gs, m.game_start
                    from read_parquet('{NORM / 'markets.parquet'}') m join nick n on n.nick = lower(m.outcome0)
                    where m.league='NBA' and m.market_type='moneyline'""")
    # Kalshi ticker for team0 of each game: event date (ET) in the ticker, team suffix
    con.execute(f"""create temp table kt as select ticker, event_id, epoch(timestamp) t, yes_price_e4/10000.0 px
                    from read_parquet('{KALSHI}/**/*.parquet', hive_partitioning=true)
                    where ticker like 'KXNBAGAME-%' and not is_duplicate""")
    alias = " ".join(f"when '{k}' then '{v}'" for k, v in ALIAS.items())
    con.execute(f"""create temp table ktick as select ticker, any_value(event_id) event_id,
                        case regexp_extract(ticker, '-([A-Z]+)$', 1) {alias} else regexp_extract(ticker, '-([A-Z]+)$', 1) end team
                    from kt group by 1""")
    con.execute("""create temp table pmk as select pm.*, k.ticker from pm join ktick k
                   on k.team = pm.team0 and k.event_id like '%' || upper(strftime(to_timestamp(pm.gs - 5*3600), '%y%b%d')) || '%'""")
    con.execute(f"""create temp table ev as select g.game_key, e.ts, e.team from read_parquet('{NORM / 'game_events.parquet'}') e
                    join read_parquet('{NORM / 'game_map.parquet'}') g on g.espn_id=e.espn_id and g.league=e.league
                    where e.league='NBA' and e.scoring""")
    con.execute(f"""create temp table grid as
        select ev.ts e_ts, pmk.condition_id, pmk.ticker, case when ev.team = pmk.team0 then 1 else -1 end sgn,
               o.k, ev.ts + o.k tq
        from ev join pmk using (game_key) cross join (select unnest(range({OFFS[0]}, {OFFS[-1] + 1})) k) o
        where ev.ts between pmk.gs and pmk.gs + 4*3600""")
    con.execute(f"""create temp table pst as select condition_id, ts, mid0 from read_parquet('{NORM / 'state0.parquet'}')
                    where condition_id in (select condition_id from pmk)""")
    con.execute("create temp table kts as select ticker, t, px from kt where ticker in (select ticker from pmk)")
    res = {}
    for venue, tbl, key, tcol, vcol in (("polymarket", "pst", "condition_id", "ts", "mid0"), ("kalshi", "kts", "ticker", "t", "px")):
        con.execute(f"""create or replace temp table g2 as
            select grid.*, s.{vcol} v, s.{tcol} vt from grid asof left join {tbl} s on s.{key} = grid.{key} and grid.tq >= s.{tcol}""")
        rows = con.execute(f"""
            with b as (select e_ts, {key}, v v0, vt vt0 from g2 where k = -5)
            select g2.k, avg(g2.sgn * (g2.v - b.v0)) mv, count(*) n
            from g2 join b using (e_ts, {key})
            where b.vt0 >= g2.e_ts - 300 and g2.v is not null and b.v0 is not null
            group by 1 order by 1""").fetchall()
        res[venue] = rows

    def half(rows):
        ks = np.array([r[0] for r in rows]); mv = np.array([r[1] for r in rows])
        target = mv[ks == 60][0] / 2
        hit = ks[(ks >= 0) & (mv >= target)]
        return (int(hit[0]) if len(hit) else None), float(mv[ks == 60][0])

    out = {v: {"half_reaction_s": half(r)[0], "move_60s": half(r)[1], "event_obs": r[0][2],
               "curve": [(a, b) for a, b, _ in r]} for v, r in res.items()}
    (NORM / "score_reaction_speed.json").write_text(json.dumps(out, indent=1))
    print({v: {k: out[v][k] for k in ("half_reaction_s", "move_60s", "event_obs")} for v in out})
    for k in (0, 2, 4, 6, 8, 10, 15, 20, 30, 60):
        print(k, *(round(100 * dict((a, b) for a, b, _ in res[v])[k], 3) for v in ("polymarket", "kalshi")))


if __name__ == "__main__":
    main()
