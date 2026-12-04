"""ESPN men's-college PBP -> LiveState, strictly from the prefix of events RECEIVED by a cutoff.

Input rows are STRYKE-NCAAB `plays` rows (dicts): seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring,
score_value, away_score, home_score, wallclock_ns. The state at a cutoff is a function of the events with receipt_ns <= cutoff only
(`state_at`); a mutation test proves later events cannot change it.

Receipt time: the archive stores ESPN's own wall clock per play, not our receive time. Reconstructed receipt = wallclock_ns +
RECEIPT_LAG_S (declared, the measured NCAAB feed lag order of magnitude); pit_basis says so. A recorded receipt column, when present
on a row (`receipt_ns`), wins.

Possession log (for latent updating): a possession is closed by a made FG (once the trip's free throws are done), a turnover, or the
other team's first action (defensive rebound / shot / FT). Points are the points scored on it. Approximate by construction (and-ones,
dead-ball sequences) and labelled so; the replay test compares counts to the box formula.
"""
from __future__ import annotations
from .state import LiveState, HALF_S, OT_S, FOUL_OUT, POS_HOME, POS_AWAY, POS_UNKNOWN

RECEIPT_LAG_S = 60.0
SHOT_TYPES = {"JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot"}
FT = "MadeFreeThrow"
IGNORE_FOR_POSS = {"Substitution", "PersonalFoul", "Technical Foul", "OfficialTVTimeOut", "ShortTimeOut", "RegularTimeOut",
                   "End Period", "End Game", "Jumpball", "Coach's Challenge (Stands)", "Coach's Challenge (Overturned)"}


def receipt_of(row: dict) -> int:
    r = row.get("receipt_ns")
    if r:
        return int(r)
    return int(row["wallclock_ns"]) + int(RECEIPT_LAG_S * 1e9)


def _period_len(p: int) -> float:
    return HALF_S if p <= 2 else OT_S


