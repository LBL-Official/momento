"""Covers.com: (a) Covers contest consensus (public % of contest players on each side, ATS + O/U) and
(b) named Covers analysts' free expert picks.

(a) contests.covers.com /consensus/topconsensus (sides) and /topoverunderconsensus (totals), NBA overall.
    One row per upcoming game; no year in the date cell, so a row is kept only when its month/day equals the
    slate date. The contest has no consensus for preseason games (the matchup consensus page says
    "No Consensus data was available"), so preseason dates yield nothing here.
(b) www.covers.com/picks/nba: "Free NBA Expert Picks" cards (moneyline / spread / total) for today and the next
    few days, each with the analyst's name. Cards for other dates are dropped. Picks disappear from the page once
    the game is played, so a past date returns [] (nothing is back-filled).
"""
from __future__ import annotations

import html
import re

from .. import teams
from ..core import exhibition_aliases, match_game, pick

SOURCE = "covers"
NAME = "Covers (contest consensus + analysts)"

BASE = "https://contests.covers.com"
SIDES_URL = BASE + "/consensus/topconsensus/nba/overall"
TOTALS_URL = BASE + "/consensus/topoverunderconsensus/nba/overall"
PICKS_URL = "https://www.covers.com/picks/nba"

_LOCAL = {"bk": "BKN", "bkn": "BKN", "was": "WSH", "wsh": "WSH", "no": "NO", "nop": "NO", "sa": "SA", "ny": "NY",
          "gs": "GS", "uta": "UTAH", "pho": "PHX", "oklacity": "OKC"}
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def _team(text, extra):
    key = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    return _LOCAL.get(key) or teams.resolve(text, extra)


def _txt(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _same_day(text: str, date) -> bool:
    """'Wed. Oct 21 10:30 pm ET' / 'Tue, Oct 13 • 7:00 PM ET' -> month/day equals the slate date."""
    m = re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})\b", text.split("•")[0] if "•" in text else text)
    if not m:
        return False
    mon = MONTHS.get(m.group(1).lower()[:3])
    return mon == date.month and int(m.group(2)) == date.day


def _num(s):
    s = (s or "").strip().replace("PK", "0").replace("pk", "0")
    try:
        return float(s)
    except ValueError:
        return None


