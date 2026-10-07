"""Tennis FIRST80 -> 85 / 65 prospective study (``TENNIS_FIRST80_85_65_V1``).

Research / SHADOW execution only. Nothing in this package submits, amends or cancels an order, reads a
credential, or touches NBA / NCAAB / FIRST78_67 / FIRST80_40 production logic.

Importing ``tfx`` puts the vendored, hash-pinned ``momento_archive`` snapshot (``src/vendor``) first on
``sys.path`` so the frozen study never depends on the live ``research/kalshi_archive`` working tree.
"""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_VENDOR = os.path.abspath(os.path.join(_HERE, "..", "vendor"))
if _VENDOR not in sys.path:
    sys.path.insert(0, _VENDOR)

__version__ = "1.0.0"
