"""Late-game NBA Kalshi order-book microstructure study (v1). Research only; submits nothing."""

from pathlib import Path
import os

REPO = Path(__file__).resolve().parents[4]
V1 = Path(__file__).resolve().parents[1]
# Raw tapes and derived data live outside ~/Desktop (launchd/TCC rule; see docs/operations/KALSHI_ORDERBOOK_ARCHIVE.md).
DATA = Path(os.environ.get("LGM_DATA", Path.home() / "MomentoArchive" / "lgm"))
ARCHIVE_PY = REPO / "research" / "kalshi_archive" / "python"
S3_ROOT = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27"
