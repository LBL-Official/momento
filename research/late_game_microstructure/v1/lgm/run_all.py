"""End-to-end reproduction of the development study (no OOS access).

    python -m lgm.run_all            # assumes tapes are in $LGM_DATA/tape (see README for the s3 sync commands)

Order: extract -> book replay -> feeds -> eligibility audit (split is already locked) -> dev grids -> panel ->
family A grid -> B regressions -> C/E splits -> extras -> chronological selection -> frozen-pipeline dev check ->
figures -> manifest. The OOS run is separate (``python -m lgm.oos``) and needs config/frozen_specs_v1.json.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import DATA, V1
from . import book, build_grids, extract, extras, fam_a, fam_b, fam_e, feeds_extract, figures, manifest, oos
from . import data as D
from . import panel as P
from . import select as SEL
from . import split
from . import study as S


def fam_ce():
    rows = []
    for d, reg, fn in (("abs_L1_3", "last5m", lambda f: f.late_clock <= 300), ("abs_L1_3", "Q1-Q3", lambda f: f.period <= 3)):
        ev = pd.read_parquet(DATA / "triggers" / f"{d}.parquet")
        ev = fam_e.attribute(ev[fn(ev)].reset_index(drop=True), L=1.0)
        med = ev.ad3.median()
        subsets = {"all": ev, "caused by logged event": ev[ev.caused], "no logged cause": ev[~ev.caused],
                   "no new score in (t,t+5]": ev[~ev.new_5], "new score in (t,t+5]": ev[ev.new_5],
                   "taker flow2>0": ev[ev.flow2 > 0], "taker flow2<=0": ev[ev.flow2 <= 0],
                   "touch imbalance>0": ev[ev.imb0 > 0], "touch imbalance<=0": ev[ev.imb0 <= 0],
                   "thin ask (ad3<median)": ev[ev.ad3 < med], "thick ask": ev[ev.ad3 >= med],
                   "joint: flow>0 & imb>0 & thin ask": ev[(ev.flow2 > 0) & (ev.imb0 > 0) & (ev.ad3 < med)]}
        for name, x in subsets.items():
            r = {"regime": reg, "set": name, "n": len(x), "games": x.game_key.nunique()}
            for c in ("fm2", "fm5", "fm30", "pnl_L0.25_h5", "pnl_L0.25_h10"):
                est, lo, hi, p, n = S.cluster_boot(x, c, 2000)
                r.update({c: est, c + "_lo95": lo, c + "_hi95": hi})
            rows.append(r)
    pd.DataFrame(rows).to_csv(V1 / "artifacts" / "fam_ce_splits.csv", index=False)


def main():
    extract.main([])
    book.main()
    feeds_extract.main()
    split.main([])                                   # audit only; the locked split is never rewritten
    build_grids.main()
    P.build(D.dev_games(), every_s=0.5).to_parquet(DATA / "panel_dev.parquet")
    fam_a.run()
    fam_b.run(pd.read_parquet(DATA / "panel_dev.parquet")).to_csv(V1 / "artifacts" / "fam_b_regressions.csv", index=False)
    fam_ce()
    for f in (extras.momentum_slopes, extras.repricing, extras.twin_book, extras.classifier, extras.p1_dev,
              extras.cross_book_lag):
        f()
    cands = [f"abs_L{L}_{t}" for L in (0.5, 1, 2) for t in (2, 3, 5)]
    a = SEL.evaluate(cands, lambda f: (f.late_clock <= 60) & (f.p0_2 >= 50))
    a["regime"] = "last60 fav follow"
    b = SEL.evaluate(cands, lambda f: (f.late_clock <= 60) & (f.p0_2 < 50), modes=("follow", "fade"))
    b["regime"] = "last60 dog " + b["mode"]
    pd.concat([a, b]).to_csv(V1 / "artifacts" / "selection_last60.csv", index=False)
    oos.run("dev")
    figures.main()
    manifest.main()
    print("done; OOS evaluation: python -m lgm.oos (frozen specs required)", np.__version__)


if __name__ == "__main__":
    main()
