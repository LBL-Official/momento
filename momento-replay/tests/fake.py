"""Synthetic feed for engine tests (same interface as feed.Game)."""
class FakeFeed:
    def __init__(self, prints=None, l1=None, has_prints=True, sizes_known=False, snaps=None):
        self.prints = prints or {}          # s -> [(t, px, cnt)] sorted
        self._l1 = l1 or {}                 # s -> callable(t) -> (nb, na, nbs, nas) or tuple
        self.has_prints, self.sizes_known = has_prints, sizes_known
        self.snaps = snaps or {}            # s -> [(t, nb, na, nbs, nas)]
    def l1(self, s, t):
        v = self._l1.get(s, (40.0, 44.0, None, None))
        return v(t) if callable(v) else v
    def prints_between(self, s, a, b):
        return [(i, t, px, c) for i, (t, px, c) in enumerate(self.prints.get(s, [])) if a < t <= b]
    def snapshots_between(self, s, a, b):
        return [x for x in self.snaps.get(s, []) if a < x[0] <= b]
