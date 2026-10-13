"""Action Network scoreboard: public betting splits (ticket % / money %) and every book's line.

Splits become kind=public picks (side = majority of tickets, weight = ticket share, money share in note).
The consensus moneyline across books becomes one kind=market pick (de-vigged median probability).
"""
from __future__ import annotations

import statistics

from ..core import american_to_prob, devig, match_game, pick

SOURCE = "actionnet"
NAME = "Action Network (public splits + books)"
BOOKS = "15,30,68,69,71,75,76,79"
TEAM = {"WAS": "WSH", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "GSW": "GS", "NOP": "NO", "PHX": "PHX", "BKN": "BKN"}


def fetch(f, date, games):
    d = f.json(f"https://api.actionnetwork.com/web/v2/scoreboard/nba?bookIds={BOOKS}&date={date:%Y%m%d}&periods=event")
    out = []
    for ag in d.get("games", []):
        ab = {t["id"]: TEAM.get(t["abbr"], t["abbr"]) for t in ag["teams"]}
        g = match_game(games, ab.get(ag["away_team_id"]), ab.get(ag["home_team_id"]))
        if not g:
            continue
        url = "https://www.actionnetwork.com/nba/odds"
        mls = []
        for book, m in (ag.get("markets") or {}).items():
            ev = m.get("event", {})
            ml = {x["side"]: x for x in ev.get("moneyline", [])}
            if "home" in ml and "away" in ml:
                ph, pa = devig(american_to_prob(ml["home"]["odds"]), american_to_prob(ml["away"]["odds"]))
                if ph is not None:
                    mls.append(ph)
        if mls:
            ph = statistics.median(mls)
            out.append(pick(g, SOURCE, "market:books-median", "market", "moneyline", "home" if ph >= 0.5 else "away",
                            prob=max(ph, 1 - ph), note=f"{len(mls)} books", url=url))
        # splits: the first book carrying non-zero ticket %
        for book, m in (ag.get("markets") or {}).items():
            ev = m.get("event", {})
            got = False
            for typ, sides in (("moneyline", ("home", "away")), ("spread", ("home", "away")), ("total", ("over", "under"))):
                rows = {x["side"]: x for x in ev.get(typ, [])}
                if not all(s in rows for s in sides):
                    continue
                bi = {s: rows[s].get("bet_info") or {} for s in sides}   # absent until splits exist
                t = {s: (bi[s].get("tickets") or {}).get("percent") or 0 for s in sides}
                mo = {s: (bi[s].get("money") or {}).get("percent") or 0 for s in sides}
                if not sum(t.values()):
                    continue
                got = True
                s = max(sides, key=lambda k: t[k])
                line = rows[s].get("value") if typ != "moneyline" else None
                out.append(pick(g, SOURCE, "public", "public", typ, s, line=line, weight=t[s] / 100,
                                note=f"tickets {t[s]}% / money {mo[s]}%", url=url))
            if got:
                break
    return out
