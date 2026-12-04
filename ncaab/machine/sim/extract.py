"""Possession-SEGMENT extraction from STRYKE-NCAAB play-by-play (ESPN men's college), for the possession simulator (spec 4.3).

One row per SEGMENT: a live-ball stretch of one offence between a start (period start, a turnover / make / defensive rebound / dead ball, or an
offensive rebound) and its terminal event. A possession = one segment plus its offensive-rebound continuations (an offensive rebound is NOT a
change of possession: it starts a new segment of the SAME offence under the 20 s shot clock).

Outcome codes: m2 / m3 (made; `and1` + the and-one FT on the row), x2 / x3 (missed; `oreb`=1 when the offence kept the ball), tov (turnover,
incl. offensive fouls ESPN logs as turnovers), ft (a defensive foul that sent the offence to the line: `nft` FTs logged, `ftm` made,
`ft_oreb`=1 when a missed last FT was rebounded by the shooter), cens (period ended inside the segment: right-censored duration).
Clock: game clock. FTs are DEAD BALL: a trip's terminal clock is the foul's clock and the next segment starts there. Resolution of the feed = 1 s.
Team fouls: PersonalFoul counts for the committing team (reset at the half, carried into OT) as `ncaab_machine.possessions` does.
Technical fouls and their FTs are skipped. Substitutions / steals / blocks / timeouts / challenges do not move the state.
Reads the store read-only; one chunk of games per call.
"""
from __future__ import annotations

import re

SHOTS = {"JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot"}
FT_RE = re.compile(r"free throw (\d) of (\d)")
REG, OT = 1200.0, 300.0
SK = {"period": 0, "make": 1, "live": 2, "tov": 3, "dead": 4, "oreb": 5, "ftoreb": 6}
COLS = ["game_id", "period", "seg_idx", "start_kind", "start_clock", "dur", "cens", "off_home", "margin_off", "def_tf", "off_tf", "outcome",
        "pts", "nft", "ftm", "and1", "oreb", "ft_oreb", "ft_made_first", "end_clock", "home_score", "away_score"]


