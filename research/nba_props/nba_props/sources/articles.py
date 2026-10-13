"""Free NBA prop-pick articles, parsed into per-author picks.

Sites (free, no login; anything marked paid / PRO is skipped):
    covers       news sitemap -> /nba/ "props" and "computer-picks-prop-projections" articles (the computer picks
                 are graded as one model author, "covers-computer", with the stated projection)
    sbr          Sportsbook Review /picks/nba/ -> "player-props" articles
    pickswise    newest news sitemap shard -> NBA "prop-bet" articles
    fanduel_res  FanDuel Research NBA prop-bets index -> articles (the automated "Data Skrive" byline is a model)

Each article: the author and publish time from ld+json / __NEXT_DATA__, the text from the HTML and from every
string in __NEXT_DATA__, then one pattern for "<Player> [(TEAM)] Over|Under|o|u <line> <stat> [(odds)]"
(an "Over 1.5 3-pointers" line under a player-name line in a table is joined first). A "Projection: x" /
"Probability: y%" within the next lines is attached. The player is resolved among the two teams of the game
the article is about (title / slug teams, else every game in the next 40 h).

An article is fetched once, then again only every REFETCH_H hours until its game tips.
"""
from __future__ import annotations

import datetime as dt
import html as H
import json
import re

from .. import core, games as G
from . import _names

SOURCE = "articles"
NAME = "Prop-pick articles (Covers, SBR, Pickswise, FanDuel Research)"
KIND = "picks"
EVERY = 1800
REFETCH_H = 3
MAX_PER_SITE = 8
RECENT_H = 36

SITES = {
    "covers": {"index": "https://www.covers.com/news-sitemap.xml",
               "rx": r"<loc>(https://www\.covers\.com/nba/[^<]*(?:prop)[^<]*)</loc>"},
    "sbr": {"index": "https://www.sportsbookreview.com/picks/nba/",
            "rx": r'href="(/picks/nba/[^"]*player-props[^"]*)"', "base": "https://www.sportsbookreview.com"},
    "pickswise": {"index": "https://www.pickswise.com/news/sitemap.xml", "shards": True,
                  "rx": r"<loc>(https://www\.pickswise\.com/news/[^<]*nba[^<]*prop[^<]*)</loc>"},
    "fanduel_res": {"index": "https://www.fanduel.com/research/nba/best-prop-bets-today",
                    "rx": r'"(https://www\.fanduel\.com/research/[a-z0-9-]*prop[a-z0-9-]*)"'},
}

SIDE = {"over": "over", "under": "under", "o": "over", "u": "under"}
NAME_W = r"[A-Z][A-Za-z.'’\-]+"
PICK = re.compile(
    rf"(?P<name>{NAME_W}(?:\s+{NAME_W}){{0,4}})\s*(?:\((?P<team>[A-Z]{{2,4}})\))?\s*:?\s+"
    r"(?P<side>[Oo]ver|[Uu]nder|[ou])\s?(?P<line>\d{1,2}(?:\.5)?)\s+"
    r"(?P<stat>[A-Za-z0-9+&/\- ]{1,40}?)\s*(?:\(?(?P<odds>[+-]\d{3,4})\)?|(?=$)|(?=[,;:|]| at | vs\.? | in | from ))")
