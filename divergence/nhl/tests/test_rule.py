import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nhl_core as c

class T(unittest.TestCase):
    def test_teams(self):
        self.assertEqual(c.team_code("Tampa Bay Lightning"), "TB"); self.assertEqual(c.team_code("Utah Mammoth"), "UTA")
        self.assertIsNone(c.team_code("Quebec Remparts"))
    def test_devig(self):
        self.assertAlmostEqual(c.devig_power(2.0, 2.0), 0.5, 6)
if __name__ == "__main__": unittest.main()
