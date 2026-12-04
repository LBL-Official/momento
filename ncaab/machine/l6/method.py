"""L6 -- player- and lineup-aware live update.

Supporting backbone: the Bayesian Gaussian continuation (the same arithmetic as L3's batch posterior). On top of it L6 turns the live ON-COURT
FIVE into a margin shift:
  strength(player) = BETA_BOX * (game_score_per_40 - REPLACEMENT)          (avail.py: PROVISIONAL_UNFITTED, built from games BEFORE the decision)
  lineup effect per team = sum over the five on court of strength  -  expected rotation strength (sum over the rotation of strength x minutes/40)
  remaining shift = (home effect - away effect) x (R / 2400) x persistence      persistence = min(1, 300 / R)  (a stint lasts ~5 min; PROVISIONAL)
  fouled-out / ejected players are removed from the expected rotation for the rest of the game (and cannot return);
  players with four fouls on court are reported (foul trouble) but move nothing.
It needs the PREGAME player table in the contract (`contract.provenance["player_g40"]`: athlete_id -> (team_id, g40, minutes_per_game)); without it,
or without an on-court list (the feed gives substitutions; a start-of-game five is unknown until the first substitution) L6 is UNAVAILABLE for
that decision. It is DEGRADED by construction: the beta is unfitted. Needs margin_mu + total_mu.
"""
from __future__ import annotations
import math
from lcommon.interface import LiveMethod, LiveForecast, STATUS_DEGRADED, STATUS_OK, Unavailable, register_method
from lcommon import core, analytic as AN, avail as AV

PERSIST_S = 240.0     # replaced by the fitted segment horizon in l6_beta.json when present


def team_effect(state, team_id, table, beta=None) -> tuple[float, dict]:
    """(lineup effect in points per 40, diagnostics) for one team from the on-court list.
    Fill rule (labelled): slots of the five that the feed has not established, and players missing from the table, are filled with the team's
    expected-rotation average strength (effect 0 for that slot) -- never dropped, never guessed upward."""
    b = AV.beta() if beta is None else beta
    five = [a for a in state.on_court.get(team_id, ()) if a not in state.dq]
    rot = [(aid, g, mpg) for aid, (tid, g, mpg) in table.items() if tid == team_id]
    if not rot:
        raise Unavailable(f"no player table for team {team_id}", "NO_PLAYER_TABLE")
    s = lambda g: b * (g - AV.REPLACEMENT_GMSC40)
    live_rot = [(aid, g, m) for aid, g, m in rot if aid not in state.dq]
    exp = sum(s(g) * min(m / 40.0, 1.0) for aid, g, m in live_rot)
    avg_slot = exp / 5.0
    known = [a for a in five if a in table][:5]
    n_fill = 5 - len(known)
    now = sum(s(table[a][1]) for a in known) + n_fill * avg_slot
    return now - exp, {"five": five, "known_in_table": len(known), "filled_slots": n_fill, "expected_rotation": exp}


def _horizon() -> float:
    import json, pathlib
    f = pathlib.Path(__file__).with_name("artifacts") / "l6_beta.json"
    return float(json.loads(f.read_text())["horizon_s"]) if f.exists() else PERSIST_S


@register_method
class L6Method(LiveMethod):
    id, version, name = "L6", "0.1.0", "Player- and lineup-aware live update (on-court five + fouls/DQ)"
    requires = ("margin_mu", "total_mu")

    def _forecast(self, snap, budget):
        table = snap.contract.provenance.get("player_g40")
        if not table or not any(t == snap.state.home_id for t, _, _ in table.values()) or not any(t == snap.state.away_id for t, _, _ in table.values()):
            # labelled fallback: no prior box scores for a team (early season / new roster) -> the lineup effect is 0, the forecast is the Bayesian Gaussian backbone, DEGRADED
            p = core.prepare(snap)
            st = snap.state
            win, tie = AN.win_normal(st.margin, p.mean_m, math.sqrt(p.var_m), p.p_ot)
            return LiveForecast(self.id, self.version, STATUS_DEGRADED, p_home=win, margin_mean=st.margin + p.mean_m, margin_sd=math.sqrt(p.var_m),
                                total_mean=st.home + st.away + p.mean_t + tie * p.ot_total, total_sd=math.sqrt(p.var_t), p_ot=tie,
                                flags=list(p.flags) + ["LINEUP_NO_PLAYER_TABLE_FALLBACK_ZERO_LINEUP_EFFECT"], extra={"lineup_shift_pts": 0.0, "fallback": "no player table for a team", "latent": p.lat.to_dict(), "constants_id": p.c["constants_id"]})
        st = snap.state
        R = st.rem_reg_s
        e_h, d_h = team_effect(st, st.home_id, table)
        e_a, d_a = team_effect(st, st.away_id, table)
        persist = min(1.0, _horizon() / max(R, 1.0))
        shift = (e_h - e_a) * (R / 2400.0) * persist
        p = core.prepare(snap, extra_shift=shift)
        win, tie = AN.win_normal(st.margin, p.mean_m, math.sqrt(p.var_m), p.p_ot)
        trouble = AV.foul_trouble(st)
        filled = d_h["filled_slots"] + d_a["filled_slots"]
        flags = list(p.flags) + ([] if AV.beta_status().startswith("FITTED") else ["LINEUP_BETA_UNFITTED"]) + (["LINEUP_SLOTS_FILLED_WITH_ROTATION_AVERAGE"] if filled else []) + (["FOUL_TROUBLE_ON_COURT"] if any(trouble.values()) else []) + (["OVERTIME_GAUSSIAN"] if st.in_ot else [])
        return LiveForecast(self.id, self.version, STATUS_DEGRADED if (filled or not AV.beta_status().startswith("FITTED")) else STATUS_OK, p_home=win, margin_mean=st.margin + p.mean_m, margin_sd=math.sqrt(p.var_m),
                            total_mean=st.home + st.away + p.mean_t + tie * p.ot_total, total_sd=math.sqrt(p.var_t), p_ot=tie, flags=flags,
                            extra={"lineup_shift_pts": shift, "effect_pts40": {"home": e_h, "away": e_a}, "persistence": persist, "foul_trouble": trouble, "beta": AV.beta(), "beta_status": AV.beta_status(), "filled_slots": filled,
                                   "dq": list(st.dq), "diagnostics": {"home": d_h, "away": d_a}, "latent": p.lat.to_dict(), "constants_id": p.c["constants_id"]})
