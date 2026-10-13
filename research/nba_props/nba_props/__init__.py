"""NBA player props + DFS pick'em tracker (research only; places nothing).

Reuses research/nba_predictions (team aliases, odds helpers, Wilson / benchmark functions). In the repo that
package sits next to this one; the launchd runtime copies both side by side.
"""
import sys
from pathlib import Path

try:
    import nba_predictions  # noqa: F401
except ImportError:  # running from the repo: research/nba_props -> research/nba_predictions
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "nba_predictions"))
