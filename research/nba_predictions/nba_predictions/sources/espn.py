"""ESPN pickcenter: the DraftKings line ESPN shows on the game page (kept after the final, so it is the close)."""
from __future__ import annotations

from ..core import american_to_prob, devig, pick

SOURCE = "espn"
NAME = "ESPN / DraftKings line"


def fetch(f, date, games):
    out = []
    for g in games:
        d = f.json(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={g.event_id}")
        url = f"https://www.espn.com/nba/game/_/gameId/{g.event_id}"
        pred = (d.get("predictor") or {})
        hp = pred.get("homeTeam", {}).get("gameProjection")
        if hp not in (None, ""):
            p = float(hp) / 100
            out.append(pick(g, SOURCE, "ESPN BPI", "model", "moneyline", "home" if p >= 0.5 else "away",
                            prob=max(p, 1 - p), url=url))
        for pc in (d.get("pickcenter") or [])[:1]:
            book = pc.get("provider", {}).get("name", "book")
            ho, ao = pc.get("homeTeamOdds", {}), pc.get("awayTeamOdds", {})
            ph, pa = devig(american_to_prob(ho.get("moneyLine")), american_to_prob(ao.get("moneyLine")))
            if ph is not None:
                out.append(pick(g, SOURCE, f"market:{book}", "market", "moneyline", "home" if ph >= pa else "away",
                                prob=max(ph, pa), note=f"ML {ao.get('moneyLine')}/{ho.get('moneyLine')}", url=url))
            # the spread / total are the reference line for grading picks that do not state their own
            sp, ou = pc.get("spread"), pc.get("overUnder")
            g.close = {"book": book,
                       "spread_home": None if sp in (None, "") else float(sp),
                       "total": None if ou in (None, "") else float(ou),
                       "ml_home": ho.get("moneyLine"), "ml_away": ao.get("moneyLine")}
    return out
