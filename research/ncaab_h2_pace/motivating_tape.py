"""Worked example: App State vs Yale 2026-11-24 total ladder from OUR raw tape (ticker + trade channels,
plus the ESPN frames our host captured). Excluded from every panel and headline."""
import sys, json, gzip, glob
from pathlib import Path
sys.path.insert(0, "/Users/user/Desktop/Momento/research/kalshi_archive/python")
from momento_archive.tape import stream_segment
SEG = sorted(glob.glob(str(Path.home() / "MomentoArchive/ncaab/h2pace/tape/seg_*.mkt")))
EV = b"KXNCAAMBTOTAL-26NOV24APPYALE-"
out = gzip.open(Path.home() / "MomentoArchive/ncaab/h2pace/appyale_tape.jsonl.gz", "wt")
n = 0
for s in SEG:
    for r in stream_segment(s).records():
        if r.kind_name != "WS_FRAME" or EV not in r.payload:
            continue
        j = r.json()
        if j.get("type") in ("ticker", "trade"):
            out.write(json.dumps({"wall_ns": r.wall_ns, "type": j["type"], "msg": j["msg"]}) + "\n"); n += 1
out.close(); print(n, "frames")
