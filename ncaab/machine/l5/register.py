"""Registry hook for L5 (ncaab_machine.registry.discover loads this by path). Pairings are declared in lcommon.matrix.PAIRS_WITH."""
from __future__ import annotations
import sys, pathlib

_ROOT = str(pathlib.Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def register(reg) -> None:
    from lcommon.adapter import WrappedAdapter
    from lcommon.matrix import PAIRS_WITH
    from l5.method import L5Method
    ad = WrappedAdapter("L5", PAIRS_WITH["L5"], L5Method, needs_engine=(5 == 1), version=L5Method.version)
    reg.add_live(ad)
    for m in PAIRS_WITH["L5"]:
        reg.allow_pairing(m, "L5")
