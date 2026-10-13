"""ESPN public site API: the league injury table (diffed into status changes) and the NBA news list."""
from __future__ import annotations

import datetime as dt
import json
import re

from .. import classify, core
from .base import Source

API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
CITE = re.compile(r"\b(?:per|according to)\s+([A-Z][\w.'\-]+(?:\s[A-Z][\w.'\-]+){0,2})")
CITE2 = re.compile(r"([A-Z][\w.'\-]+(?:\s[A-Z][\w.'\-]+){1,2}) of (?:the |The )?[A-Z][\w.&' ]{1,40}? reports?\b")


def cited(text: str) -> str | None:
    m = CITE.search(text or "") or CITE2.search(text or "")
    return m.group(1) if m else None


class EspnInjuries(Source):
    """Every injury-table entry is keyed by ESPN athlete id. A new entry, a status change, or a removal is an item.
    The first poll ever is a silent baseline except entries updated in the last `fresh_min` minutes."""
    TYPE = "espn_injuries"
    DEFAULT_CADENCE = 90.0

    def poll(self) -> list[dict]:
        st, body, _ = self.ctx.http.get(f"{API}/injuries", timeout=30)
        d = json.loads(body)
        cur: dict[str, dict] = {}
        for t in d.get("injuries", []):
            for e in t.get("injuries", []):
                a = e.get("athlete", {})
                m = re.search(r"/id/(\d+)", json.dumps(a.get("links", [])))
                aid = m.group(1) if m else a.get("displayName", "?")
                cur[aid] = {"name": a.get("displayName"), "team_name": t.get("displayName"), "status": e.get("status"),
                            "date": e.get("date"), "short": e.get("shortComment") or "", "long": e.get("longComment") or "",
                            "entry": str(e.get("id"))}
        prev = self.state.get("snap")
        snap_sha = core.sha(json.dumps(cur, sort_keys=True))
        if st != 304 and snap_sha != self.state.get("snap_sha"):
            self.ctx.raw(self.id, "injuries.json", body)
        self.state["snap_sha"] = snap_sha
        now = self.ctx.now()
        fresh = dt.timedelta(minutes=float(self.cfg.get("fresh_min", 180)))
        out = []
        for aid, e in cur.items():
            p = (prev or {}).get(aid)
            new_status = classify.norm_status(e["status"])
            if new_status == "QUESTIONABLE":     # ESPN's "Day-To-Day" is vague; the comment often says more
                said = classify.status_of(e["short"])
                if said in ("OUT", "AVAILABLE", "DOUBTFUL"):
                    new_status = said
            published = core.parse_time(e["date"])
            if prev is None:
                if not (published and now - published < fresh):
                    continue
            elif p and p["status"] == e["status"] and (p["entry"] == e["entry"] or p["short"] == e["short"]):
                continue
            prev_status = classify.norm_status(p["status"]) if p else None
            verb = "now" if p else "listed"
            head = f"{e['name']} {verb} {e['status']}" + (f" (was {p['status']})" if p and p["status"] != e["status"] else "")
            if p and prev_status == new_status:
                head = f"{e['name']} update: {e['status']}"
            out.append(self.item(f"{aid}:{e['entry']}:{new_status}", head, excerpt=e["short"],
                                 url=f"https://www.espn.com/nba/player/_/id/{aid}" if aid.isdigit() else None,
                                 published=published, status=new_status,
                                 player_hint={"espn_id": aid, "name": e["name"]},
                                 extra={"prev_status": prev_status, "espn_status": e["status"],
                                        "cited": cited(e["short"]), "detail": core.clip(e["long"], 300)}))
        if prev is not None:
            for aid, p in prev.items():
                if aid not in cur:
                    out.append(self.item(f"{aid}:{p['entry']}:off", f"{p['name']} removed from ESPN injury list",
                                         excerpt=f"was {p['status']}: {p['short']}", published=None, status="AVAILABLE",
                                         player_hint={"espn_id": aid, "name": p["name"]},
                                         extra={"prev_status": classify.norm_status(p["status"]), "removed": True}))
        self.state["snap"] = cur
        return out


class EspnNews(Source):
    TYPE = "espn_news"
    DEFAULT_CADENCE = 60.0

    def poll(self) -> list[dict]:
        st, body, _ = self.ctx.http.get(f"{API}/news?limit={100 if getattr(self, 'catchup', False) else 50}", timeout=20)
        d = json.loads(body)
        out = []
        first = "seen" not in self.state
        for a in d.get("articles", []):
            if a.get("type") == "Media" and not self.cfg.get("include_video"):
                continue
            nid = str(a.get("id") or a.get("dataSourceIdentifier") or core.sha(a.get("headline", "")))
            if self.seen("news", nid) or first and not self._fresh(a):
                continue
            self.ctx.raw(self.id, f"article_{nid}.json", json.dumps(a).encode())
            espn_ids = [str(c["athleteId"]) for c in a.get("categories", []) if c.get("type") == "athlete" and c.get("athleteId")]
            teams = [c["team"]["abbreviation"] for c in a.get("categories", []) if c.get("type") == "team" and c.get("team", {}).get("abbreviation")]
            url = ((a.get("links") or {}).get("web") or {}).get("href")
            out.append(self.item(nid, a.get("headline", ""), excerpt=a.get("description", ""), url=url,
                                 published=core.parse_time(a.get("published")), author=a.get("byline") or "ESPN",
                                 espn_ids=espn_ids, team_hint=teams, extra={"type": a.get("type")}))
        return out

    def _fresh(self, a: dict) -> bool:
        t = core.parse_time(a.get("published"))
        return bool(t and self.ctx.now() - t < dt.timedelta(hours=3))
