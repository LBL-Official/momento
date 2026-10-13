"""Shared helpers for the article sites: page metadata, game matching, the pick-sentence parser, the article record.

An article record (one per article per game it is about; appended to DATA/articles.jsonl):

    site          site id ("covers", "si", ...); article picks use source = f"{site}.art"
    url           canonical article URL
    title         headline
    author        byline ("" when the page names none -> its picks are skipped, an anonymous pick has no record)
    published     ISO time the page states (datePublished), or None
    modified      ISO time (dateModified), or None
    event_id      the slate game it is about (plus game_date / away / home)
    excerpt       the page's own meta description, cut to EXCERPT_MAX chars (never the body text)
    picks         the pick records parsed from it (core.pick, kind=expert), also written to picks.jsonl
    pick_lines    the raw sentences the picks were parsed from (<= 200 chars each), for audit
    captured_at   when this run saw it

Never bypass a paywall, login or bot wall: a 401/403/429 or a challenge page is recorded as blocked and skipped.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import json
import re

from .. import teams
from ..core import Game, exhibition_aliases, match_game, now_utc, pick

EXCERPT_MAX = 280
_LD = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)
_META = re.compile(r'<meta\s+([^>]+)>', re.I)
_ATTR = re.compile(r'([a-zA-Z:_-]+)\s*=\s*("([^"]*)"|\'([^\']*)\')')
BLOCK_MARKERS = ("cf-challenge", "challenge-platform", "Just a moment...", "Attention Required!", "px-captcha",
                 "Access Denied", "subscribe to continue", "datadome")


def text(s: str) -> str:
    """HTML -> plain text, whitespace collapsed (scripts / styles dropped)."""
    s = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", s, flags=re.I)
    s = _html.unescape(re.sub(r"<[^>]+>", " ", s))
    return "\n".join(" ".join(x.split()) for x in s.split("\n") if x.strip())


def blocked(page: str) -> bool:
    head = page[:6000]
    return any(m in head for m in BLOCK_MARKERS)


def _ld_items(page: str):
    for raw in _LD.findall(page):
        try:
            d = json.loads(raw.strip())
        except ValueError:
            continue
        stack = [d]
        while stack:
            x = stack.pop(0)   # document order: the page's own Article comes before related ones
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                if "@graph" in x:
                    stack.extend(x["@graph"] if isinstance(x["@graph"], list) else [x["@graph"]])
                yield x


def _names(a) -> list[str]:
    if isinstance(a, str):
        return [a]
    if isinstance(a, dict):
        if not a.get("name") and isinstance(a.get("mainEntity"), (dict, list)):
            return _names(a["mainEntity"])      # author as ProfilePage -> mainEntity Person (covers.com)
        return [a.get("name", "")] if a.get("name") else []
    if isinstance(a, list):
        return [n for x in a for n in _names(x)]
    return []


def meta(page: str) -> dict:
    """title / author / published / modified / description from JSON-LD (NewsArticle, Article, BlogPosting...)
    with <meta> (og:, article:, author, parsely) fallbacks."""
    out = {"title": None, "author": None, "published": None, "modified": None, "description": None}
    by_strong: set[str] = set()   # fields set by an Article item: a later Article item (related-article
    for it in _ld_items(page):    # JSON-LD blocks, e.g. si.com) does not overwrite them
        t = it.get("@type")
        t = " ".join(t) if isinstance(t, list) else str(t or "")
        if not re.search(r"Article|BlogPosting|Report|WebPage", t):
            continue
        strong = bool(re.search(r"Article|BlogPosting|Report", t))

        def put(k, v):
            if v and k not in by_strong and (strong or not out[k]):
                out[k] = v
                if strong:
                    by_strong.add(k)
        put("title", it.get("headline"))
        au = [n for n in _names(it.get("author")) if n and n.strip().lower() != "unknown"]
        put("author", " & ".join(dict.fromkeys(au)) if au else None)
        for k, f in (("published", "datePublished"), ("modified", "dateModified"), ("description", "description")):
            put(k, it.get(f))
    m = {}
    for attrs in _META.findall(page):
        a = {k.lower(): (v1 if v1 is not None and v0.startswith('"') else v2) for k, v0, v1, v2 in _ATTR.findall(attrs)}
        key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
        if key and a.get("content") is not None:
            m.setdefault(key, a["content"])
    out["title"] = out["title"] or m.get("og:title") or m.get("twitter:title") or _title(page)
    out["author"] = out["author"] or m.get("author") or m.get("parsely-author") or m.get("article:author") \
        or m.get("sailthru.author")
    if out["author"] and out["author"].startswith("http"):
        out["author"] = None
    out["published"] = out["published"] or m.get("article:published_time") or m.get("parsely-pub-date") \
        or m.get("datepublished") or m.get("sailthru.date")
    out["modified"] = out["modified"] or m.get("article:modified_time")
    out["description"] = out["description"] or m.get("description") or m.get("og:description")
    for k in out:
        if isinstance(out[k], str):
            out[k] = " ".join(_html.unescape(out[k]).split()) or None
    return out


def _title(page: str):
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    return m.group(1) if m else None


def excerpt(s: str | None) -> str | None:
    if not s:
        return None
    s = " ".join(s.split())
    return s if len(s) <= EXCERPT_MAX else s[:EXCERPT_MAX - 1].rsplit(" ", 1)[0] + "…"


def parse_time(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    for f in (dt.datetime.fromisoformat,):
        try:
            d = f(s)
            return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------- game matching

def teams_in(s: str, games: list[Game], cased: bool = False) -> list[str]:
    """Canonical abbrs of slate teams named in s (nickname, city+nickname, or full name), in order of appearance.

    Non-NBA exhibition opponents (London Lions ...) match on their full name and nickname. cased=True counts a
    mention only when it is capitalised in s, so "Miami's heat check" or "pure magic" is not a team."""
    low = s.lower()
    hits = []
    for g in games:
        for ab, name in ((g.away, g.away_name), (g.home, g.home_name)):
            words = {name.lower(), teams.nickname(ab).lower()}
            if ab in teams.TEAMS:
                city, nick, al = teams.TEAMS[ab]
                words |= {f"{city} {nick}".lower(), *(x.lower() for x in al if len(x) > 3)}
            else:
                words |= {name.split()[-1].lower()}
            for w in words:
                for m in re.finditer(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low):
                    if cased and not (s[m.start()].isupper() or s[m.start()].isdigit()):   # "76ers" counts as capitalised
                        continue
                    hits.append((m.start(), ab))
    hits.sort()
    out = []
    for _, ab in hits:
        if ab not in out:
            out.append(ab)
    return out


def game_for(s: str, games: list[Game]) -> Game | None:
    """The slate game whose two teams are both named in s (title / URL slug). None when ambiguous or absent."""
    s = s.replace("-", " ").replace("_", " ")
    named = set(teams_in(s, games))
    cands = [g for g in games if g.away in named and g.home in named]
    return cands[0] if len(cands) == 1 else None


# ---------------------------------------------------------------- pick parsing

# a "pick sentence": the label an article puts in front of its bet
PICK_LABEL = re.compile(
    r"(?:\b(?:best\s+bets?|our\s+pick|the\s+pick|my\s+pick|pick|prediction|bet|play|lean|wager|selection|"
    r"recommended\s+bet|best\s+bet|free\s+pick|expert\s+pick|top\s+pick|spread\s+pick|total\s+pick|"
    r"final\s+score|projected\s+score|score\s+prediction|predicted\s+score|"
    r"over/under\s+pick|moneyline\s+pick|ats\s+pick)s?(?:\s*:|\s+-\s|\s*[–—]|\s+is\b))",
    re.I)
_NUM = r"([+-]\s?\d{1,2}(?:\.5|\.0)?)"   # a spread is always signed ("+3", "-4.5"); "3-point", "7-1" are not
_TOTAL_RE = re.compile(r"\b(over|under|o|u)\s*(\d{3}(?:\.5|\.0)?)\b", re.I)
_PK = re.compile(r"\b(pk|pick'?em|pick 'em)\b", re.I)
_ML = re.compile(r"\b(moneyline|money line|ml|to win|outright|straight up)\b", re.I)
_PRICE = re.compile(r"\(\s*([+-]\d{3,4})\s*\)")


def pick_sentences(body: str) -> list[str]:
    """Sentences / lines that carry a pick label; cut at 200 chars."""
    out = []
    # not after "L.A." / "N.Y." / "vs." / "St." / "Jr.": those end no sentence
    for ln in re.split(r"(?<![A-Z]\.[A-Z]\.)(?<!\bvs\.)(?<!\bSt\.)(?<!\bJr\.)(?<!\bMt\.)(?<=[.!?])\s+|\n", body):
        if PICK_LABEL.search(ln):
            m = PICK_LABEL.search(ln)
            frag = ln[m.start():][:200].strip()
            if frag and frag not in out:
                out.append(frag)
    return out


def parse_pick(sentence: str, g: Game) -> dict | None:
    """One sentence -> {'market','side','line'} for game g, or None. Only the text after the label is read.

    "Pick: Celtics -4.5" -> spread home/away -4.5 · "Best bet: Over 229.5" / "o229.5" -> total
    "Prediction: Magic ML (+102)" / "Magic to win" -> moneyline · "Lakers +3" -> spread +3 · "Knicks PK" -> spread 0
    A sentence naming both teams' bets, props (points/rebounds/assists/1H/1Q) or no team/total is skipped.
    """
    m = PICK_LABEL.search(sentence)
    s = sentence[m.end():] if m else sentence
    s = s.split("|")[0]
    if re.search(r"\b(points|rebounds|assists|threes|1st half|first half|1h|1q|first quarter|quarter|prop|"
                 r"parlay|sgp|same game|player|team total|team totals|tt)\b", s, re.I):
        return None
    head = s[:90]
    t = _TOTAL_RE.search(head)
    if t and float(t.group(2)) < 150:     # a game total is ~200-250; a lower number is a team total or a prop
        return None
    named = teams_in(head, [g], cased=True)
    if t and not named:
        side = "over" if t.group(1).lower() in ("over", "o") else "under"
        return {"market": "total", "side": side, "line": float(t.group(2))}
    sc = parse_score(head, g)       # "Knicks 112, Raptors 105" / "Knicks 112-105": a final-score prediction
    if sc or len(named) != 1:
        return sc
    side = g.side_of(named[0])
    after = head[_after_team(head, g, named[0]):]
    if t and t.start() < 30 and _TOTAL_RE.search(after[:20]):
        side_t = "over" if t.group(1).lower() in ("over", "o") else "under"
        return {"market": "total", "side": side_t, "line": float(t.group(2))}
    if _PK.match(after.strip()):
        return {"market": "spread", "side": side, "line": 0.0}
    n = re.match(r"\s*\(?\s*" + _NUM + r"(?![\d.]|-|\s*-?\s*(?:st|nd|rd|th|point|pt)s?\b)", after)
    if n:
        v = float(n.group(1).replace(" ", ""))
        if abs(v) < 40 and not re.match(r"\s*\(?\s*[+-]\d{3}", after):
            return {"market": "spread", "side": side, "line": v}
    if _ML.search(after[:25]) or re.match(r"\s*\(?\s*[+-]\d{3,4}\b", after):
        return {"market": "moneyline", "side": side, "line": None}
    return None


def _mentions(s: str, g: Game) -> list[tuple[int, int, str]]:
    """(start, end, abbr) of each capitalised mention of g's two teams in s, in order."""
    out = []
    for ab, name in ((g.away, g.away_name), (g.home, g.home_name)):
        words = {name, teams.nickname(ab)}
        if ab in teams.TEAMS:
            city, nick, al = teams.TEAMS[ab]
            words |= {f"{city} {nick}", *(x for x in al if len(x) > 3)}
        else:
            words |= {name.split()[-1]}
        for w in words:
            for m in re.finditer(r"(?<![A-Za-z])" + re.escape(w) + r"(?![a-z])", s, re.I):
                if s[m.start()].isupper() or s[m.start()].isdigit():   # "76ers 130, Heat 124"
                    out.append((m.start(), m.end(), ab))
    out.sort()
    keep = []                          # drop a mention inside a longer one ("Knicks" in "New York Knicks")
    for m in out:
        if keep and m[0] < keep[-1][1]:
            if m[1] > keep[-1][1]:
                keep[-1] = m
            continue
        keep.append(m)
    return keep


