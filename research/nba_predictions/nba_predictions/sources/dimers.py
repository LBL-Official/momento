"""Dimers NBA model (https://www.dimers.com/bet-hub/nba/schedule; Angular app backed by levy-edge.statsinsider.com.au).

Two public JSON GETs per run (the same calls the page makes):
  /round/options?Sport=NBA                       -> list of (Round_Date [ET date], Round_Number, Year)
  /round/matches?Sport=NBA&Round=<n>&Season=<y>  -> one object per game of that date

Per game (kind=model, author "Dimers model"):
  moneyline  side = higher PreData.PythagHome/PythagAway (the model win probability), prob = that value,
             proj_home/proj_away = PreData.PredHomeScore/PredAwayScore
  spread     side = higher aggregatedBettingInfo.HomeLineWinPct/AwayLineWinPct (model cover probability at the
             consensus line HomeLine); line is the picked side's view, prob = that cover probability
  total      side = higher OverWinPct/UnderWinPct at TotalLine, prob = that probability
The spread / total rows are the model's stated lean (it publishes both sides' probabilities), not a "best bet"
(best bets are edge-vs-book and are not recorded here). The consensus line is whatever the page shows at fetch
time. PreData.LastUpdated is usually within minutes of tip, so run the capture well before tip.
When the date has no round (preseason, off days) the site has no model output -> [].
"""
from __future__ import annotations

import datetime as dt

from .. import teams
from ..core import exhibition_aliases, match_game, pick

SOURCE = "dimers"
NAME = "Dimers model"
AUTHOR = "Dimers model"
API = "https://levy-edge.statsinsider.com.au"
BOOKS = "fanduel,betmgm,william_hill,draftkings,bet_365,bet_rivers_in,fanatics,espnbet,thescore,hard_rock,kalshi,novig,polymarket"
PAGE = "https://www.dimers.com/bet-hub/nba/schedule"
HDR = {"Origin": "https://www.dimers.com", "Referer": "https://www.dimers.com/"}


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def fetch(f, date, games):
    if not games:
        return []
    opts = f.json(f"{API}/round/options?Sport=NBA", HDR)
    rounds = [o for o in opts if o.get("Round_Date") == date.isoformat()]
    if not rounds:
        return []
    r = max(rounds, key=lambda o: o.get("Year", 0))
    matches = f.json(f"{API}/round/matches?Sport=NBA&Round={r['Round_Number']}&Season={r['Year']}"
                     f"&strip=true&best_bets=true&bookmakers={BOOKS}", HDR)
    if not isinstance(matches, list):
        return []
    alias = exhibition_aliases(games)
    out, seen = [], set()
    for m in matches:
        md, pre, abi = m.get("MatchData") or {}, m.get("PreData") or {}, m.get("aggregatedBettingInfo") or {}
        h = teams.resolve((md.get("HomeTeam") or {}).get("Abv"), alias)
        a = teams.resolve((md.get("AwayTeam") or {}).get("Abv"), alias)
        g = match_game(games, h, a)
        if not g or {g.home, g.away} != {h, a} or g.event_id in seen:
            continue
        try:  # the match's own start time (ET date) must be the requested date
            start = dt.datetime.fromisoformat(str(md.get("Date")).replace("Z", "+00:00"))
            if start.tzinfo is None:
                start = start.replace(tzinfo=dt.timezone.utc)
            if abs((start - g.tip_dt()).total_seconds()) > 6 * 3600:
                continue
        except ValueError:
            continue
        seen.add(g.event_id)
        ph, pa = _num(pre.get("PythagHome")), _num(pre.get("PythagAway"))
        sh, sa = _num(pre.get("PredHomeScore")), _num(pre.get("PredAwayScore"))
        proj = dict(proj_home=None if sh is None else round(sh, 1), proj_away=None if sa is None else round(sa, 1))
        if ph is not None and pa is not None and ph != pa:
            side = "home" if ph > pa else "away"
            out.append(pick(g, SOURCE, AUTHOR, "model", "moneyline", side, prob=max(ph, pa), url=PAGE,
                            note=f"PredMargin {pre.get('PredMargin'):.1f}" if _num(pre.get("PredMargin")) is not None else None,
                            **proj))
        hl, hp, ap = _num(abi.get("HomeLine")), _num(abi.get("HomeLineWinPct")), _num(abi.get("AwayLineWinPct"))
        if hl is not None and hp is not None and ap is not None and hp != ap:
            side = "home" if hp > ap else "away"
            out.append(pick(g, SOURCE, AUTHOR, "model", "spread", side, line=hl if side == "home" else -hl,
                            prob=max(hp, ap), url=PAGE, note="model cover prob at consensus line", **proj))
        tl, op, up = _num(abi.get("TotalLine")), _num(abi.get("OverWinPct")), _num(abi.get("UnderWinPct"))
        if tl is not None and op is not None and up is not None and op != up:
            out.append(pick(g, SOURCE, AUTHOR, "model", "total", "over" if op > up else "under", line=tl,
                            prob=max(op, up), url=PAGE, note=f"PredTotal {pre.get('PredTotal'):.1f}"
                            if _num(pre.get("PredTotal")) is not None else None, **proj))
    return out