def _rows(page: str):
    for r in re.findall(r"<tr>(.*?)</tr>", page, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        if len(tds) < 5:
            continue
        names = re.findall(r'title="([^"]+)">\s*(\w+)\s*</a>', tds[0])
        if len(names) >= 2:
            yield names[:2], tds


def _split_br(td: str) -> list[str]:
    return [_txt(x) for x in re.split(r"<br\s*/?>", td) if _txt(x)]


def _consensus(f, date, games, extra):
    out = []
    # ---- sides (ATS)
    try:
        page = f.get(SIDES_URL)
    except Exception:
        page = ""
    for names, tds in _rows(page):
        if not _same_day(_txt(tds[1]), date):
            continue
        t1, t2 = (_team(n[0], extra) or _team(n[1], extra) for n in names)
        g = match_game(games, t1, t2)
        if not g:
            continue
        pcts = [int(x) for x in re.findall(r"(\d+)\s*%?", _txt(tds[2]))[:2]]
        lines = [_num(x) for x in _split_br(tds[3])]
        counts = [int(x) for x in re.findall(r"\d+", _txt(tds[4]))[:2]]
        if len(pcts) < 2 or len(lines) < 2:
            continue
        shares = [c / sum(counts) for c in counts] if len(counts) == 2 and sum(counts) else [p / 100 for p in pcts]
        if shares[0] == shares[1] or None in lines:
            continue
        i = 0 if shares[0] > shares[1] else 1
        team = (t1, t2)[i]
        out.append(pick(g, SOURCE, "covers-contest-consensus", "public", "spread", g.side_of(team),
                        line=lines[i], weight=round(shares[i], 4),
                        note=f"{counts[i]} of {sum(counts)} contest picks" if counts else None, url=SIDES_URL))
    # ---- totals
    try:
        page = f.get(TOTALS_URL)
    except Exception:
        page = ""
    for names, tds in _rows(page):
        if not _same_day(_txt(tds[1]), date):
            continue
        t1, t2 = (_team(n[0], extra) or _team(n[1], extra) for n in names)
        g = match_game(games, t1, t2)
        if not g:
            continue
        spans = re.findall(r"(\d+)\s*%\s*(Over|Under)", _txt(tds[2]), re.I)
        total = _num(_txt(tds[3]))
        counts = [int(x) for x in re.findall(r"\d+", _txt(tds[4]))[:2]]
        if len(spans) < 2 or total is None:
            continue
        sh = {lab.lower(): int(p) / 100 for p, lab in spans}
        if len(counts) == 2 and sum(counts):
            sh = {lab.lower(): c / sum(counts) for (_, lab), c in zip(spans, counts)}
        if sh.get("over") == sh.get("under"):
            continue
        side = "over" if sh["over"] > sh["under"] else "under"
        out.append(pick(g, SOURCE, "covers-contest-consensus", "public", "total", side, line=total,
                        weight=round(sh[side], 4), note=f"{sum(counts)} contest picks" if counts else None,
                        url=TOTALS_URL))
    return out


# ---------------------------------------------------------------- analyst picks

def _experts(f, date, games, extra):
    try:
        page = f.get(PICKS_URL)
    except Exception:
        return []
    out, seen = [], set()
    for c in re.split(r'(?=<div id="[0-9a-f-]{36}" data-pick )', page)[1:]:
        c = c.split("Latest headlines")[0]
        m = re.match(r'<div id="[^"]+" data-pick data-pick-teams="([^"]*)" data-pick-types="([^"]*)"', c)
        if not m:
            continue
        ptype = m.group(2).lower()
        clean = re.sub(r"<style.*?</style>|<svg.*?</svg>|<img[^>]*>|<script.*?</script>", "", c, flags=re.S)
        lines = [x.strip() for x in html.unescape(re.sub(r"<[^>]+>", "\n", clean)).split("\n") if x.strip()]
        a = re.search(r'href="https://www\.covers\.com/writers/[^"]*"[^>]*>([^<]+)</a>', c)
        tm_ = re.search(r'"text":"([A-Za-z.]{2,4}) vs ([A-Za-z.]{2,4}), ([^"]*?\u2022[^"]*)"', c)
        gm = tm_.groups() if tm_ else None
        if not a or not gm or not _same_day(gm[2], date):
            continue
        g = match_game(games, _team(gm[0], extra), _team(gm[1], extra))
        label = next((x for x in lines[1:4] if re.search(r"\w", x) and x.lower() not in ("moneyline", "spread", "total")), "")
        author = a.group(1).strip()
        url = PICKS_URL
        if not g:
            continue
        if "money" in ptype:
            t = _team(re.split(r"[\s(]", label.strip())[0], extra)
            pm = re.search(r"\((\d+(?:\.\d+)?)%\)", label)
            if not t or not g.side_of(t):
                continue
            kw = dict(market="moneyline", side=g.side_of(t), prob=float(pm.group(1)) / 100 if pm else None,
                      note="stated pick probability %s%%" % pm.group(1) if pm else None)
        elif "spread" in ptype:
            sm = re.match(r"(.+?)\s+([+-]\d+(?:\.\d+)?|PK)\b\s*(\([+-]?\d+\))?", label)
            t = sm and _team(sm.group(1), extra)
            if not t or not g.side_of(t):
                continue
            kw = dict(market="spread", side=g.side_of(t), line=_num(sm.group(2)),
                      note=f"price {sm.group(3).strip('()')}" if sm.group(3) else None)
        elif "total" in ptype or "over" in ptype:
            tm = re.match(r"(?:(Over|Under)|([ou]))\s*(\d+(?:\.\d+)?)", label, re.I)
            if not tm:
                continue
            side = "over" if (tm.group(1) or tm.group(2)).lower().startswith("o") else "under"
            kw = dict(market="total", side=side, line=_num(tm.group(3)))
        else:
            continue
        key = (g.event_id, author, kw["market"])
        if key in seen:
            continue
        seen.add(key)
        out.append(pick(g, SOURCE, author, "expert", kw.pop("market"), kw.pop("side"), url=url, **kw))
    return out


def fetch(f, date, games):
    extra = exhibition_aliases(games)
    return _consensus(f, date, games, extra) + _experts(f, date, games, extra)