_SCORE = r"\s*\(?\s*(\d{2,3})(?!\.\d|\d|\s*-?\s*(?:st|nd|rd|th|pt|point|ats))"


def parse_score(head: str, g: Game) -> dict | None:
    """A final-score prediction -> a moneyline pick on the projected winner, with the projected score.

    "Knicks 112, Raptors 105" · "Raptors 105 - Knicks 112" · "Knicks 112-105" (the first number is that team's).
    Scores must look like basketball scores (70-170); a tie or anything else -> None."""
    ms = _mentions(head, g)
    sc = {}
    for i, (a, b, ab) in enumerate(ms):
        m = re.match(_SCORE + r"(?:\s*[-–]\s*(\d{2,3})\b)?", head[b:])
        if not m:
            continue
        x = int(m.group(1))
        if not 70 <= x <= 170:
            continue
        sc.setdefault(ab, x)
        if m.group(2) and 70 <= int(m.group(2)) <= 170 and len(sc) == 1:
            other = g.home if ab == g.away else g.away
            sc.setdefault(other, int(m.group(2)))
    if len(sc) != 2 or sc[g.home] == sc[g.away]:
        return None
    side = "home" if sc[g.home] > sc[g.away] else "away"
    return {"market": "moneyline", "side": side, "line": None, "proj_home": sc[g.home], "proj_away": sc[g.away]}


