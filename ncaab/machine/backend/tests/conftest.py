import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # ncaab/machine (availability package)   # ncaab/machine/backend on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # ncaab/machine on sys.path (availability/, m*/, l*/, lcommon/)
