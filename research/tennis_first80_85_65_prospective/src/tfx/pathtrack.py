"""Structural (midpoint-only) path of a FIRST80 candidate, independent of any fill.

This answers question 1 of the study ("does FIRST80 have a structural continuation effect?") and is deliberately
kept apart from execution: reaching 85 in the midpoint is NOT a fill (that is what ``lifecycle`` decides).

Two baselines are reported:

* from the TRIGGER (first mid >= 79): which barrier is hit first, 85 or 65;
* from the STRUCTURAL 80 (first mid >= 80 at or after the trigger): which barrier is hit first. Undefined if the
  mid never reaches 80.

A sequence fault (book untrusted) before a barrier is hit makes the label ``UNCERTAIN`` (the barrier may have been
crossed inside the gap). End of data / settlement without a barrier is ``NEITHER``.
"""
from __future__ import annotations

from . import config as C

T85, T65, NEITHER, UNCERTAIN = "85_BEFORE_65", "65_BEFORE_85", "NEITHER", "UNCERTAIN"
NS_MIN = 60 * C.NS_PER_S


class StructPath:
    def __init__(self, t_trigger: int, mid2_trigger: int):
        self.t_trigger = t_trigger
        self.mid2_trigger = mid2_trigger
        self.t80: int | None = t_trigger if mid2_trigger >= C.MID2_80 else None
        self.t85: int | None = None
        self.t65: int | None = None
        self.t85_after80: int | None = None
        self.t65_after80: int | None = None
        self.max_mid2 = mid2_trigger
        self.min_mid2 = mid2_trigger
        self.t_escape_above_80: int | None = None      # best bid > 80 (the market left a maximum-80 bid behind)
        self.esc_ord: int = 0                          # event ordinal of that observation (ties on time are broken by it)
        self.gap_before_resolution = False
        self.gap_before_resolution_80 = False
        self.n_obs = 0
        self._observe_threshold(t_trigger, mid2_trigger)

    def _observe_threshold(self, t: int, mid2: int) -> None:
        if self.t80 is None and mid2 >= C.MID2_80:
            self.t80 = t
        if self.t85 is None and mid2 >= C.MID2_TARGET:
            self.t85 = t
        if self.t65 is None and mid2 <= C.MID2_STOP:
            self.t65 = t
        if self.t80 is not None:
            if self.t85_after80 is None and mid2 >= C.MID2_TARGET:
                self.t85_after80 = t
            if self.t65_after80 is None and mid2 <= C.MID2_STOP:
                self.t65_after80 = t

    def on_mid(self, t: int, mid2: int, best_bid: int | None = None, ord: int = 0) -> None:
        self.n_obs += 1
        self.max_mid2 = max(self.max_mid2, mid2)
        self.min_mid2 = min(self.min_mid2, mid2)
        self._observe_threshold(t, mid2)
        if best_bid is not None and self.t_escape_above_80 is None and best_bid > C.ENTRY_E4_MAX:
            self.t_escape_above_80 = t
            self.esc_ord = ord

    def on_gap(self) -> None:
        if self.resolved_from_trigger() is None:
            self.gap_before_resolution = True
        if self.t80 is not None and self.resolved_from_80() is None:
            self.gap_before_resolution_80 = True

    @staticmethod
    def _first(a: int | None, b: int | None) -> str | None:
        if a is not None and (b is None or a <= b):
            return T85
        if b is not None:
            return T65
        return None

    def resolved_from_trigger(self) -> str | None:
        return self._first(self.t85, self.t65)

    def resolved_from_80(self) -> str | None:
        return self._first(self.t85_after80, self.t65_after80) if self.t80 is not None else None

    def label_from_trigger(self) -> str:
        r = self.resolved_from_trigger()
        if r:
            return r
        return UNCERTAIN if self.gap_before_resolution else NEITHER

    def label_from_80(self) -> str | None:
        if self.t80 is None:
            return None
        r = self.resolved_from_80()
        if r:
            return r
        return UNCERTAIN if self.gap_before_resolution_80 else NEITHER

    def same_minute_85(self) -> bool:
        """The 1-minute wall-clock bar that contains the trigger also reaches mid >= 85 (the exact situation in which
        a one-minute candle cannot order 'enter at 80' before 'target at 85')."""
        return self.t85 is not None and (self.t85 // NS_MIN) == (self.t_trigger // NS_MIN)

    def as_row(self) -> dict:
        def sec(t):
            return None if t is None else (t - self.t_trigger) / C.NS_PER_S
        return {
            "struct_t80_s": sec(self.t80), "struct_t85_s": sec(self.t85), "struct_t65_s": sec(self.t65),
            "struct_label_trigger": self.label_from_trigger(), "struct_label_80": self.label_from_80(),
            "struct_max_mid_c": self.max_mid2 / 200.0, "struct_min_mid_c": self.min_mid2 / 200.0,
            "struct_escape_above_80_s": sec(self.t_escape_above_80), "same_minute_85_flag": self.same_minute_85(),
            "struct_t85_after80_s": sec(self.t85_after80), "struct_t65_after80_s": sec(self.t65_after80),
        }
