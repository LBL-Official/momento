"""Reported lineups and availability from the local research/nba_news feed (read-only). Every item keeps its
source and author so the UI can attribute a confirmed or expected starter. Nothing here is a projection."""
from __future__ import annotations

import json
import re
import unicodedata

from .. import config
from ..teams import tri as team_tri

CONFIRMED_SOURCES = {"nba_lineups": "NBA.com lineups"}
EXPECTED_SOURCES = {"rotowire_lineups": "RotoWire lineups"}


def norm_name(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[.\-']", "", s.lower())
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def load() -> dict | None:
    try:
        return json.loads(config.NEWS_LATEST.read_text())
    except (OSError, ValueError):
        return None


def team_report(team: str, date_et: str, feed: dict | None = None) -> dict:
    """{confirmed: {starters:[names], source, at}, expected: {...}, out: {nba_id: item}, questionable: {...}, items: [...]}"""
    feed = feed if feed is not None else load()
    out = {"available": feed is not None, "generated_at": (feed or {}).get("generated_at"), "confirmed": None, "expected": None,
           "out": {}, "questionable": {}, "items": []}
    if not feed:
        return out
    def item_date(it: dict) -> str | None:
        parts = (it.get("id") or "").split(":")
        if it.get("source") in CONFIRMED_SOURCES or it.get("source") in EXPECTED_SOURCES:
            if len(parts) > 1 and len(parts[1]) == 8 and parts[1].isdigit():
                return f"{parts[1][:4]}-{parts[1][4:6]}-{parts[1][6:]}"
        ts = it.get("published_at") or it.get("first_seen") or ""
        return ts[:10] or None

    def near(d: str | None, days: int) -> bool:
        if not d:
            return False
        import datetime as _dt
        try:
            return abs((_dt.date.fromisoformat(d) - _dt.date.fromisoformat(date_et)).days) <= days
        except ValueError:
            return False

    for it in feed.get("items", []):
        teams = [team_tri(t) for t in it.get("teams", [])]
        if team not in teams:
            continue
        ext = it.get("extra") or {}
        src = it.get("source")
        d_item = item_date(it)
        is_lineup_src = src in CONFIRMED_SOURCES or src in EXPECTED_SOURCES
        if is_lineup_src and d_item != date_et:
            continue
        if not is_lineup_src and not near(d_item, 2):
            continue
        if it.get("category") in ("lineup_change", "starter_in", "starter_out") and ext.get("starters"):
            rec = {"starters": ext["starters"], "status": ext.get("lineup_status"), "source": src, "author": it.get("author"),
                   "at": it.get("published_at") or it.get("first_seen"), "headline": it.get("headline"), "date": date_et}
            if src in CONFIRMED_SOURCES and (ext.get("lineup_status") or "").lower() == "confirmed":
                if out["confirmed"] is None or (rec["at"] or "") > (out["confirmed"]["at"] or ""):
                    out["confirmed"] = rec
            elif src in EXPECTED_SOURCES or src in CONFIRMED_SOURCES:
                if out["expected"] is None or (rec["at"] or "") > (out["expected"]["at"] or ""):
                    out["expected"] = rec
        st = (it.get("status") or "").upper()
        for p in it.get("players", []) or []:
            if team_tri(p.get("team")) != team or not p.get("nba_id"):
                continue
            rec = {"name": p.get("name"), "status": st or None, "headline": it.get("headline"), "source": src, "author": it.get("author"),
                   "at": it.get("published_at") or it.get("first_seen"), "url": it.get("url")}
            if st == "OUT" or it.get("category") in ("starter_out", "rest") and st not in ("ACTIVE", "AVAILABLE", "PROBABLE"):
                prev = out["out"].get(p["nba_id"])
                if prev is None or (rec["at"] or "") > (prev["at"] or ""):
                    out["out"][p["nba_id"]] = rec
            elif st in ("QUESTIONABLE", "DOUBTFUL", "GTD", "DAY-TO-DAY", "PROBABLE"):
                out["questionable"][p["nba_id"]] = rec
        out["items"].append({"headline": it.get("headline"), "category": it.get("category"), "source": src, "author": it.get("author"),
                             "at": it.get("published_at") or it.get("first_seen"), "status": st or None, "url": it.get("url"),
                             "players": [{"name": p.get("name"), "nba_id": p.get("nba_id")} for p in it.get("players", []) or []]})
    # a later ACTIVE / AVAILABLE item for the same player cancels an earlier OUT
    for it in feed.get("items", []):
        st = (it.get("status") or "").upper()
        if st in ("ACTIVE", "AVAILABLE"):
            for p in it.get("players", []) or []:
                prev = out["out"].get(p.get("nba_id"))
                if prev and (it.get("published_at") or it.get("first_seen") or "") > (prev["at"] or ""):
                    out["out"].pop(p["nba_id"], None)
    out["items"].sort(key=lambda x: x["at"] or "", reverse=True)
    out["items"] = out["items"][:40]
    return out
