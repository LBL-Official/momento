"""Synthetic game builders for the live-method tests (no database, no network)."""
from __future__ import annotations
import itertools
from lcommon.interface import PregameContract, MarketObs, AvailItem
from lcommon.state import LiveState
from lcommon.snapshot import freeze
from lcommon.events import Builder

H, A = "10", "20"
NS = 10 ** 9


def contract(margin=3.0, total=146.0, pace=70.0, **kw):
    return PregameContract(m_id=kw.pop("m_id", "M9"), m_version="test-1", margin_mu=margin, total_mu=total, margin_sd=11.0, total_sd=17.0, p_home=0.6, pace=pace,
                           cutoff_ns=0, fingerprint="fp", **kw)


def state(period=2, clock=600.0, home=40, away=38, possession=1, tf=(3, 4), **kw):
    s = LiveState("g1", H, A, period=period, clock_s=clock, home=home, away=away, possession=possession, team_fouls=tf, receipt_ns=100 * NS, **kw)
    if "poss_n" not in kw and s.elapsed_s > 0:           # a consistent possession log: league pace (35 s per possession) and the score as points
        n = int(round(s.elapsed_s / 34.3))
        s.poss_n, s.poss_pts = (n, n), (home, away)
        seqs = []
        for side, pts in ((0, home), (1, away)):
            b, e = divmod(pts, n)
            seqs.append([(side, b + 1)] * e + [(side, b)] * (n - e))
        s.poss_seq = tuple(x for pair in zip(*seqs) for x in pair)
    return s


def snap(st=None, k=None, **kw):
    st = st or state()
    return freeze(st, k or contract(), 200 * NS, **kw)


_seq = itertools.count()


def play(typ, period, clock, team=None, athlete=None, home=0, away=0, text="", scoring=False, value=0, wall=None):
    n = next(_seq)
    return {"seq": n, "period": period, "clock_seconds": float(clock), "type_text": typ, "text": text, "team_id": team, "athlete_id_1": athlete, "scoring": scoring,
            "score_value": value, "home_score": home, "away_score": away, "wallclock_ns": wall if wall is not None else (1000 + n) * NS}


def toy_game():
    """A short scripted prefix: tip, scores, fouls (a 5th foul), subs, a TV timeout, halftime."""
    P = []
    P.append(play("Jumpball", 1, 1200, H, "h1", text="Jump Ball won by Home"))
    P.append(play("JumpShot", 1, 1180, H, "h1", 2, 0, scoring=True, value=2))
    P.append(play("Lost Ball Turnover", 1, 1160, A, "a1", 2, 0))
    P.append(play("JumpShot", 1, 1140, H, "h2", 2, 0))                        # miss
    P.append(play("Defensive Rebound", 1, 1135, A, "a2", 2, 0))
    P.append(play("JumpShot", 1, 1120, A, "a2", 2, 3, scoring=True, value=3))
    for k in range(5):
        P.append(play("PersonalFoul", 1, 1000 - 10 * k, H, "h3", 2, 3))
    P.append(play("Substitution", 1, 900, H, "h4", 2, 3, text="X subbing in for Home"))
    P.append(play("OfficialTVTimeOut", 1, 880, None, None, 2, 3))
    P.append(play("End Period", 1, 0, None, None, 20, 18, text="End of 1st half"))
    P.append(play("PersonalFoul", 2, 1100, A, "a1", 20, 18))
    return P
