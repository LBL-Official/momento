"""Fixture-based reconstruction tests for the hard basketball cases + reconciliation on a real game."""
from __future__ import annotations

from stryke.reconstruct import game as recon
from stryke.reconstruct.shots import mechanics, primary_zone, zone11

H, A = 1610612738, 1610612752     # BOS home, NYK away
HP = [1, 2, 3, 4, 5]
AP = [11, 12, 13, 14, 15]


def _box(home_players=HP, away_players=AP, status=3, bench_home=(6, 7), bench_away=(16,)):
    def players(ids, bench):
        out = [{"personId": p, "name": f"P{p}", "nameI": f"P. {p}", "position": "G", "jerseyNum": str(p), "starter": "1", "status": "ACTIVE", "played": "1",
                "statistics": {"minutes": "PT12M00.00S", "points": 0, "fieldGoalsAttempted": 0, "fieldGoalsMade": 0}} for p in ids]
        out += [{"personId": p, "name": f"P{p}", "nameI": f"P. {p}", "position": "", "jerseyNum": str(p), "starter": "0", "status": "ACTIVE", "played": "1",
                 "statistics": {"minutes": "PT0M00.00S", "points": 0}} for p in bench]
        return out
    return {"gameId": "0022500999", "gameEt": "2026-01-01T19:00:00-05:00", "gameTimeUTC": "2026-01-02T00:00:00Z", "gameStatus": status, "gameStatusText": "Final", "period": 1,
            "homeTeam": {"teamId": H, "teamTricode": "BOS", "score": 0, "players": players(home_players, bench_home), "statistics": {}},
            "awayTeam": {"teamId": A, "teamTricode": "NYK", "score": 0, "players": players(away_players, bench_away), "statistics": {}}}


class B:
    """Tiny action builder with running score and order numbers."""

    def __init__(self):
        self.acts = []
        self.sh = self.sa = 0
        self.n = 0

    def add(self, period, clock, actionType, team=None, pid=0, poss=None, **kw):
        self.n += 1
        a = {"actionNumber": self.n, "orderNumber": self.n * 10, "period": period, "clock": clock, "actionType": actionType, "personId": pid,
             "teamId": team, "teamTricode": {H: "BOS", A: "NYK"}.get(team), "possession": poss if poss is not None else (team or 0),
             "scoreHome": str(self.sh), "scoreAway": str(self.sa), "qualifiers": [], "subType": kw.pop("subType", ""), "descriptor": kw.pop("descriptor", None)}
        a.update(kw)
        self.acts.append(a)
        return a

    def score(self, team, pts):
        if team == H:
            self.sh += pts
        else:
            self.sa += pts
        self.acts[-1]["scoreHome"], self.acts[-1]["scoreAway"] = str(self.sh), str(self.sa)

    def shot(self, period, clock, team, pid, made, is3=False, area="Restricted Area", x=0, y=20, dist=2.0, **kw):
        a = self.add(period, clock, "3pt" if is3 else "2pt", team, pid, subType=kw.pop("subType", "Layup"), shotResult="Made" if made else "Missed",
                     area=area, xLegacy=x, yLegacy=y, shotDistance=dist, isFieldGoal=1, **kw)
        if made:
            self.score(team, 3 if is3 else 2)
        return a

    def ft(self, period, clock, team, pid, made, sub="1 of 1", descriptor=None):
        a = self.add(period, clock, "freethrow", team, pid, subType=sub, descriptor=descriptor, shotResult="Made" if made else "Missed",
                     description=f"{'' if made else 'MISS '}P{pid} {descriptor + ' ' if descriptor else ''}Free Throw {sub}")
        if made:
            self.score(team, 1)
        return a


def _period(b: B, p: int, end=True):
    b.add(p, "PT12M00.00S", "period", subType="start", poss=0)


def test_and_one_is_one_possession_and_counts_points():
    b = B()
    _period(b, 1)
    b.shot(1, "PT11M00.00S", H, 1, True)                       # made layup
    b.add(1, "PT11M00.00S", "foul", A, 11, poss=H, subType="personal", descriptor="shooting", foulDrawnPersonId=1)
    b.ft(1, "PT11M00.00S", H, 1, True, "1 of 1")               # and-one FT
    b.add(1, "PT10M40.00S", "turnover", A, 12, subType="bad pass")
    b.add(1, "PT00M00.00S", "period", subType="end", poss=H)
    r = recon.build("0022500999", b.acts, _box())
    poss = r["possessions"]
    assert poss[0]["off"] == "BOS" and poss[0]["pts"] == 3 and poss[0]["fga"] == 1 and poss[0]["fta"] == 1
    assert poss[0]["outcome"] == "made_fg" and poss[0]["end_kind"] == "fgm"
    assert r["shots"][0]["and_one"] is True
    assert [t["type"] for t in r["ft_trips"]] == ["and_one"]
    assert sum(p["pts"] for p in poss if p["off"] == "BOS") == 3
    pl = next(p for p in r["player_game"] if p["pid"] == 1)
    assert pl["pts"] == 3 and pl["fga"] == 1 and pl["fta"] == 1


