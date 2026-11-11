"""Forward set: extract the archive's normalized top-of-book / trades / status / game_state for NBA games that tipped
after the development extract, into a SEPARATE root (~/MomentoArchive/rv_mm/jd1/forward). Read-only on S3.
Usage: JD_FORWARD=1 python scripts/s09_forward_extract.py KXNBAGAME-26NOV10MILNYK,...
"""
import collections, os, sys, time
import duckdb

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import FROOT, hours_for, universe  # noqa: E402

S3 = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/normalized"
TB = "rec_idx,ticker,wall_ns,best_bid_e4,bid_qty_h,best_ask_e4,ask_qty_h,trust"
TR = "rec_idx,item_idx,source,ticker,wall_ns,src_ts_ms,trade_id,yes_price_e4,no_price_e4,count_h,taker_side,is_block_trade"

assert os.environ.get("JD_FORWARD") == "1"
cs, reg, keys, _ = universe()
keep = sys.argv[1].split(",")
tick = [c.ticker for c in cs if c.game_key in keep]
hours = collections.defaultdict(set)
for g in keep:
    for dh in hours_for(reg[g]):
        hours[dh].add(g)
con = duckdb.connect()
con.sql("INSTALL httpfs; LOAD httpfs; INSTALL aws; LOAD aws; CREATE SECRET s (TYPE S3, PROVIDER CREDENTIAL_CHAIN, REGION 'us-east-1'); SET threads=4; SET enable_progress_bar=false")
con.execute("CREATE TABLE tk(ticker VARCHAR)"); con.executemany("INSERT INTO tk VALUES (?)", [(t,) for t in tick])
con.execute("CREATE TABLE gk(game_key VARCHAR)"); con.executemany("INSERT INTO gk VALUES (?)", [(g,) for g in keep])
con.execute("CREATE TABLE eid(game_id VARCHAR)"); con.executemany("INSERT INTO eid VALUES (?)", [(str(reg[g]["espn_game_id"]),) for g in keep if reg[g].get("espn_game_id")])
t0 = time.time()
for d, h in sorted(hours):
    for t in ("topbook", "trades", "status", "game_state"):
        out = f"{FROOT}/data/{t}/date={d}/hour={h:02d}.parquet"
        if os.path.exists(out):
            continue
        os.makedirs(os.path.dirname(out), exist_ok=True)
        src = f"{S3}/{t}/date={d}/hour={h:02d}/*.parquet"
        q = {"topbook": f"select {TB} from read_parquet('{src}') where ticker in (select ticker from tk)",
             "trades": f"select {TR} from read_parquet('{src}') where ticker in (select ticker from tk)",
             "status": f"select * from read_parquet('{src}') where ticker in (select ticker from tk)",
             "game_state": f"select rec_idx,source,game_id,game_key,first_seen_ns,publish_ns,status,period,clock_ms,score_home,score_away from read_parquet('{src}') "
                           f"where game_key in (select game_key from gk) or game_id in (select game_id from eid)"}[t]
        try:
            con.sql(f"copy ({q}) to '{out}.part' (format parquet, compression zstd)"); os.replace(out + ".part", out)
        except Exception as e:  # a missing hour is a real gap: recorded, never filled
            print("MISSING", t, d, h, str(e)[:100], flush=True)
    print(d, h, round(time.time() - t0), "s", flush=True)
