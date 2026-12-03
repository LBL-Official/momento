"""Registry hook for L8 (ncaab_machine.registry.discover loads this by path). Pairings are declared in lcommon.matrix.PAIRS_WITH."""
from __future__ import annotations
import sys, pathlib

_ROOT = str(pathlib.Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def register(reg) -> None:
    from lcommon.adapter import WrappedAdapter
    from lcommon.matrix import PAIRS_WITH
    from l8.method import L8Method
    ad = WrappedAdapter("L8", PAIRS_WITH["L8"], L8Method, needs_engine=(8 == 1), version=L8Method.version)
    reg.add_live(ad)
    for m in PAIRS_WITH["L8"]:
        reg.allow_pairing(m, "L8")
