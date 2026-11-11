"""Rubber-band basket backtest: every strategy on the same episodes, three fill scenarios, matched controls.

Output per game: ~/MomentoArchive/rv_mm/jd1/bt/<game>.jsonl  (one line per (episode, strategy, mode) + paper rows)
Usage: s05_backtest.py [--workers 6] [--games ...]
"""
import argparse, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import NS, WORK  # noqa: E402
from jd.engine import MODES, Ctx, paper, run  # noqa: E402

X3 = ("SETTLE", "PASSIVE_SETTLE", "PASSIVE_TAKER")
STRATS = (
    [("SINGLE", "SIMUL", "NONE", x) for x in X3] + [("SINGLE", "TAKER", "NONE", "TAKER_EXIT")]
    + [("NAIVE", "SIMUL", "NONE", "PASSIVE_SETTLE"), ("NAIVE", "SIMUL", "TAKER_HEDGE", "PASSIVE_TAKER"), ("NAIVE", "TAKER", "NONE", "TAKER_EXIT")]
    + [("SENSBAL", e, c, x) for e in ("SIMUL", "SEQ_P") for c in ("NONE", "TAKER_HEDGE") for x in X3]
    + [("SENSBAL", "SEQ_H", c, "PASSIVE_SETTLE") for c in ("NONE", "TAKER_HEDGE")]
    + [("SENSBAL", "TAKER", "NONE", x) for x in ("TAKER_EXIT", "SETTLE")]
    + [("JDOPT", "SIMUL", "NONE", x) for x in X3] + [("JDOPT", "DYN", "NONE", x) for x in X3]
    + [(b, "SIMUL_IMP", c, x) for b in ("SINGLE", "SENSBAL", "JDOPT") for c in (("NONE",) if b != "SENSBAL" else ("NONE", "TAKER_HEDGE"))
       for x in ("PASSIVE_SETTLE", "PASSIVE_TAKER")]
    + [("JDOPT", "DYN", "TAKER_HEDGE", "PASSIVE_TAKER")] + [("JDOPT", "TAKER", "NONE", x) for x in ("TAKER_EXIT", "SETTLE")]
)
CORE = [("SINGLE", "SIMUL", "NONE", "PASSIVE_SETTLE"), ("SENSBAL", "SIMUL", "NONE", "PASSIVE_SETTLE"), ("SENSBAL", "SIMUL", "TAKER_HEDGE", "PASSIVE_TAKER"),
        ("SENSBAL", "SEQ_P", "TAKER_HEDGE", "PASSIVE_TAKER"), ("SENSBAL", "SEQ_P", "NONE", "PASSIVE_SETTLE"), ("JDOPT", "SIMUL", "NONE", "PASSIVE_SETTLE"),
        ("JDOPT", "DYN", "NONE", "PASSIVE_SETTLE"), ("SENSBAL", "TAKER", "NONE", "TAKER_EXIT"),
        ("SENSBAL", "SIMUL_IMP", "TAKER_HEDGE", "PASSIVE_TAKER"), ("SINGLE", "SIMUL_IMP", "NONE", "PASSIVE_TAKER")]
BUILDERS = ("SINGLE", "NAIVE", "SENSBAL", "JDOPT")
# second pass (--extra, written to bt_extra/): taker entry with passive exits, a patient 600 s maker, and the
# mixed route "take the mispriced leg, quote the hedges"
EXTRA = ([(b, "TAKER", "NONE", x) for b in ("SINGLE", "SENSBAL") for x in ("PASSIVE_SETTLE", "PASSIVE_TAKER")]
         + [("SINGLE", "SIMUL_HOLD", "NONE", x) for x in ("PASSIVE_SETTLE", "PASSIVE_TAKER")]
         + [("SENSBAL", "SIMUL_HOLD", "NONE", "PASSIVE_SETTLE"), ("SENSBAL", "SIMUL_HOLD", "TAKER_HEDGE", "PASSIVE_TAKER"),
            ("SENSBAL", "TAKER_P", "NONE", "PASSIVE_SETTLE"), ("SENSBAL", "TAKER_P", "TAKER_HEDGE", "PASSIVE_TAKER"),
            ("SENSBAL", "TAKER_P", "TAKER_HEDGE", "SETTLE")])
IS_EXTRA = "--extra" in sys.argv
SUB = "bt_extra" if IS_EXTRA else "bt"


def markouts(ctx, rec, mode):
    mk = ctx.mk[mode]; out = []
    for f in rec.get("fills", []):
        t, j, side, action, qty, px, maker, _ = f
        row = []
        for h in (30, 120):
            m = mk.mid(j, t + h * NS)
            if m is None:
                row.append(None); continue
            sm = m if side == "YES" else 100 - m
            row.append(round((sm - px) if action == "BUY" else (px - sm), 3))
        out.append(row)
    return out


def do_game(gk):
    out = f"{WORK}/{SUB}/{gk}.jsonl"
    if os.path.exists(out):
        return gk, "cached"
    t0 = time.time()
    try:
        ctx = Ctx(gk)
    except Exception as e:  # noqa: BLE001
        return gk, f"ERR ctx {e!r}"
    n = 0
    with open(out + ".part", "w") as fh:
        for thr in (1.0, 1.5, 2.0):
            eps, ctr = ctx.episodes(thr)
            plan = ((eps, EXTRA), (ctr, EXTRA if thr == 1.0 else [])) if IS_EXTRA else ((eps, STRATS if thr == 1.0 else CORE), (ctr, CORE if thr == 1.0 else []))
            for group, strats in plan:
                for ep in group:
                    for b in ([] if IS_EXTRA else BUILDERS):
                        if thr == 1.0 or any(s[0] == b for s in strats):
                            p = paper(ctx, ep, b)
                            if p:
                                fh.write(json.dumps(dict(kind="paper", **{k: (float(v) if isinstance(v, (np.floating,)) else v) for k, v in p.items()})) + "\n")
                    for (b, e, c, x) in strats:
                        for mode in (("BASE",) if (e == "TAKER" and not x.startswith("PASSIVE")) else MODES):
                            r = run(ctx, ep, b, e, c, x, mode)
                            r["mo"] = markouts(ctx, r, mode)
                            fh.write(json.dumps(dict(kind="run", **{k: (float(v) if isinstance(v, (np.floating,)) else int(v) if isinstance(v, np.integer) else v) for k, v in r.items()})) + "\n")
                            n += 1
    os.replace(out + ".part", out)
    return gk, f"{time.time() - t0:.0f}s runs={n}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--games", default="")
    ap.add_argument("--extra", action="store_true")
    a = ap.parse_args()
    os.makedirs(f"{WORK}/{SUB}", exist_ok=True)
    keys = a.games.split(",") if a.games else sorted(f[:-4] for f in os.listdir(f"{WORK}/panel") if f.endswith(".npz"))
    with ProcessPoolExecutor(a.workers) as ex:
        for i, (gk, msg) in enumerate(ex.map(do_game, keys)):
            print(i + 1, gk, msg, flush=True)


if __name__ == "__main__":
    main()
