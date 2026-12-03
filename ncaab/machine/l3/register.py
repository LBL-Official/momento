"""Registry hook for L3 (ncaab_machine.registry.discover loads this by path). Pairings are declared in lcommon.matrix.PAIRS_WITH."""
from __future__ import annotations
import sys, pathlib

_ROOT = str(pathlib.Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def register(reg) -> None:
    from lcommon.adapter import WrappedAdapter
    from lcommon.matrix import PAIRS_WITH
    from l3.method import L3Method
    ad = WrappedAdapter("L3", PAIRS_WITH["L3"], L3Method, needs_engine=(3 == 1), version=L3Method.version)
    reg.add_live(ad)
    for m in PAIRS_WITH["L3"]:
        reg.allow_pairing(m, "L3")
