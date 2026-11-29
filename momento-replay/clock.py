"""Replay clock. Simulated time is RECEIPT time (epoch seconds as our collectors stamped the data). Nothing after `t` is ever shown or used.
Pure; the server calls tick(wall_dt) from the browser's timer."""
from __future__ import annotations
from bisect import bisect_left, bisect_right

SPEEDS = (1, 2, 5, 10, 30)

class ReplayClock:
    def __init__(self, t0: float, t1: float, marks: list[dict] | None = None, start: float | None = None):
        self.t0, self.t1 = float(t0), float(t1)
        self.t = float(start if start is not None else t0)
        self.playing = False; self.speed = 1
        self.marks = sorted(marks or [], key=lambda m: m["t"]); self._mt = [m["t"] for m in self.marks]

    def _clamp(self, t): return min(max(t, self.t0), self.t1)

    def tick(self, wall_dt: float) -> float:
        if self.playing and wall_dt > 0:
            self.t = self._clamp(self.t + min(wall_dt, 2.0) * self.speed)     # cap one tick at 2 s of wall time (a sleeping tab must not jump the game)
            if self.t >= self.t1: self.playing = False
        return self.t

    def play(self): self.playing = self.t < self.t1
    def pause(self): self.playing = False
    def set_speed(self, sp: float): self.speed = max(1, min(30, float(sp)))
    def seek(self, t: float): self.t = self._clamp(t); return self.t
    def step(self, dt: float): self.playing = False; return self.seek(self.t + dt)

    def next_mark(self, kind: str | None = None, after: float | None = None):
        a = self.t if after is None else after
        i = bisect_right(self._mt, a + 1e-9)
        for m in self.marks[i:]:
            if kind is None or m["kind"] == kind: return m
        return None

    def prev_mark(self, kind: str | None = None, before: float | None = None):
        b = self.t if before is None else before
        i = bisect_left(self._mt, b - 1e-9)
        for m in reversed(self.marks[:i]):
            if kind is None or m["kind"] == kind: return m
        return None

    def jump(self, kind: str, direction: int = 1):
        m = self.next_mark(kind) if direction >= 0 else self.prev_mark(kind)
        if m is None: return None
        self.playing = False; self.seek(m["t"]); return m

    def state(self): return {"t": self.t, "t0": self.t0, "t1": self.t1, "playing": self.playing, "speed": self.speed}
