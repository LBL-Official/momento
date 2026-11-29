"""Pull the S3 5-minute full-depth book checkpoints (normalized/book_checkpoints) for the hours that contain a late-game mark, keep only KXNCAAMBTOTAL, write data/depth/ckpt_{date}_{hour}.parquet.
READ-ONLY (aws s3 cp). Columns: wall_ns, ticker, side ('yes'/'no' = resting bids on that side), price_e4, qty_h (hundredths of contracts)."""
import glob, subprocess, sys
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq
NB = Path(__file__).resolve().parents[1]; OUT = NB / "data/depth"; OUT.mkdir(exist_ok=True)
B = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/normalized/book_checkpoints"; TMP = Path("/private/tmp/claude-501/-Users-user-Desktop-Momento/aeaf02f5-5450-4941-97ff-451198e4400b/scratchpad/ckpt")
TMP.mkdir(exist_ok=True)
E = pd.concat([pd.read_parquet(f, columns=["date", "t0", "mark"]) for f in sorted(glob.glob(str(NB / "data/late_entries/*.parquet")))] + ([pd.read_parquet(NB / "data/late_entries_rec.parquet", columns=["date", "t0", "mark"])] if (NB / "data/late_entries_rec.parquet").exists() else []))
E = E[E["mark"].isin([5, 10, 15])]
need = set()
for t in E.t0.values:
    for tt in (t, t - 330):
        ts = pd.Timestamp(tt, unit="s", tz="UTC"); need.add((ts.strftime("%Y-%m-%d"), ts.hour))
need = sorted(need); print(len(need), "hour partitions")
for d, h in need:
    out = OUT / f"ckpt_{d}_{h:02d}.parquet"
    if out.exists(): continue
    r = subprocess.run(["aws", "s3", "cp", f"{B}/date={d}/hour={h:02d}/", str(TMP), "--recursive", "--only-show-errors"], capture_output=True, text=True)
    fs = sorted(glob.glob(str(TMP / "*.parquet")))
    if not fs: pd.DataFrame(columns=["wall_ns", "ticker", "side", "price_e4", "qty_h"]).to_parquet(out); continue
    t = pd.concat([pq.read_table(f, columns=["wall_ns", "ticker", "side", "price_e4", "qty_h"], filters=[("ticker", ">=", "KXNCAAMBTOTAL-"), ("ticker", "<", "KXNCAAMBTOTAL.")]).to_pandas() for f in fs])
    t.to_parquet(out); [Path(f).unlink() for f in fs]; print(d, h, len(t), flush=True)
