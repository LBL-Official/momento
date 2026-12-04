import sys
from pathlib import Path

_B = Path(__file__).resolve().parents[2]      # ncaab/machine/backend
for p in (str(_B), str(_B.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)