def _after_team(s: str, g: Game, ab: str) -> int:
    low = s.lower()
    best = None
    names = {teams.nickname(ab).lower(), (g.home_name if ab == g.home else g.away_name).lower()}
    if ab in teams.TEAMS:
        city, nick, al = teams.TEAMS[ab]
        names |= {f"{city} {nick}".lower(), *(x.lower() for x in al if len(x) > 3)}
    for w in names:
        for mm in re.finditer(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low):
            if best is None or mm.end() > best:
                best = mm.end()
                break
    return best or 0


def picks_from(body: str, g: Game, site: str, author: str | None, url: str,
               captured: dt.datetime | None = None, note: str | None = None, max_per_market: int = 1):
    """Parse the pick sentences of an article body into core.pick records (source = f"{site}.art", kind=expert).

    One pick per market (the first one stated: articles repeat their pick in a recap). Nothing without an author.
    Returns (picks, sentences_used)."""
    if not author:
        return [], []
    out, used, seen = [], [], {}
    for sent in pick_sentences(body):
        p = parse_pick(sent, g)
        if not p:
            continue
        if seen.get(p["market"], 0) >= max_per_market:
            continue
        seen[p["market"]] = seen.get(p["market"], 0) + 1
        out.append(pick(g, f"{site}.art", author, "expert", p["market"], p["side"], line=p["line"],
                        proj_home=p.get("proj_home"), proj_away=p.get("proj_away"),
                        note=(note or "article") + (f"; projected {g.away} {p['proj_away']}-{p['proj_home']} {g.home}"
                                                    if p.get("proj_home") else ""), url=url, captured=captured))
        used.append(sent)
    return out, used


