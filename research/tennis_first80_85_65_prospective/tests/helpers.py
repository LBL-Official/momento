"""Synthetic-scenario harness: drives the REAL ``MatchEngine`` with explicit book / print / poll events.

Prices are cents (YES terms) and quantities are contracts; the harness converts to e4 / hundredths. ``asks`` are given
in YES-price terms and stored as NO bids at ``100 - price``, exactly like the archive replay.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "src")))

import tfx  # noqa: E402,F401  (puts the vendored momento_archive first on sys.path)
from tfx import config as C  # noqa: E402
from tfx.book import Book  # noqa: E402
from tfx.events import DeltaEv, FaultEv, FeedGapEv, PollEv, QualityEv, SnapshotEv, StatusEv, TradeEv  # noqa: E402
from tfx.lifecycle import LCConfig  # noqa: E402
from tfx.match_engine import MatchEngine, PRIMARY_LABEL  # noqa: E402
from tfx.phase import state_of  # noqa: E402
from tfx.spec import MatchSpec  # noqa: E402

NS = 1_000_000_000
MS = 1_000_000
A, B = "KXATPMATCH-26OCT06AAABBB-AAA", "KXATPMATCH-26OCT06AAABBB-BBB"


def e4(c):
    return int(round(c * 100))


def h(q):
    return int(round(q * 100))


class Sim:
    def __init__(self, *, size=1250, variant="PESSIMISTIC", fee_type="quadratic_with_maker_fees", mult=1000,
                 study_start_ns=0, trace=False, extra_cfgs=None, submit_ms=250, cancel_ms=250, t0_s=10_000,
                 series="KXATPMATCH", tour="ATP", tournament="ATP Shanghai"):
        self.spec = MatchSpec(event_ticker="KXATPMATCH-26OCT06AAABBB", series=series, tickers=[A, B],
                              players={A: "Player A", B: "Player B"}, tour=tour, tournament_name=tournament,
                              round="Round Of 128", best_of=3, milestone_id="MS-1", fee_type=fee_type,
                              fee_multiplier_milli=mult)
        cfg = LCConfig(label=PRIMARY_LABEL, size_h=h(size), variant=variant, submit_ms=submit_ms, cancel_ms=cancel_ms,
                       fee_type=fee_type, mult_milli=mult)
        cfgs = [cfg] + (extra_cfgs or [])
        self.cfgs = cfgs
        self.study_start_ns = study_start_ns
        self.eng = MatchEngine(self.spec, study_start_ns, configs=cfgs, trace=trace)
        self.events = []                                  # every event fed to the engine (for truncation-invariance tests)
        _orig = self.eng.feed

        def _rec(ev, _orig=_orig, _log=self.events):
            _log.append(ev)
            _orig(ev)
        self.eng.feed = _rec
        self.t = t0_s * NS
        self.rec = 0
        self.mirror = {A: Book(), B: Book()}
        self.result = None

    # ---------------------------------------------------------------- time
    def _tick(self, dt_ms=0):
        self.t += int(dt_ms * MS)
        self.rec += 1
        return self.t, self.rec

    def wait(self, ms):
        self.t += int(ms * MS)

    # ---------------------------------------------------------------- live feed
    def poll(self, status="not_started", widget="none", dt_ms=0):
        t, r = self._tick(dt_ms)
        self.eng.feed(PollEv(t, r, milestone_id="MS-1", state=state_of(status, widget), status=status,
                             widget_status=widget))

    def pre(self, dt_ms=0):
        self.poll("not_started", "none", dt_ms)

    def live(self, dt_ms=0):
        self.poll("live", "live", dt_ms)

    def beat(self, ms):
        """Advance time by ``ms`` with a live-feed heartbeat (a poll): runs due scheduled actions deterministically."""
        self.poll("live", "live", ms)

    def interrupted(self, dt_ms=0):
        self.poll("interrupted", "live", dt_ms)

    def finished(self, dt_ms=0):
        self.poll("closed", "finished", dt_ms)

    # ---------------------------------------------------------------- books
    def snapshot(self, tk, bids, asks, dt_ms=0):
        """Full book (a new generation)."""
        t, r = self._tick(dt_ms)
        yes = {e4(p): h(q) for p, q in bids.items() if q > 0}
        no = {e4(100 - p): h(q) for p, q in asks.items() if q > 0}
        self.mirror[tk].load(yes.items(), no.items())
        self.eng.feed(SnapshotEv(t, r, ticker=tk, yes=dict(yes), no=dict(no), gen=1))

    def book(self, tk, bids, asks, dt_ms=0):
        """Move the book to ``bids`` / ``asks`` by emitting one delta per changed level (removals first)."""
        b = self.mirror[tk]
        want_yes = {e4(p): h(q) for p, q in bids.items() if q > 0}
        want_no = {e4(100 - p): h(q) for p, q in asks.items() if q > 0}
        first = True
        for side, cur, want in (("yes", dict(b.yes.q), want_yes), ("no", dict(b.no.q), want_no)):
            for price in sorted(set(cur) | set(want)):
                d = want.get(price, 0) - cur.get(price, 0)
                if d == 0:
                    continue
                t, r = self._tick(dt_ms if first else 0)
                first = False
                b.apply(side, price, d)
                self.eng.feed(DeltaEv(t, r, ticker=tk, side=side, price=price, delta_h=d, gen=1))

    def quote(self, tk, bid, ask, bq=1000, aq=1000, dt_ms=0, extra_bids=None, extra_asks=None):
        bids = {bid: bq, **(extra_bids or {})}
        asks = {ask: aq, **(extra_asks or {})}
        self.book(tk, bids, asks, dt_ms)

    def both(self, tk, bid, ask, dt_ms=0, **kw):
        """Set ``tk`` and the complementary quote on the other ticker (YES_other = 100 - YES)."""
        other = B if tk == A else A
        self.quote(tk, bid, ask, dt_ms=dt_ms, **kw)
        self.quote(other, 100 - ask, 100 - bid)

    def fault(self, tk, reason="GAP", dt_ms=0):
        t, r = self._tick(dt_ms)
        self.mirror[tk].fault()
        self.eng.feed(FaultEv(t, r, ticker=tk, reason=reason))

    def resnapshot(self, tk, bids, asks, dt_ms=0):
        self.snapshot(tk, bids, asks, dt_ms)

    # ---------------------------------------------------------------- prints / status / quality
    def trade(self, tk, price, count, taker, dt_ms=0):
        t, r = self._tick(dt_ms)
        self.eng.feed(TradeEv(t, r, ticker=tk, yes_price=e4(price), count_h=h(count), taker_side=taker, trade_id=f"T{r}"))

    def sell_into_bids(self, tk, price, count, dt_ms=0):
        """taker SOLD YES (hit resting YES bids at ``price``)."""
        self.trade(tk, price, count, "no", dt_ms)

    def buy_from_asks(self, tk, price, count, dt_ms=0):
        self.trade(tk, price, count, "yes", dt_ms)

    def status(self, tk, status=None, result=None, event_type="settled", dt_ms=0):
        t, r = self._tick(dt_ms)
        self.eng.feed(StatusEv(t, r, ticker=tk, event_type=event_type, status=status, result=result))

    def quality(self, ev, tk=None, dt_ms=0):
        t, r = self._tick(dt_ms)
        self.eng.feed(QualityEv(t, r, ev=ev, ticker=tk))

    def feed_gap(self, seconds):
        t, r = self._tick()
        self.eng.feed(FeedGapEv(t, r, t_end=t + int(seconds * NS)))

    # ---------------------------------------------------------------- standard openings
    def open_below(self, bid=76, ask=78):
        """PRE poll, first books below 79 on both tickers, then LIVE."""
        self.pre()
        self.snapshot(A, {bid: 1000}, {ask: 1000}, dt_ms=1)
        self.snapshot(B, {100 - ask: 1000}, {100 - bid: 1000}, dt_ms=1)
        self.wait(5_000)
        self.pre()                               # the live feed keeps confirming PRE (real cadence: every 10 s)
        self.wait(115_000)                       # two minutes of pre-match before play: gives the candle comparator a prior bar
        self.live()

    def finish(self, result=None, tk=A):
        if result is not None:
            self.status(tk, status="settled", result=result, dt_ms=5)
        self.result = self.eng.finish(self.t + 10 * NS)
        return self.result

    # convenient views
    @property
    def lc(self):
        return self.eng.lcs.get(PRIMARY_LABEL)

    def srow(self):
        return self.result.signal_row
