"""Runs ON the archive host (hz-1) under nice/ionice: for each job, copy ONE hour of topbook + trades from the Storage Box (read-only rsync pull), keep only the
listed tickers inside [lo, hi] (pyarrow predicate pushdown, bounded memory), write a small parquet to OUT, delete the hour copy. Touches nothing else.
Usage: hz_filter.py jobs.json WORKDIR   (env from /etc/momento/archive-scratch-box.env)"""
import json, os, subprocess, sys, shutil, pathlib, time
import pyarrow.dataset as ds, pyarrow.parquet as pq, pyarrow as pa
jobs = json.load(open(sys.argv[1])); WD = pathlib.Path(sys.argv[2]); OUT = WD / "out"; DL = WD / "dl"
OUT.mkdir(parents=True, exist_ok=True)
e = os.environ; R = "kalshi-archive/2026-27-cutover"
ssh = f"ssh -p {e['MOMENTO_BOX_PORT']} -i {e['MOMENTO_BOX_KEY']} -o UserKnownHostsFile={e['MOMENTO_BOX_KNOWN_HOSTS']} -o BatchMode=yes"
COLS = {"topbook": ["rec_idx", "ticker", "wall_ns", "best_bid_e4", "bid_qty_h", "best_ask_e4", "ask_qty_h", "trust", "depth_bid_3_qty_h", "depth_bid_5_qty_h", "depth_ask_3_qty_h", "depth_ask_5_qty_h", "gen"],
        "trades": None}
for j in jobs:
    for tbl in ("trades", "topbook"):
        out = OUT / f"{tbl}_{j['date']}_{j['hour']}.parquet"
        if out.exists(): continue
        d = DL / tbl; shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True)
        t0 = time.time()
        r = subprocess.run(["nice", "-n", "19", "ionice", "-c3", "rsync", "-a", "--bwlimit=40000", "-e", ssh,
                            f"{e['MOMENTO_BOX_USER']}@{e['MOMENTO_BOX_HOST']}:{R}/normalized/{tbl}/date={j['date']}/hour={j['hour']}/", str(d) + "/"], capture_output=True, text=True)
        if r.returncode != 0:
            print("rsync fail", tbl, j["date"], j["hour"], r.stderr[:200], flush=True); continue
        files = sorted(str(p) for p in d.glob("*.parquet"))
        if not files:
            print("no files", tbl, j["date"], j["hour"], flush=True); continue
        import pyarrow.compute as pc
        cols = COLS[tbl]; keep = pa.array(j["tickers"]); parts = []
        for fpath in files:
            pf = pq.ParquetFile(fpath)
            for b in pf.iter_batches(batch_size=50_000, columns=cols, use_threads=False):      # bounded memory: one small batch at a time
                m = pc.and_(pc.is_in(b["ticker"], value_set=keep), pc.and_(pc.greater_equal(b["wall_ns"], j["lo"]), pc.less_equal(b["wall_ns"], j["hi"])))
                if pc.any(m).as_py():
                    parts.append(b.filter(m))
        tab = pa.Table.from_batches(parts) if parts else pa.table({c: [] for c in (cols or ["ticker", "wall_ns"])})
        pq.write_table(tab, out, compression="zstd")
        print(tbl, j["date"], j["hour"], "rows", tab.num_rows, f"{time.time()-t0:.0f}s", flush=True)
        shutil.rmtree(d, ignore_errors=True)
