"""Complete a pregame contract an M did not fully supply, from point-in-time TEAM-LEVEL inputs, recording every derivation (never zero-filled).

  margin_mu  missing -> MARGIN_SD_COND (14.8) x Phi^-1(p_home) (normal link; sd = DEV league margin sd), margin_sd = that sd     [MARGIN_FROM_P_HOME]
  total_mu   missing -> league mean total + shrunk deviations of both teams' prior game totals (k = 8 games, PROVISIONAL)  [TOTAL_FROM_TEAM_FORM]
  pace       missing -> league possessions per team + shrunk deviations of both teams' prior possession counts               [PACE_FROM_TEAM_FORM]
  *_sd       missing -> DEV league sd                                                                                          [SD_LEAGUE]
Team form = completed 2026-27 games strictly before the game's ET date (STRYKE-NCAAB `games` + `team_game`), read-only, memory-capped.
"""
from __future__ import annotations
from statistics import NormalDist
from . import core

K_SHRINK = 8.0
MARGIN_SD_COND = 14.8      # conditional pregame margin sd: what M1 reports on real games (14.6-14.9, 2026-12-03 probe). The DEV league margin sd (22) is unconditional and far too wide. PROVISIONAL


def team_form(db, before_date_et: str, teams, season: str = "2026-27", mem: str = "512MB") -> dict:
    import duckdb
    con = duckdb.connect(str(db), read_only=True)
    try:
        con.execute(f"PRAGMA memory_limit='{mem}'")
        rows = con.execute(
            "SELECT t.team_id, count(*), avg(g.home_score + g.away_score), avg(t.fga - t.oreb + t.tov + 0.44 * t.fta) FROM team_game t JOIN games g USING (game_id) "
            "WHERE t.season = ? AND g.completed AND g.date_et < CAST(? AS DATE) AND t.team_id IN (SELECT UNNEST(?::VARCHAR[])) AND t.fga IS NOT NULL GROUP BY 1",
            [season, before_date_et, [str(t) for t in teams]]).fetchall()
    finally:
        con.close()
    return {str(t): (int(n), float(tot), float(poss)) for t, n, tot, poss in rows}


def complete(contract, form: dict, home: str, away: str):
    """Fill the missing fields of `contract` in place; returns the list of derivation labels (also stored in contract.provenance['derived'])."""
    c = core.constants()
    nd = NormalDist()
    d = []
    if contract.margin_mu is None:
        if contract.p_home is None:
            return d
        p = min(max(contract.p_home, 0.01), 0.99)
        contract.margin_mu = MARGIN_SD_COND * nd.inv_cdf(p)
        d.append("MARGIN_FROM_P_HOME")
    if contract.margin_sd is None:
        contract.margin_sd, _ = MARGIN_SD_COND, d.append("SD_COND")
    L_tot, L_poss = c["league_total_mean"], c["pace_per_40"]

    def dev(idx, L):
        s = 0.0
        for t in (home, away):
            n, *v = form.get(str(t), (0, L_tot, L_poss))
            s += (v[idx] - L) * n / (n + K_SHRINK)
        return s, {str(t): form.get(str(t), (0,))[0] for t in (home, away)}
    if contract.total_mu is None:
        s, ns = dev(0, L_tot)
        contract.total_mu, _ = L_tot + s, d.append("TOTAL_FROM_TEAM_FORM")
        contract.provenance["form_n"] = ns
    if contract.total_sd is None:
        contract.total_sd, _ = c["league_total_sd"], d.append("SD_LEAGUE")
    if contract.pace is None:
        s, ns = dev(1, L_poss)
        contract.pace, _ = L_poss + s, d.append("PACE_FROM_TEAM_FORM")
        contract.provenance.setdefault("form_n", ns)
    if d:
        contract.provenance["derived"] = sorted(set(d))
        contract.provenance["derivation_params"] = {"k_shrink": K_SHRINK, "league": {"total": L_tot, "poss": L_poss, "margin_sd": MARGIN_SD_COND}, "status": "PROVISIONAL"}
    return d
