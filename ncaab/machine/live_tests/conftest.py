import sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]           # ncaab/machine
for p in (ROOT, ROOT / "backend"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