class Builder:
    """Incremental state builder. Feed events in seq order; `snapshot()` copies the current state."""

    def __init__(self, game_id, home_id, away_id):
        self.s = LiveState(game_id=str(game_id), home_id=str(home_id), away_id=str(away_id))
        self.cur = POS_UNKNOWN           # side currently holding the ball (possession log)
        self.cur_pts = 0
        self.closing = False             # a made FG just happened; FTs by the same team may follow
        self.tf = [0, 0]
        self.sides = {str(home_id): 0, str(away_id): 1}
        self.pf = {}
        self.team_of = {}
        self.oncourt = {str(home_id): set(), str(away_id): set()}
        self.pn = [0, 0]
        self.pp = [0, 0]
        self.seq = []
        self.dq = set()
        self.lastseen = {}
        self.jbw = []                    # sides that won each 'Jump Ball won by' row: the first is the tip, later ones are held-ball arrow uses
        self.on_close = None              # optional callback(side_index, points, period, clock_s)

    def set_starters(self, team_id, athlete_ids):
        """Seed the on-court five at tip (a live feed knows the starters at the tip; a retrospective replay reads them from the box score and says so)."""
        self.oncourt[str(team_id)] = {str(a) for a in athlete_ids}
        for a in athlete_ids:
            self.team_of[str(a)] = str(team_id)

    def _enter(self, tid, aid):
        """Put a player on the court; a sixth evicts the least recently active one (a missed substitution row heals itself)."""
        oc = self.oncourt[tid]
        self.lastseen[aid] = self.s.elapsed_s
        if aid in oc or aid in self.dq:
            return
        oc.add(aid)
        if len(oc) > 5:
            oc.discard(min((x for x in oc if x != aid), key=lambda x: self.lastseen.get(x, -1.0)))

    def _close(self):
        if self.cur in (POS_HOME, POS_AWAY):
            i = 0 if self.cur == POS_HOME else 1
            self.pn[i] += 1
            self.pp[i] += self.cur_pts
            self.seq.append((i, self.cur_pts))
            if self.on_close:
                self.on_close(i, self.cur_pts, self.s.period, self.s.clock_s)
        self.cur_pts = 0
        self.closing = False

    def _side_of(self, tid):
        return self.sides.get(str(tid)) if tid is not None else None

    def feed(self, e: dict):
        s = self.s
        typ, tid = e["type_text"], e.get("team_id")
        side = self._side_of(tid)
        per = int(e["period"]) if e.get("period") is not None else s.period
        if per != s.period:                                    # period change: foul reset at the half only (OT carries)
            if per == 2:
                self.tf = [0, 0]
            s.period = per
        if e.get("clock_seconds") is not None:
            s.clock_s = float(e["clock_seconds"])
        if e.get("home_score") is not None:
            s.home, s.away = int(e["home_score"]), int(e["away_score"])
        a1 = e.get("athlete_id_1")
        if a1 is not None and side is not None:
            self.team_of[str(a1)] = str(tid)
        s.stoppage = "LIVE"
        if typ == "Substitution":
            txt = e.get("text") or ""
            if a1 is not None and side is not None:
                if "subbing in" in txt:
                    self._enter(str(tid), str(a1))
                else:
                    self.oncourt[str(tid)].discard(str(a1))
            s.stoppage = "LIVE"

        elif typ in ("PersonalFoul", "Technical Foul"):
            if typ == "PersonalFoul" and a1 is not None:
                k = str(a1)
                self.pf[k] = self.pf.get(k, 0) + 1
                if self.pf[k] >= FOUL_OUT:
                    self.dq.add(k)
                if side is not None:
                    self.tf[side] += 1
        elif typ == "OfficialTVTimeOut":
            s.media_timeouts += 1
            s.stoppage = "MEDIA_TIMEOUT"
        elif typ in ("ShortTimeOut", "RegularTimeOut"):
            s.stoppage = "TEAM_TIMEOUT"
        elif typ == "End Period":
            self._close()
            s.stoppage = "END_PERIOD"
            if per == 1:
                s.media_timeouts = 0
        elif typ == "End Game":
            self._close()
            s.stoppage = "FINAL"
        elif typ == "Jumpball":
            if "won by" in (e.get("text") or "") and side is not None:
                self.cur = POS_HOME if side == 0 else POS_AWAY
                self.jbw.append(self.cur)
        if typ not in IGNORE_FOR_POSS and side is not None:    # an action by `side`
            who = POS_HOME if side == 0 else POS_AWAY
            if typ == "Lost Ball Turnover" or "Turnover" in typ:
                if self.cur == who or self.cur == POS_UNKNOWN:
                    self.cur = who
                self._close()
                self.cur = -who
            else:
                if self.cur not in (who,) and not (typ == FT and self.closing and self.cur == who):
                    if self.cur != POS_UNKNOWN:
                        self._close()
                    self.cur = who
                if e.get("scoring"):
                    self.cur_pts += int(e.get("score_value") or 0)
                    if typ in SHOT_TYPES:
                        self.closing = True
        if typ != "Substitution" and a1 is not None and side is not None and typ not in ("Technical Foul", "End Period", "End Game") and "TimeOut" not in typ:
            # an actor never announced as entering must already be on the court (how the starters are inferred from the feed alone); done AFTER the
            # foul bookkeeping so a fifth foul disqualifies him first
            self._enter(str(tid), str(a1))
        s.possession = self.cur
        s.team_fouls = (self.tf[0], self.tf[1])
        s.event_seq = int(e["seq"])
        s.receipt_ns = receipt_of(e)
        s.pit_basis = "recorded" if e.get("receipt_ns") else "reconstructed"

    def snapshot(self) -> LiveState:
        s = self.s
        out = LiveState(**{k: getattr(s, k) for k in s.__dataclass_fields__})
        out.player_fouls = dict(self.pf)
        out.athlete_team = dict(self.team_of)
        out.dq = tuple(sorted(self.dq))
        if self.jbw:                      # arrow: the tip LOSER holds it; every later 'won by' row is a held-ball use that flips it
            out.arrow = -self.jbw[0] if (len(self.jbw) - 1) % 2 == 0 else self.jbw[0]
        out.on_court = {t: tuple(sorted(v)) for t, v in self.oncourt.items()}
        out.poss_n = (self.pn[0], self.pn[1])
        out.poss_pts = (self.pp[0], self.pp[1])
        out.poss_seq = tuple(self.seq)
        return out


def state_at(plays: list[dict], game_id, home_id, away_id, cutoff_ns: int | None = None, upto_seq: int | None = None) -> LiveState:
    """State from the events whose receipt time is <= cutoff_ns (and seq <= upto_seq). Later events are never read."""
    b = Builder(game_id, home_id, away_id)
    for e in sorted(plays, key=lambda r: int(r["seq"])):
        if cutoff_ns is not None and receipt_of(e) > cutoff_ns:
            break
        if upto_seq is not None and int(e["seq"]) > upto_seq:
            break
        b.feed(e)
    return b.snapshot()


def triggers(plays: list[dict], game_id, home_id, away_id, starters=None) -> list[dict]:
    """Decision triggers of a game in receipt order: TIP (first event), every official TV timeout, HALFTIME, each state frozen at the
    trigger event's own receipt time. Overtime and final are reported, not triggers (a decision needs live time to act)."""
    out, b = [], Builder(game_id, home_id, away_id)
    for tid, aid in (starters or ()):
        b.oncourt.setdefault(str(tid), set()).add(str(aid))
        b.team_of[str(aid)] = str(tid)
    ordered = sorted(plays, key=lambda r: int(r["seq"]))
    first = True
    for e in ordered:
        b.feed(e)
        kind = None
        if first:
            kind, first = "TIP", False
        if e["type_text"] == "OfficialTVTimeOut":
            kind = "MEDIA_TIMEOUT"
        elif e["type_text"] == "End Period" and int(e["period"]) == 1:
            kind = "HALFTIME"
        if kind:
            out.append({"kind": kind, "seq": int(e["seq"]), "receipt_ns": receipt_of(e), "state": b.snapshot()})
    return out