def _utc_iso(x: str | None) -> str | None:
    """A page time as ISO UTC (sites mix Z, +00:00, -05:00 and zone-less), so the times sort and display alike.
    Zone-less times are taken as UTC (parse_time); an unparseable string is kept as given."""
    d = parse_time(x)
    return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds") if d else x


def article(g: Game, site: str, url: str, md: dict, picks: list[dict], pick_lines: list[str],
            captured: dt.datetime | None = None) -> dict:
    return {
        "site": site, "url": url, "title": md.get("title"), "author": md.get("author") or "",
        "published": _utc_iso(md.get("published")), "modified": _utc_iso(md.get("modified")),
        "event_id": g.event_id, "game_date": g.game_date, "away": g.away, "home": g.home, "tip": g.tip,
        "excerpt": excerpt(md.get("description")),
        "picks": picks, "pick_lines": [x[:200] for x in pick_lines],
        "captured_at": (captured or now_utc()).isoformat(timespec="seconds"),
    }


def analyse(f, g: Game, site: str, url: str, page: str | None = None, note: str | None = None) -> dict | None:
    """Fetch (unless given) one article page about game g, read its metadata and picks. None when blocked."""
    page = page if page is not None else f.get(url)
    if blocked(page):
        return None
    md = meta(page)
    if paywalled(page):   # the page declares its body not free: metadata + excerpt only, the body is not read
        return article(g, site, url, md, [], [])
    body = text(page)
    ps, used = picks_from(body, g, site, md.get("author"), url, note=note)
    return article(g, site, url, md, ps, used)


