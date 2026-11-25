"""Score the FROZEN media-timeout test (PROTOCOL_MTO.md) on holdout games (scheduled 2026-11-25 onward).

Run after the archive has normalized the games and extract.py has pulled them:
  cd research/ncaab_h2_pace
  nice -n 10 uv run --with duckdb python extract.py --from 2026-11-25
  aws s3 sync --quiet s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/catalog/markets/ ~/MomentoArchive/ncaab/h2pace/norm/catalog_markets/ --exclude "*.tmp*"
  (and the normalized espn_plays / game_state, see features/README.md)
  nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with scipy --with tabulate \
      python mto/forward_score.py --from 2026-11-25 --to 2026-12-15

Uses frozen_models.json only; never refits. Writes mto/FORWARD_<from>_<to>.md.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mto_panel  # noqa: E402
from mto_models import prep, fee_pc, boot_diff  # noqa: E402

ROOT = Path.home() / "MomentoArchive/ncaab/h2pace/mto"
RNG = np.random.default_rng(1125)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", required=True)
    ap.add_argument("--to", dest="d1", required=True)
    ap.add_argument("--selftest", action="store_true", help="mechanics check on a dev date; not a holdout score")
    a = ap.parse_args()
    assert a.selftest or a.d0 >= "2026-11-25", "holdout starts 2026-11-25"
    tag = ("selftest_" if a.selftest else "fwd_") + f"{a.d0}_{a.d1}"
    sys.argv = ["mto_panel", "--from", a.d0, "--to", a.d1, "--tag", tag]
    mto_panel.main()
    fz = json.loads((HERE / "frozen_models.json").read_text())
    g = prep(pd.read_parquet(ROOT / f"games_{tag}.parquet"))
    k = pd.read_parquet(ROOT / f"strikes_{tag}.parquet")
    k = k[k.espn_id.isin(g.espn_id)].merge(g[["espn_id", "mid_major"]], on="espn_id")
    for nm, key in (("p_b", "baseline"), ("p_c", "challenger")):
        m = fz[key]
        pred = g.set_index("espn_id")[m["cols"]].astype(float).fillna(pd.Series(fz["fill_medians"])) @ np.array(m["coef"]) + m["icpt"]
        resid = np.array(m["resid"])
        k[nm] = np.searchsorted(resid, k.H.to_numpy() - 1 - pred.reindex(k.espn_id).to_numpy(), side="right") / len(resid)
    out = [f"# Forward score, frozen media-timeout test, {a.d0} … {a.d1}\n", f"Games {g.espn_id.nunique()}, strikes {len(k)}.\n"]
    x = k[k.p_under_mkt.between(0.05, 0.95)].copy()
    for c in ("p_under_mkt", "p_b", "p_c"):
        x["br_" + c] = (x[c] - x.under) ** 2
    e, lo, hi = boot_diff(x, "br_p_c", "br_p_under_mkt")
    out.append(f"**P1 Brier** challenger {x.br_p_c.mean():.4f} vs market {x.br_p_under_mkt.mean():.4f}: "
               f"diff {e:+.4f} [{lo:+.4f}, {hi:+.4f}] (pass if hi < 0)\n")
    lo_b, hi_b = fz["band"]
    s = k[k.no_bid.between(lo_b, hi_b)].copy()
    s["edge"] = s.p_c - s.no_bid - s.no_bid.map(fee_pc)
    s = s.sort_values(["espn_id", "edge", "strike"], ascending=[True, False, True]).groupby("espn_id").head(1)
    s = s[s.edge >= fz["edge_min"]]
    n_elig = k.espn_id.nunique()
    s["pnl"] = 100 * (s.under - s.no_bid - s.no_bid.map(fee_pc))
    q = np.minimum(s.fill_strict_300.fillna(0), 100)
    per_game = pd.Series(0.0, index=k.espn_id.unique())
    per_game.loc[s.espn_id] = (s.pnl * q / 100).to_numpy()
    bs = [per_game.to_numpy()[RNG.integers(0, len(per_game), len(per_game))].mean() for _ in range(2000)]
    out.append(f"**P2 net ¢ per eligible game (strict fills, 100 contracts)**: {per_game.mean():+.3f} "
               f"[{np.percentile(bs, 2.5):+.3f}, {np.percentile(bs, 97.5):+.3f}] over {n_elig} games; "
               f"signals {len(s)}, filled {(q > 0).sum()}, per filled contract "
               f"{(s.pnl * q).sum() / q.sum() if q.sum() else float('nan'):+.2f}¢ (pass if lower bound > 0)\n")
    sm = s[s.mid_major]
    out.append(f"Secondary, mid-major: signals {len(sm)}, assumed-fill net {sm.pnl.mean() if len(sm) else float('nan'):+.2f}¢\n")
    from readout import readout  # report-only table added 2026-11-25 (RECONCILE.md); selection above unchanged
    out.append("\n**Forward readout, all games (separate figures)**\n")
    out += readout(s, n_elig, "p_c")
    out.append("\n**Forward readout, mid-major games**\n")
    out += readout(sm, int(k[k.mid_major].espn_id.nunique()), "p_c")
    (HERE / f"{'SELFTEST' if a.selftest else 'FORWARD'}_{a.d0}_{a.d1}.md").write_text("\n".join(out))
    print("\n".join(out))


if __name__ == "__main__":
    main()