def test_technical_ft_does_not_change_possession_and_is_credited_to_defence():
    b = B()
    _period(b, 1)
    b.add(1, "PT11M30.00S", "foul", A, 11, poss=H, subType="technical")
    b.ft(1, "PT11M30.00S", H, 2, True, "1 of 1", descriptor="technical")   # BOS shoots the technical while BOS has the ball
    b.shot(1, "PT11M10.00S", H, 1, False)
    b.add(1, "PT11M08.00S", "rebound", A, 13, subType="defensive", poss=A)
    b.shot(1, "PT10M50.00S", A, 11, True)
    b.add(1, "PT00M00.00S", "period", subType="end", poss=A)
    r = recon.build("0022500999", b.acts, _box())
    poss = r["possessions"]
    assert len([p for p in poss if p["off"] == "BOS"]) == 1
    bos = poss[0]
    assert bos["pts"] == 1 and bos["outcome"] == "missed_fg" and bos["end_pid"] == 1   # technical point on the possession, ending actor is the shooter
    assert [t["type"] for t in r["ft_trips"]] == ["technical"]
    assert r["ft_trips"][0]["possession_ending"] is False
    # a technical shot by the DEFENCE lands in pts_tech_def
    b2 = B()
    _period(b2, 1)
    b2.add(1, "PT11M30.00S", "foul", H, 1, poss=H, subType="technical")
    b2.ft(1, "PT11M30.00S", A, 12, True, "1 of 1", descriptor="technical")
    b2.acts[-1]["possession"] = H
    b2.shot(1, "PT11M10.00S", H, 1, True)
    b2.add(1, "PT00M00.00S", "period", subType="end", poss=H)
    r2 = recon.build("0022500999", b2.acts, _box())
    assert r2["possessions"][0]["pts"] == 2 and r2["possessions"][0]["pts_tech_def"] == 1


def test_offensive_rebound_continues_possession():
    b = B()
    _period(b, 1)
    b.shot(1, "PT11M00.00S", H, 1, False)
    b.add(1, "PT10M58.00S", "rebound", H, 4, subType="offensive")
    b.shot(1, "PT10M50.00S", H, 4, True)
    b.add(1, "PT00M00.00S", "period", subType="end", poss=H)
    r = recon.build("0022500999", b.acts, _box())
    p = r["possessions"]
    assert len(p) == 1 and p[0]["fga"] == 2 and p[0]["oreb"] == 1 and p[0]["pts"] == 2 and p[0]["end_pid"] == 4
    pl4 = next(x for x in r["player_game"] if x["pid"] == 4)
    assert pl4["oreb"] == 1


def test_team_rebound_is_not_a_player_rebound():
    b = B()
    _period(b, 1)
    b.shot(1, "PT11M00.00S", H, 1, False)
    b.add(1, "PT10M58.00S", "rebound", A, 0, subType="defensive", poss=A, qualifiers=["team"])
    b.add(1, "PT00M00.00S", "period", subType="end", poss=A)
    r = recon.build("0022500999", b.acts, _box())
    assert all(x["dreb"] == 0 for x in r["player_game"])
    assert r["team_game"][1]["pbp_dreb"] == 0


def test_multiple_substitutions_same_timestamp_and_minutes():
    b = B()
    _period(b, 1)
    b.shot(1, "PT06M00.00S", H, 1, True)
    b.add(1, "PT06M00.00S", "substitution", H, 1, subType="out")
    b.add(1, "PT06M00.00S", "substitution", H, 2, subType="out")
    b.add(1, "PT06M00.00S", "substitution", H, 6, subType="in")
    b.add(1, "PT06M00.00S", "substitution", H, 7, subType="in")
    b.ft(1, "PT06M00.00S", A, 11, True, "1 of 1")      # FT after the subs at the same clock: new lineup must be on court
    b.add(1, "PT00M00.00S", "period", subType="end", poss=A)
    r = recon.build("0022500999", b.acts, _box())
    segs = [s for s in r["segments"] if s["end_s"] > s["start_s"]]
    assert all(s["home_n"] == 5 and s["away_n"] == 5 for s in segs)
    mins = {p["pid"]: p["min"] for p in r["player_game"]}
    assert mins[1] == 6.0 and mins[6] == 6.0 and mins[3] == 12.0
    # the FT event carries the post-substitution lineup
    ft_ev = next(e for e in r["events"] if e["action_type"] == "freethrow")
    assert "6" in ft_ev["home_lineup"].split("-") and "1" not in ft_ev["home_lineup"].split("-")
    assert r["checks"]["segments_not_5v5"] == 0


def test_overtime_period_lengths_and_minutes():
    b = B()
    for p in (1, 2, 3, 4, 5):
        _period(b, p)
        b.shot(p, "PT05M00.00S" if p < 5 else "PT02M00.00S", H, 1, True)
        b.add(p, "PT00M00.00S", "period", subType="end", poss=H)
    r = recon.build("0022500999", b.acts, _box())
    assert r["game"]["periods"] == 5 and r["game"]["length_s"] == 2880 + 300
    assert next(p for p in r["player_game"] if p["pid"] == 1)["min"] == 53.0