PROJ = re.compile(r"Projection:?\s*(\d+(?:\.\d+)?)", re.I)
PROB = re.compile(r"Probability:?\s*(\d+(?:\.\d+)?)\s*%", re.I)
LDJSON = re.compile(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', re.S)
NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
NOT_NAME = {"best", "prop", "pick", "picks", "bet", "game", "today", "tonight", "nba", "player", "props", "our",
            "the", "top", "expert", "free", "odds", "projection", "lean", "play", "sgp", "parlay", "same"}


def text_lines(page: str) -> list[str]:
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<svg.*?</svg>", "", page, flags=re.S)
    t = re.sub(r"<(br|/p|/h[1-6]|/li|/tr|/td|/th|/div|/strong|/b)[^>]*>", "\n", t)
    t = H.unescape(re.sub(r"<[^>]+>", " ", t))
    out = [re.sub(r"\s+", " ", x).strip() for x in t.split("\n")]
    m = NEXT.search(page)
    if m:
        try:
            strs = []

            def walk(x):
                if isinstance(x, str):
                    if 6 < len(x) < 4000 and re.search(r"\b([Oo]ver|[Uu]nder|[ou]\d)", x):
                        strs.append(x)
                elif isinstance(x, dict):
                    for v in x.values():
                        walk(v)
                elif isinstance(x, list):
                    for v in x:
                        walk(v)
            walk(json.loads(m.group(1)))
            for s in strs:
                out += text_lines(s) if "<" in s else [re.sub(r"\s+", " ", s).strip()]
        except ValueError:
            pass
    return [x for x in out if x]


def meta(page: str) -> dict:
    """author, published, paid flag from ld+json (NewsArticle / Article) or __NEXT_DATA__."""
    out = {"author": None, "published": None, "paid": False, "title": None}
    for blob in LDJSON.findall(page):
        try:
            d = json.loads(blob)
        except ValueError:
            continue
        for x in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if not isinstance(x, dict) or x.get("@type") not in ("NewsArticle", "Article", "BlogPosting"):
                continue
            a = x.get("author")
            a = a[0] if isinstance(a, list) and a else a
            if isinstance(a, dict):
                out["author"] = out["author"] or (a.get("mainEntity") or {}).get("name") or a.get("name")
            out["published"] = out["published"] or x.get("datePublished")
            out["title"] = out["title"] or x.get("headline")
            if x.get("isAccessibleForFree") in (False, "False", "false"):
                out["paid"] = True
    m = NEXT.search(page)
    if m and not out["author"]:
        try:
            pp = json.loads(m.group(1)).get("props", {}).get("pageProps", {})
            art = pp.get("article") or pp.get("post") or {}
            au = art.get("author") or (art.get("authors") or [None])[0]
            out["author"] = (au or {}).get("name") if isinstance(au, dict) else au
            out["published"] = out["published"] or art.get("publishedDate") or art.get("date") or art.get("published_at")
            out["title"] = out["title"] or art.get("title")
            out["paid"] = out["paid"] or bool(art.get("is_pro") or art.get("isPremium") or art.get("paid_article"))
        except (ValueError, AttributeError):
            pass
    if not out["title"]:
        t = re.search(r"<title>([^<]*)</title>", page)
        out["title"] = H.unescape(t.group(1)) if t else None
    return out


def join_tables(lines: list[str]) -> list[str]:
    """'Karl-Anthony Towns' / 'Over 1.5 3-pointers' / '+125' table cells -> one line."""
    out, i = [], 0
    while i < len(lines):
        x = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if re.fullmatch(rf"{NAME_W}(?:\s+{NAME_W}){{0,3}}", x) and re.match(r"^([Oo]ver|[Uu]nder)\s\d", nxt):
            odds = lines[i + 2] if i + 2 < len(lines) and re.fullmatch(r"[+-]\d{3,4}", lines[i + 2]) else ""
            out.append(f"{x} {nxt} {odds}".strip())
            i += 3 if odds else 2
            continue
        out.append(x)
        i += 1
    return out


def _stat(raw: str) -> str | None:
    words = raw.strip().split()
    while words:
        c = core.stat_code(" ".join(words))
        if not c.startswith("x:"):
            return c
        words = words[:-1]
    return None


def extract(lines: list[str]) -> list[dict]:
    """Raw picks: name, team, side, line, stat, odds, proj, prob."""
    lines = join_tables(lines)
    out = []
    for i, x in enumerate(lines):
        for m in PICK.finditer(x):
            stat = _stat(m.group("stat"))
            if not stat:
                continue
            words = m.group("name").split()
            while words and words[0].lower().strip(":") in NOT_NAME:
                words = words[1:]
            if not words:
                continue
            tail = " ".join(lines[i:i + 4])
            pj, pb = PROJ.search(tail), PROB.search(tail)
            out.append({"name": " ".join(words), "team": m.group("team"), "side": SIDE[m.group("side").lower()],
                        "line": float(m.group("line")), "stat": stat, "odds": m.group("odds"),
                        "proj": float(pj.group(1)) if pj else None,
                        "prob": float(pb.group(1)) / 100 if pb else None})
    return out


def article_games(ctx: core.Ctx, title: str, url: str, published: dt.datetime | None) -> list[dict]:
    t0 = published or core.now_utc()
    cands = [g for g in ctx.games
             if -dt.timedelta(hours=8) < core.parse_ts(g["tip"]) - t0 < dt.timedelta(hours=40)]
    hay = f"{title or ''} {url.rsplit('/', 1)[-1].replace('-', ' ')}"
    m = re.search(r"([A-Z]?[a-zA-Z0-9]+(?: [A-Z][a-z]+)?) (?:vs\.?|at|@) ([A-Z]?[a-zA-Z0-9]+(?: [A-Z][a-z]+)?)", hay)
    if m:
        a, b = G.tri(m.group(1)), G.tri(m.group(2))
        if a and b:
            hit = [g for g in cands if {g["away"], g["home"]} == {a, b}]
            if hit:
                return hit
    return cands


def resolve(ctx, site, raw, games_):
    words = raw["name"].split()
    for g in games_:
        for k in range(len(words)):
            name = " ".join(words[k:])
            pkey = _names.in_game(ctx, site, name, g) if len(words) - k >= 1 else None
            if pkey and pkey.startswith("nba:"):
                return g, pkey, name
    return None, None, None


def parse_article(ctx: core.Ctx, site: str, url: str, page: str, captured: dt.datetime) -> list[dict]:
    mt = meta(page)
    if mt["paid"]:
        return []
    pub = core.parse_ts(mt["published"]) if mt["published"] else None
    gs = article_games(ctx, mt["title"], url, pub)
    computer = "computer" in url or "projection" in url
    author = H.unescape(mt["author"] or site)
    kind = "expert"
    if site == "covers" and computer:
        author, kind = "covers-computer", "model"
    elif site == "fanduel_res" and "skrive" in (author or "").lower():
        kind = "model"
    merged: dict[tuple, dict] = {}
    for raw in extract(text_lines(page)):
        g, pkey, name = resolve(ctx, site, raw, gs)
        if not g:
            continue
        k = (g["game_id"], pkey, raw["stat"])
        if k in merged:      # a summary table, then the write-up: keep the first side, fill odds / projection
            m = merged[k][0]
            if m["side"] == raw["side"] and m["line"] == raw["line"]:
                for f in ("odds", "proj", "prob"):
                    m[f] = m[f] if m[f] is not None else raw[f]
            continue
        merged[k] = (raw, g, pkey, name)
    out = []
    for raw, g, pkey, name in merged.values():
        out.append(core.pick_rec(f"{site}", author, kind, g, pkey, raw["stat"], raw["side"], line=raw["line"],
                                 prob=raw["prob"], proj=raw["proj"], name=name, url=url,
                                 note=" ".join(x for x in (raw["odds"], f"published {mt['published']}"
                                                           if mt["published"] else None) if x),
                                 captured=captured))
    return out


def _index(ctx: core.Ctx, site: str, conf: dict) -> list[str]:
    idx = conf["index"]
    if conf.get("shards"):
        shards = re.findall(r"<loc>([^<]*sitemap[^<]*\.xml)</loc>", ctx.f.get(idx))
        idx = shards[-1] if shards else idx      # the newest shard is the last one
    body = ctx.f.get(idx)
    urls = [conf.get("base", "") + u for u in re.findall(conf["rx"], body)]
    if site == "covers":   # the news sitemap dates every URL: keep the last RECENT_H hours
        recent = []
        for blk in re.findall(r"<url>(.*?)</url>", body, re.S):
            loc = re.search(r"<loc>([^<]*)</loc>", blk)
            pd = re.search(r"<news:publication_date>([^<]*)<", blk)
            if loc and loc.group(1) in urls and pd and core.parse_ts(pd.group(1)) and \
                    core.now_utc() - core.parse_ts(pd.group(1)) < dt.timedelta(hours=RECENT_H):
                recent.append(loc.group(1))
        urls = recent
    return list(dict.fromkeys(urls))


def fetch(ctx: core.Ctx) -> dict:
    sp = core.DATA / "state" / "articles.json"
    seen = json.loads(sp.read_text()) if sp.exists() else {}
    now = core.now_utc()
    picks, errors = [], []
    for site, conf in SITES.items():
        try:
            urls = _index(ctx, site, conf)
        except Exception as e:  # noqa: BLE001 - one index down
            errors.append(f"{site}: {type(e).__name__}: {e}"[:160])
            continue
        n = 0
        for u in urls:
            s = seen.get(u)
            if s and (now - core.parse_ts(s["fetched"]) < dt.timedelta(hours=REFETCH_H) or s.get("done")):
                continue
            if n >= MAX_PER_SITE:
                break
            n += 1
            try:
                ps = parse_article(ctx, site, u, ctx.f.get(u), now)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{u}: {type(e).__name__}"[:160])
                continue
            tips = [core.parse_ts(p["tip"]) for p in ps]
            seen[u] = {"fetched": core.iso(now), "n": len(ps), "site": site,
                       "done": not ps or all(t and t < now for t in tips)}
            picks += ps
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(seen))
    if errors and not picks:
        raise RuntimeError("; ".join(errors)[:300])
    return {"lines": [], "picks": picks, "note": "; ".join(errors)[:300] if errors else None}