class _P:
    def __init__(self, gid, home, away):
        self.gid, self.home, self.away = gid, home, away
        self.rows: list[dict] = []
        self.tf = {home: 0, away: 0}
        self.score = [0, 0]
        self.per = None
        self.start = REG
        self.kind = SK["period"]
        self.idx = 0
        self.off = None                 # team holding the ball in the open segment (None = unknown)
        self.s_score = (0, 0)           # score at the segment start
        self.s_tf = dict(self.tf)
        self.open = False               # a segment is open (no terminal yet)
        self.pend = None                # ("miss", team, clock, row) | ("ftmiss", team, row|None)
        self.last_make = None
        self.trip = None
        self.foul_by = None
        self.tech = 0
        self.seen = set()

    # ---------------------------------------------------------------- helpers
    def begin(self, kind, clock, idx, off):
        self.start, self.kind, self.idx, self.off = clock, kind, idx, off
        self.s_score = (self.score[0], self.score[1])
        self.s_tf = dict(self.tf)
        self.open = True

    def other(self, t):
        return self.away if t == self.home else self.home

    def margin_off(self, t):
        d = self.s_score[0] - self.s_score[1]
        return d if t == self.home else -d

    def emit(self, team, outcome, end_clock, **kw):
        r = dict(game_id=self.gid, period=self.per, seg_idx=self.idx, start_kind=self.kind, start_clock=self.start,
                 dur=max(self.start - end_clock, 0.0), cens=0, off_home=1 if team == self.home else 0, margin_off=self.margin_off(team),
                 def_tf=self.s_tf[self.other(team)], off_tf=self.s_tf[team], outcome=outcome, pts=0, nft=0, ftm=0, and1=0, oreb=0, ft_oreb=0,
                 ft_made_first=-1, end_clock=end_clock, home_score=self.score[0], away_score=self.score[1])
        r.update(kw)
        self.rows.append(r)
        self.open = False
        return len(self.rows) - 1

    def censor(self):
        if self.open and self.off is not None and self.start > 0.5:
            self.emit(self.off, "cens", 0.0, cens=1)

    def close_trip(self):
        t = self.trip
        if t is None:
            return
        r = self.rows[t["row"]]
        r["nft"], r["ftm"], r["pts"], r["ft_made_first"] = t["n"], t["made"], t["made"], t["first"]
        self.trip = None

    # ---------------------------------------------------------------- one play
    def feed(self, p):
        pid = p.get("play_id")
        if pid is not None:
            if pid in self.seen:
                return
            self.seen.add(pid)
        pr, clk, tt, tm = p.get("period"), p.get("clock_seconds"), p.get("type_text"), p.get("team_id")
        if pr is None or clk is None:
            return
        pr = int(pr)
        H, A = self.home, self.away
        if p.get("home_score") is not None and p.get("away_score") is not None:
            self.score = [int(p["home_score"]), int(p["away_score"])]
        if pr != self.per:
            self.close_trip()
            self.censor()
            self.per = pr
            if pr == 2:
                self.tf = {H: 0, A: 0}
            self.pend = self.last_make = self.trip = self.foul_by = None
            self.begin(SK["period"], REG if pr <= 2 else OT, 0, None)
        if tt == "MadeFreeThrow":
            m = FT_RE.search(p.get("text") or "")
            k, n = (int(m.group(1)), int(m.group(2))) if m else (1, 2)
            made = 1 if p.get("scoring") else 0
            if self.tech > 0:
                self.tech -= 1
                return
            if tm not in (H, A):
                return
            lm = self.last_make
            if n == 1 and lm is not None and self.rows[lm]["end_clock"] - clk <= 1.0 and self.rows[lm]["off_home"] == (1 if tm == H else 0):
                r = self.rows[lm]
                r["and1"], r["nft"], r["ftm"], r["pts"] = 1, 1, made, r["pts"] + made
                self.last_make = None
                self.pend = None if made else ("ftmiss", tm, None, True)
                return
            if self.trip is not None and k > 1:
                self.trip["n"] += 1
                self.trip["made"] += made
                self.pend = None if made else ("ftmiss", tm, self.trip["row"], k == n)
                return
            self.close_trip()
            fc = self.foul_by[1] if self.foul_by is not None and self.foul_by[0] != tm and abs(self.foul_by[1] - clk) <= 3 else clk
            # the segment that ended in this foul started at self.start (if still open) else at the clock of the previous restart
            if not self.open:
                self.begin(SK["dead"], fc, 0, tm)
            self.off = tm
            row = self.emit(tm, "ft", fc, nft=1, ftm=made, pts=made, ft_made_first=made)
            self.trip = {"row": row, "n": 1, "made": made, "first": made}
            self.pend = None if made else ("ftmiss", tm, row, n == 1)
            self.last_make = None
            self.begin(SK["dead"], fc, 0, None if not made or n == 1 else None)
            self.off = None
            return
        if self.trip is not None and (tt in SHOTS or tt in ("Lost Ball Turnover", "PersonalFoul")):
            self.close_trip()                  # substitutions / timeouts between the FTs of one trip must NOT close it
        if tt == "Technical Foul":
            self.tech = 2                      # its FTs follow immediately; cleared by the next real play (a technical without FTs must not eat real ones)
            return
        if tt in SHOTS or tt in ("Lost Ball Turnover", "PersonalFoul", "Offensive Rebound", "Defensive Rebound", "Dead Ball Rebound"):
            self.tech = 0
        if tt == "PersonalFoul" and tm in (H, A):
            self.tf[tm] += 1
            self.foul_by = (tm, clk)
            return
        if tt in SHOTS and p.get("shooting") and tm in (H, A):
            made = bool(p.get("scoring"))
            val = 3 if (int(p.get("score_value") or 0) == 3 or "three" in (p.get("text") or "").lower()) else 2
            if self.pend is not None and self.pend[0] == "miss":
                if self.pend[1] == tm:                    # no logged rebound: a put-back of the same team's miss
                    self.rows[self.pend[3]]["oreb"] = 1
                    self.begin(SK["oreb"], self.pend[2], self.rows[self.pend[3]]["seg_idx"] + 1, tm)
                else:
                    self.begin(SK["live"], self.pend[2], 0, tm)
            self.pend = None
            if not self.open:
                self.begin(SK["live"], self.start, 0, tm)
            self.off = tm
            row = self.emit(tm, ("m" if made else "x") + str(val), clk, pts=val if made else 0)
            if made:
                self.last_make = row
                self.begin(SK["make"], clk, 0, self.other(tm))
            else:
                self.last_make = None
                self.pend = ("miss", tm, clk, row)
            return
        if tt == "Lost Ball Turnover" and tm in (H, A):
            if self.pend is not None and self.pend[0] == "miss":
                self.begin(SK["live"], self.pend[2], 0, tm)
            if not self.open:
                self.begin(SK["live"], self.start, 0, tm)
            self.off = tm
            self.emit(tm, "tov", clk)
            self.pend = self.last_make = None
            self.begin(SK["tov"], clk, 0, self.other(tm))
            return
        if tt in ("Offensive Rebound", "Defensive Rebound", "Dead Ball Rebound"):
            if self.pend is not None and self.pend[0] == "miss":
                sh = self.pend[1]
                if tm == sh and tt != "Defensive Rebound":
                    self.rows[self.pend[3]]["oreb"] = 1
                    self.begin(SK["oreb"], clk, self.rows[self.pend[3]]["seg_idx"] + 1, sh)
                else:
                    self.begin(SK["live"], clk, 0, self.other(sh))
            elif self.pend is not None and self.pend[0] == "ftmiss" and not self.pend[3]:
                return                         # team / dead-ball rebound between the FTs of a trip: not a possession event
            elif self.pend is not None and self.pend[0] == "ftmiss":
                self.close_trip()
                sh = self.pend[1]
                if tm == sh and tt != "Defensive Rebound":
                    if self.pend[2] is not None:
                        self.rows[self.pend[2]]["ft_oreb"] = 1
                    self.begin(SK["ftoreb"], clk, 1, sh)
                else:
                    self.begin(SK["live"], clk, 0, self.other(sh))
            self.pend = None
            return

    def finish(self):
        self.close_trip()
        self.censor()
        return self.rows


def parse_game(gid: str, plays: list[dict], home: str, away: str) -> list[dict]:
    """plays: dicts with period, clock_seconds, type_text, team_id, scoring, score_value, shooting, text, home_score, away_score, play_id, in seq order."""
    pp = _P(gid, str(home), str(away))
    for p in plays:
        pp.feed(p)
    return pp.finish()
