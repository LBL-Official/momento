"""Dedupe items into clusters (one piece of news, many sources) and score urgency.

Cluster key (same key within the window = same news):
    availability   ("avail", player, status)          starter_out / injury_status / rest / starter_in with a status
    restriction    ("restr", player)
    start          ("start", player)                   starter_in without a status ("X will start")
    lineup         ("lineup", team, in/out or starters) lineup diffs from the lineup sources
    transaction    ("tx", player)                      48 h window
    other player   ("p", player, category)
    no player      headline token Jaccard >= 0.5 with a cluster of the same category, 12 h window
The cluster's headline item is the earliest first_seen; every later item is a corroboration.

urgency (0-100) = 100 * min(1, W_cat * W_status * (0.35 + 0.65 * imp) * W_tier * W_time + 0.05 per extra source (max .15))
    imp      max player importance (players.importance); 0.35 for a team-only item, 0.2 for neither
    W_tier   best tier in the cluster: 1 -> 1.0, 2 -> 0.85, 3 -> 0.7
    W_time   the item's game: live 1.0, tip <= 90 min 1.0, <= 6 h 0.9, <= 24 h 0.75, later 0.55; no game 0.45
"""
from __future__ import annotations

import datetime as dt
import re

from . import core

CAT_W = {"starter_out": 1.0, "lineup_change": 0.85, "starter_in": 0.8, "injury_status": 0.65, "minutes_restriction": 0.7,
         "rest": 0.85, "trade_signing": 0.6, "rotation": 0.45, "general": 0.2}
STATUS_W = {"OUT": 1.0, "DOUBTFUL": 0.9, "QUESTIONABLE": 0.8, "PROBABLE": 0.5, "AVAILABLE": 0.75, None: 0.8}
TIER_W = {1: 1.0, 2: 0.85, 3: 0.7}
AVAIL = {"starter_out", "injury_status", "rest", "starter_in"}
STOP = set("the a an and or of to in on for at with by from is are was be will has have his her their this that it as "
           "after before vs per says said report reports nba".split())


def _pid(p: dict) -> str:
    return str(p.get("espn_id") or p.get("nba_id") or core.norm_name(p.get("name", "")))


def key_of(it: dict) -> tuple:
    ps = it.get("players") or []
    cat, st = it.get("category"), it.get("status")
    ex = it.get("extra") or {}
    if ex.get("starters") is not None:
        team = (it.get("teams") or ["?"])[0]
        if ex.get("confirmed_only"):
            return ("lineup", team, tuple(sorted(core.norm_name(n) for n in ex["starters"])))
        return ("lineup", team, tuple(sorted(core.norm_name(n) for n in ex.get("in", []))),
                tuple(sorted(core.norm_name(n) for n in ex.get("out", []))))
    if ps:
        pid = _pid(ps[0])
        if cat == "minutes_restriction":
            return ("restr", pid)
        if cat in AVAIL and st:
            return ("avail", pid, st)
        if cat in ("starter_in", "lineup_change"):
            return ("start", pid)
        if cat == "trade_signing":
            return ("tx", pid)
        return ("p", pid, cat)
    return ("t", cat)


def tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9']+", (s or "").lower()) if t not in STOP and len(t) > 2}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


class Clusters:
    def __init__(self, keep_hours: float = 48):
        self.keep = dt.timedelta(hours=keep_hours)
        self.items: dict[str, dict] = {}       # cid -> cluster
        self.by_item: dict[str, str] = {}      # item id -> cid
        self._n = 0

    def add(self, it: dict) -> str:
        """Cluster an enriched item; returns the cluster id. An item id seen before is ignored."""
        if it["id"] in self.by_item:
            return self.by_item[it["id"]]
        k = key_of(it)
        t = core.parse_time(it["first_seen"])
        window = dt.timedelta(hours=48 if k[0] == "tx" else 12)
        toks = tokens(it.get("headline", "") + " " + it.get("excerpt", ""))
        best = None
        for cid, c in self.items.items():
            if abs(t - c["t0"]) > window or c["key"][0] != k[0]:
                continue
            if k[0] == "t":
                if c["key"] == k and jaccard(toks, c["toks"]) >= 0.5:
                    best = cid
                    break
            elif c["key"] == k:
                best = cid
                break
        if best is None:
            self._n += 1
            best = f"c{t:%m%d%H%M%S}-{self._n}"
            self.items[best] = {"cid": best, "key": k, "t0": t, "toks": toks, "members": []}
        c = self.items[best]
        c["members"].append(it)
        c["members"].sort(key=lambda x: x["first_seen"])
        c["t0"] = core.parse_time(c["members"][0]["first_seen"])
        self.by_item[it["id"]] = best
        return best

    def prune(self, now: dt.datetime) -> None:
        for cid in [cid for cid, c in self.items.items() if now - c["t0"] > self.keep]:
            for m in self.items[cid]["members"]:
                self.by_item.pop(m["id"], None)
            del self.items[cid]


