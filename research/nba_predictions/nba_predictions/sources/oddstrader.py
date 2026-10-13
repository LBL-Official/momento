"""OddsTrader AI picks (kind=model, author "OddsTrader AI").

The HTML page https://www.oddstrader.com/nba/picks/ renders its grid client-side (server state has `picks: []`), but the
site advertises a markdown twin of the same grid (<link rel="alternate" type="text/markdown">):

    https://www.oddstrader.com/nba/picks.md      one GET, all upcoming games (~10 days), times in America/Los_Angeles

Per game: "## Away at Home", "**Predicted Score:** Detroit 4, New Jersey 2" (when present), the event URL (slug carries
both full team names and the game date) and a table  Market | Pick | EV | Cover Prob. | Bet Rating | Best Line | Sportsbook
with one row per (market, side). Games with no model output yet show a "-" row (the case for the preseason).

Mapping (one pick per market):
  moneyline  the side with the higher Cover Prob. (the model's winner); prob = that Cover Prob.; EV / stars in note
  spread     the row with the highest EV (the site's recommended side); line = the number in "Best Line", picked side's view
  total      the row with the highest EV; line = the number in "Best Line" (o6 (-107) -> 6)
  prob       = the row's Cover Prob. (the model's stated probability that the picked side covers / goes over)
Spread/total rows for the two sides are priced at different lines, so their probs are not complementary; each is for the
row's own line. Games whose slug date is not `date` (PT or ET calendar date of the tip) are dropped.
"""
from __future__ import annotations

import re
from zoneinfo import ZoneInfo

from ..core import ET, exhibition_aliases, match_game, pick
from .. import teams as T

SOURCE = "oddstrader"
NAME = "OddsTrader AI picks"
AUTHOR = "OddsTrader AI"
URL = "https://www.oddstrader.com/nba/picks.md"
PT = ZoneInfo("America/Los_Angeles")

_SLUG = re.compile(r"/matchups/(.+?)-vs-(.+)-(\d{4}-\d{2}-\d{2})-e\d+/")
_SCORE = re.compile(r"^\*\*Predicted Score:\*\*\s*(.+?)\s*$", re.M)
_EVURL = re.compile(r"\((https?://[^)\s]*/matchups/[^)\s]+)\)")
_NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _side(label: str, g, extra) -> str | None:
    team = T.resolve(label, extra)
    s = g.side_of(team)
    if s:
        return s
    norm = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())  # noqa: E731
    n = norm(label)
    hits = [sd for sd, nm in (("away", g.away_name), ("home", g.home_name)) if n and norm(nm).startswith(n)]
    return hits[0] if len(hits) == 1 else None


def _pct(s: str) -> float | None:
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*%", s)
    return float(m.group(1)) / 100 if m else None


def _rows(block: str) -> list[dict]:
    out = []
    for ln in block.splitlines():
        if not ln.startswith("|"):
            continue
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if len(c) < 7 or c[0] in ("Market", "-") or set(c[0]) <= set("-"):
            continue
        ev = _NUM.search(c[2].replace("%", ""))
        out.append({"market": c[0], "pick": c[1], "ev": float(ev.group(0)) if ev else None, "prob": _pct(c[3]),
                    "stars": c[4], "best": c[5], "book": c[6]})
    return out


def _mkt(name: str) -> str | None:
    n = name.lower()
    if "money" in n:
        return "moneyline"
    if "total" in n:
        return "total"
    if "spread" in n or "line" in n:          # "Spread" / "Point Spread" (NBA); "Puck Line" / "Run Line" elsewhere
        return "spread"
    return None


def fetch(f, date, games):
    if not games:
        return []
    try:
        md = f.get(URL)
    except Exception:
        return []
    extra = exhibition_aliases(games)
    out = []
    for block in re.split(r"(?m)^## ", md)[1:]:
        em = _EVURL.search(block)
        sm = _SLUG.search(em.group(1)) if em else None
        header = block.splitlines()[0]
        if sm:
            t_away, t_home, slug_date = sm.group(1).replace("-", " "), sm.group(2).replace("-", " "), sm.group(3)
        else:
            parts = header.split(" at ")
            if len(parts) != 2:
                continue
            t_away, t_home, slug_date = parts[0], parts[1], None
        g = match_game(games, T.resolve(t_away, extra), T.resolve(t_home, extra))
        if not g:
            continue
        if slug_date and slug_date not in (g.game_date, g.tip_dt().astimezone(PT).date().isoformat()):
            continue
        if not slug_date and g.game_date != date.isoformat():
            continue
        if g.game_date != date.isoformat():
            continue
        ps = _SCORE.search(block)
        ph = pa = None
        if ps:
            for part in ps.group(1).split(","):
                mm = re.match(r"^(.*?)\s+(\d+(?:\.\d+)?)$", part.strip())
                if mm:
                    sd = _side(mm.group(1), g, extra)
                    if sd == "home":
                        ph = float(mm.group(2))
                    elif sd == "away":
                        pa = float(mm.group(2))
        base = dict(proj_home=ph, proj_away=pa, url=URL)
        by: dict[str, list[dict]] = {}
        for r in _rows(block):
            mk = _mkt(r["market"])
            if mk:
                by.setdefault(mk, []).append(r)
        for mk, rows in by.items():
            if mk == "moneyline":
                rows = [r for r in rows if r["prob"] is not None and _side(r["pick"], g, extra)]
                if not rows:
                    continue
                r = max(rows, key=lambda x: (x["prob"], x["ev"] if x["ev"] is not None else -1e9))
                side, line = _side(r["pick"], g, extra), None
            elif mk == "total":
                rows = [r for r in rows if r["pick"].lower() in ("over", "under") and r["ev"] is not None]
                if not rows:
                    continue
                r = max(rows, key=lambda x: x["ev"])
                side = r["pick"].lower()
                n = re.match(r"^[ou]\s*(\d+(?:\.\d+)?)", r["best"].lower())
                line = float(n.group(1)) if n else None
                if line is None:
                    continue
            else:
                rows = [r for r in rows if r["ev"] is not None and _side(r["pick"], g, extra)]
                if not rows:
                    continue
                r = max(rows, key=lambda x: x["ev"])
                side = _side(r["pick"], g, extra)
                n = re.match(r"^([+-]\d+(?:\.\d+)?)", r["best"])
                line = float(n.group(1)) if n else None
                if line is None:
                    continue
            out.append(pick(g, SOURCE, AUTHOR, "model", mk, side, line=line, prob=r["prob"],
                            note=f"EV {r['ev']:+.1f}% {r['stars']} best {r['best']} @ {r['book']}"
                                 if r["ev"] is not None else f"{r['stars']} best {r['best']} @ {r['book']}",
                            **base))
    return out
