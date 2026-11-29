import pytest
import pace

class FG:
    strikes = [138.5, 140.5, 142.5, 144.5]; plays = []
    def __init__(self, S, el, I_yes): self.S, self.el, self.yes = S, el, I_yes
    def l1(self, s, t):                        # NO bid/ask around the YES mid
        y = self.yes[s]; return (100 - 100 * y - 1, 100 - 100 * y + 1, None, None)
    def l1_age(self, s, t): return 1.0
    def state_at(self, t): return {"home": self.S // 2, "away": self.S - self.S // 2, "elapsed": self.el, "age": 1.0, "period": 1 if self.el <= 20 else 2, "clock_s": 0}

def test_gap_equals_I_over_S_minus_2_at_the_half():
    g = FG(60, 20.0, [0.8, 0.65, 0.4, 0.2])          # 50% crossing between 140.5 and 142.5
    m = pace.metrics(g, 0); I = m["implied_total"]; assert 140.5 < I < 142.5
    assert m["gap"] == pytest.approx(I / 60 - 2, abs=1e-3) and m["obs_pace40"] == 120.0

def test_gap_needs_three_minutes_and_a_crossing():
    assert "gap" not in pace.metrics(FG(5, 2.0, [0.8, 0.65, 0.4, 0.2]), 0)
    assert pace.metrics(FG(60, 20.0, [0.9, 0.8, 0.7, 0.6]), 0)["implied_total"] is None