def minutes_to_tip(it: dict, games: dict[str, dict], now: dt.datetime) -> float | None:
    g = games.get(it.get("event_id") or "")
    if not g:
        return None
    return (core.parse_time(g["tip"]) - now).total_seconds() / 60


def w_time(it: dict, games: dict[str, dict], now: dt.datetime) -> float:
    g = games.get(it.get("event_id") or "")
    if not g:
        return 0.45
    if g.get("state") == "in":
        return 1.0
    if g.get("state") == "post":
        return 0.45
    m = minutes_to_tip(it, games, now)
    if m is None:
        return 0.45
    return 1.0 if m <= 90 else 0.9 if m <= 360 else 0.75 if m <= 1440 else 0.55


def urgency(c: dict, games: dict[str, dict], now: dt.datetime) -> int:
    head = c["members"][0]
    ex = head.get("extra") or {}
    cat = head.get("category") or "general"
    w = CAT_W.get(cat, 0.2) * (STATUS_W.get(head.get("status"), 0.8) if cat in AVAIL else 1.0)
    if ex.get("confirmed_only"):
        w = 0.35
    if ex.get("removed"):
        w *= 0.6
    if ex.get("initial"):
        w *= 0.75
    ps = [p for m in c["members"] for p in (m.get("players") or [])]
    imp = max((p.get("imp") or 0 for p in ps), default=None)
    if imp is None:
        imp = 0.35 if head.get("teams") else 0.2
    tier = min(int(m.get("tier", 3)) for m in c["members"])
    srcs = {(m["source"], m.get("author")) for m in c["members"]}
    base = w * (0.35 + 0.65 * imp) * TIER_W.get(tier, 0.7) * w_time(head, games, now)
    return round(100 * min(1.0, base + min(0.15, 0.05 * (len(srcs) - 1))))


def view(c: dict, games: dict[str, dict], now: dt.datetime) -> dict:
    head = c["members"][0]
    u = urgency(c, games, now)
    pub = core.parse_time(head.get("published_at"))
    fs = core.parse_time(head["first_seen"])
    earliest_pub = min((core.parse_time(m["published_at"]) for m in c["members"] if m.get("published_at")), default=None)
    corr = [{"source": m["source"], "author": m.get("author"), "tier": m.get("tier"), "first_seen": m["first_seen"],
             "published_at": m.get("published_at"), "url": m.get("url"), "headline": m.get("headline"),
             "lag_s": round((core.parse_time(m["first_seen"]) - fs).total_seconds())} for m in c["members"][1:]]
    return {"cid": c["cid"], **{k: head.get(k) for k in ("id", "source", "author", "tier", "url", "published_at", "first_seen",
                                                          "headline", "excerpt", "category", "status", "players", "teams",
                                                          "event_id", "extra")},
            "urgency": u, "latency_s": round((fs - pub).total_seconds()) if pub else None,
            "earliest_published_at": core.iso(earliest_pub),
            "n_sources": len({(m["source"], m.get("author")) for m in c["members"]}), "corroborations": corr}


def order(views: list[dict], now: dt.datetime, hot: int = 60, hot_hours: float = 3) -> list[dict]:
    """Hot items (urgency >= hot, first seen in the last hot_hours) newest first, then everything else newest first."""
    def k(v):
        age = (now - core.parse_time(v["first_seen"])).total_seconds() / 3600
        return (0 if v["urgency"] >= hot and age <= hot_hours else 1, -core.parse_time(v["first_seen"]).timestamp())
    return sorted(views, key=k)
