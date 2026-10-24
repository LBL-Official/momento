"""Build the 100 ms grids. Usage: python -m lgm.build_grids [dev|oos]  (oos only after specs are frozen)."""

import sys
import time
from concurrent.futures import ProcessPoolExecutor

from . import data as D
from . import grid as GR


def _one(args):
    gk, purpose = args
    t0 = time.time()
    g = GR.build(gk, purpose)
    return gk, len(g), round(time.time() - t0, 1)


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "dev"
    s = D.split()
    keys = s["dev"] if which == "dev" else s["oos"]
    with ProcessPoolExecutor(6) as ex:
        for gk, n, secs in ex.map(_one, [(k, which) for k in keys]):
            print(gk, n, secs, flush=True)


if __name__ == "__main__":
    main()