# ---------------------------------------------------------------- structured pick boxes (added for fanduel / dimers / bettingpros)

_ODDS_PAREN = re.compile(r"\(\s*[+-]?\d{3,5}\s*\)")
_TOTAL_POINTS = re.compile(r"\b((?:over|under)\s*\d{3}(?:\.\d)?)\s*(?:total\s+)?points?\b", re.I)


def bet_pick(bet: str, g: Game) -> dict | None:
    """One bet as a pick box states it ("Nets Moneyline (+120)", "Under 222.5 Points (-115)", "Knicks -2.5 (-112)",
    "Cavaliers to win", "Over 226.5") -> parse_pick's {'market','side','line'} for game g, or None.
    Odds in parentheses are dropped; "Over/Under N Points" is read as a game total; team totals are skipped."""
    s = _ODDS_PAREN.sub(" ", bet or "")
    if re.search(r"\bteam total\b|\balt(ernate)?\b", s, re.I):
        return None
    s = _TOTAL_POINTS.sub(r"\1", s)
    return parse_pick("Pick: " + " ".join(s.split()), g)


def split_bets(s: str) -> list[str]:
    """ "Bulls -2.5 (-115), Over 239.5 Points (-110) & Cameron Boozer 20+ Points" -> the single bets."""
    return [x.strip() for x in re.split(r"\s*(?:,|&|;|\band\b)\s*", s or "") if x.strip()]


_HEAD_SEP = re.compile(r"\b(?:vs\.?|versus|at)\b|@", re.I)


def game_sections(body: str, games: list[Game], max_heading: int = 160) -> list[tuple[Game, str, list[str]]]:
    """Split a multi-game article body (common.text output) at its game headings ("Brooklyn Nets (+120) at
    Washington Wizards (-142) | O/U 222.5", "New York Knicks at Atlanta Hawks -- Hawks +2.5", "Cavaliers vs. Magic").
    A heading is a short line naming both teams of one slate game with vs / at / @ and not ending in a full stop.
    Returns [(game, heading, lines until the next heading)]."""
    out: list[tuple[Game, str, list[str]]] = []
    cur = None
    for ln in body.split("\n"):
        ln = ln.strip()
        g = None
        if ln and len(ln) <= max_heading and not ln.endswith(".") and _HEAD_SEP.search(ln):
            g = game_for(ln, games)
        if g:
            cur = (g, ln, [])
            out.append(cur)
        elif cur and ln:
            cur[2].append(ln)
    return out