def test_missing_substitution_period_start_is_inferred_and_counted():
    """Player 6 subs in during Q1 and is never subbed out; Q2 has no sub events at all. The Q2 five must be inferred."""
    b = B()
    _period(b, 1)
    b.add(1, "PT06M00.00S", "substitution", H, 1, subType="out")
    b.add(1, "PT06M00.00S", "substitution", H, 6, subType="in")
    b.add(1, "PT00M00.00S", "period", subType="end", poss=H)
    _period(b, 2)
    b.shot(2, "PT10M00.00S", H, 6, True)          # 6 acts first in Q2 -> was on court; others filled from Q1's closing five
    b.add(2, "PT00M00.00S", "period", subType="end", poss=H)
    r = recon.build("0022500999", b.acts, _box())
    assert r["game"]["inferred_gaps"] >= 4
    q2 = [s for s in r["segments"] if s["period"] == 2][0]
    assert q2["home_n"] == 5 and "6" in q2["home_lineup"].split("-") and "1" not in q2["home_lineup"].split("-")


def test_corrected_events_are_honoured_via_running_score():
    """The feed's running score is the source of truth for team points; a shot edited after the fact already shows its final result."""
    b = B()
    _period(b, 1)
    a = b.shot(1, "PT11M00.00S", H, 1, True)
    a["edited"] = "2026-01-02T01:00:00Z"
    b.add(1, "PT00M00.00S", "period", subType="end", poss=H)
    r = recon.build("0022500999", b.acts, _box())
    assert r["team_game"][0]["pbp_pts"] == 2 and r["possessions"][0]["pts"] == 2


def test_unordered_feed_is_sorted_by_order_number():
    b = B()
    _period(b, 1)
    b.shot(1, "PT11M00.00S", H, 1, True)
    b.add(1, "PT10M00.00S", "turnover", A, 12, subType="bad pass")
    b.add(1, "PT00M00.00S", "period", subType="end", poss=H)
    acts = list(reversed(b.acts))
    r = recon.build("0022500999", acts, _box())
    assert [e["action_type"] for e in r["events"]][:2] == ["period", "2pt"]


def test_shot_taxonomy_from_feed_labels_not_coordinates():
    a = {"actionType": "2pt", "subType": "Jump Shot", "descriptor": "driving floating", "qualifiers": ["pointsinthepaint"], "area": "In The Paint (Non-RA)", "xLegacy": 20, "yLegacy": 90, "shotDistance": 9.2}
    m = mechanics(a)
    assert m["floater"] and m["driving"] and m["jump"] and not m["pullup"]
    assert primary_zone(a, 2.0, 9.0, 9.2) == "paint"
    assert zone11("paint", 2.0, 9.0, 9.2) == "paint_r"
    three = {"actionType": "3pt", "subType": "Jump Shot", "descriptor": "step back", "qualifiers": [], "area": "Left Corner 3", "xLegacy": -225, "yLegacy": 30, "shotDistance": 22.7}
    assert primary_zone(three, -22.5, 3.0, 22.7) == "corner3"
    assert zone11("corner3", -22.5, 3.0, 22.7) == "corner3_l"
    assert zone11("atb3", -5.0, 24.0, 24.5) == "atb3_c"
    assert zone11("atb3", -18.0, 16.0, 24.1) == "wing3_l"
    assert zone11("mid_long", 0.5, 18.0, 18.0) == "mid_long"
    assert zone11("mid_long", 14.0, 10.0, 17.2) == "mid_r"


def test_real_game_reconciles_with_boxscore(real_game):
    gid, box, acts = real_game
    r = recon.build(gid, acts, box)
    c = r["checks"]
    assert c["max_min_diff"] <= 0.05
    assert c["max_pts_diff"] == 0
    assert c["max_fga_diff"] == 0
    assert c["segments_not_5v5"] == 0
    assert c["shots_eq_fga"] and c["shot_pts_eq_fg_pts"]
    for t in r["team_game"]:
        assert t["pts"] == t["pbp_pts"] == t["box_pts"]
        assert abs(t["poss"] - t["poss_formula"]) < 6
        assert t["box_fga"] == t["pbp_fga"] and t["box_fgm"] == t["pbp_fgm"]
    # zone attempts sum to FGA and zone points sum to FG points
    zones = {}
    for s in r["shots"]:
        zones[s["zone"]] = zones.get(s["zone"], 0) + 1
    assert sum(zones.values()) == sum(t["pbp_fga"] for t in r["team_game"])
    starters = [p for p in r["player_game"] if p["starter"]]
    assert len(starters) == 10 and all(p["pos"] for p in starters)
    # every possession with a usage event has an ending actor on the offensive five
    for p in r["possessions"]:
        if p["end_pid"]:
            assert str(p["end_pid"]) in p["off_lineup"].split("-")
