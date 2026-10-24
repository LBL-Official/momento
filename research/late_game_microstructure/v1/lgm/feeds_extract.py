"""NBA league play-by-play / box-score state on the order-book clock, from the ``nba`` tape.

Runs the archive's own ``momento_archive.feeds.FeedDecoder`` (the same code the host normalizer uses) over every
local ``tape/nba`` segment in order and writes ``nba_actions`` and ``game_state`` Parquet tables. ``first_seen_ns``
is when the archive could first know the information (act on it, never on the league's event time).

Usage: python -m lgm.feeds_extract  -> $LGM_DATA/derived/{nba_actions,game_state,feed_polls}.parquet
"""

from __future__ import annotations

import sys
import time
from collections import defaultdict

import pyarrow as pa
import pyarrow.parquet as pq

from . import ARCHIVE_PY, DATA

sys.path.insert(0, str(ARCHIVE_PY))
from momento_archive import tables as TB  # noqa: E402
from momento_archive import tape as T  # noqa: E402
from momento_archive.feeds import FeedDecoder  # noqa: E402

KEEP = ("nba_actions", "game_state", "feed_polls")


def main():
    t0 = time.time()
    root = DATA / "tape" / "nba"
    segs = sorted(root.glob("*/seg_*.mkt"), key=lambda p: int(p.stem.split("_")[1]))
    dec = FeedDecoder()
    rows = defaultdict(list)
    n = 0
    for seg in segs:
        sr = T.read_segment(seg)
        for rec in sr.records:
            out = dec.feed("nba", rec)
            n += 1
            for k in KEEP:
                if out.get(k):
                    rows[k].extend(out[k])
    dst = DATA / "derived"
    dst.mkdir(parents=True, exist_ok=True)
    for k in KEEP:
        b = TB.Builder(TB.TABLES[k])
        for r in rows[k]:
            b.add(*r)
        tbl = b.to_arrow()
        pq.write_table(tbl, dst / f"{k}.parquet", compression="zstd")
        print(k, tbl.num_rows, flush=True)
    print(f"{len(segs)} segments, {n} records, links={len(dec.links)} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