# ---------------------------------------------------------------- listings / dates / paywall (added for actionnet / cbs / si / yahoo)

_URL = re.compile(r"<(url|item)>(.*?)</\1>", re.S | re.I)


def _tag(block: str, name: str) -> str | None:
    m = re.search(r"<" + name + r"[^>]*>(.*?)</" + name + ">", block, re.S | re.I)
    if not m:
        return None
    v = m.group(1).strip()
    if v.startswith("<![CDATA["):
        v = v[9:].rsplit("]]>", 1)[0]
    return " ".join(_html.unescape(_html.unescape(v)).split()) or None


def listing(xml: str) -> list[dict]:
    """A sitemap / news sitemap / RSS feed -> [{url, title, published, keywords, source}] (missing -> None).
    published = news:publication_date, else pubDate (RFC 822, converted to ISO), else lastmod."""
    out = []
    for _, b in _URL.findall(xml):
        url = _tag(b, "loc") or _tag(b, "link")
        if not url:
            continue
        pub = _tag(b, "news:publication_date") or _tag(b, "pubDate") or _tag(b, "lastmod")
        if pub and not re.match(r"\d{4}-", pub):
            try:
                from email.utils import parsedate_to_datetime
                pub = parsedate_to_datetime(pub).isoformat()
            except (TypeError, ValueError):
                pub = None
        out.append({"url": url, "title": _tag(b, "news:title") or _tag(b, "title"), "published": pub,
                    "keywords": _tag(b, "news:keywords"), "source": _tag(b, "source")})
    return out


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]
_MON = {m: i + 1 for i, m in enumerate(_MONTHS)} | {m[:3]: i + 1 for i, m in enumerate(_MONTHS)} | {"sept": 9}
_DATE_RE = re.compile(r"(?<![a-z])(" + "|".join(sorted(_MON, key=len, reverse=True)) +
                      r")\.?[\s-]+(\d{1,2})(?:st|nd|rd|th)?(?![\d])", re.I)
_ISO_RE = re.compile(r"(?<!\d)(20\d\d)-(\d\d)-(\d\d)(?!\d)")


def date_in(s: str, date: dt.date) -> bool | None:
    """True when s (a URL slug or headline) names `date` ("october-13", "Oct. 13", "Jan 5th", "2026-10-13"),
    False when it names only other calendar days, None when it names no date."""
    seen = set()
    for m in _DATE_RE.finditer(s or ""):
        d = int(m.group(2))
        if 1 <= d <= 31:
            seen.add((_MON[m.group(1).lower()], d))
    for m in _ISO_RE.finditer(s or ""):
        seen.add((int(m.group(2)), int(m.group(3))))
    if not seen:
        return None
    return (date.month, date.day) in seen


def pregame(published: str | None, g: Game, hours: float = 72) -> bool:
    """Published before tip and no more than `hours` before it (for listings whose slugs carry no date)."""
    p = parse_time(published)
    return bool(p) and g.tip_dt() - dt.timedelta(hours=hours) <= p < g.tip_dt()


def for_date(s: str, published: str | None, g: Game, date: dt.date, hours: float = 72) -> bool:
    """A listing entry about game g belongs to slate `date`: its slug / headline names that date, or names no date
    and it was published in the `hours` before tip."""
    d = date_in(s, date)
    return d if d is not None else pregame(published, g, hours)


def paywalled(page: str) -> bool:
    """The page's JSON-LD declares its body not free (isAccessibleForFree: false). Such a body is not parsed:
    the article keeps its metadata and meta-description excerpt only."""
    for it in _ld_items(page):
        v = it.get("isAccessibleForFree")
        if v is False or (isinstance(v, str) and v.strip().lower() == "false"):
            return True
    return False


__all__ = ["text", "blocked", "meta", "excerpt", "parse_time", "teams_in", "game_for", "pick_sentences",
           "parse_pick", "picks_from", "article", "analyse", "match_game"]
