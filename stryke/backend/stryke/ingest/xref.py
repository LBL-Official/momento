"""Player identity cross-reference between ESPN athlete ids and NBA personIds.

Methods, in order: (1) the local news feed, which carries both ids for current players; (2) exact normalized-name
match against players in the NBA liveData store; (3) otherwise a synthetic canonical id (9_000_000_000 + espn id)
so the player stays unique and traceable. Persisted at STATE/players_xref.json with the method per entry."""
from __future__ import annotations

import json
import re
import unicodedata

from .. import config
from ..store import db


def norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'\-]", "", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


class Xref:
    PATH = config.STATE / "players_xref.json"

    def __init__(self, data: dict | None = None):
        self.map: dict[str, int] = {}
        self.meta: dict[str, dict] = {}
        self._names: dict[str, int] | None = None
        if data:
            self.map = {k: int(v) for k, v in data.get("map", {}).items()}
            self.meta = data.get("meta", {})

    @classmethod
    def load(cls) -> "Xref":
        try:
            x = cls(json.loads(cls.PATH.read_text()))
        except (OSError, ValueError):
            x = cls()
        x._seed_from_news()
        return x

    def save(self) -> None:
        config.ensure_dirs()
        tmp = self.PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"map": self.map, "meta": self.meta}, indent=0))
        tmp.replace(self.PATH)

    def _seed_from_news(self) -> None:
        try:
            feed = json.loads(config.NEWS_LATEST.read_text())
        except (OSError, ValueError):
            return
        for it in feed.get("items", []):
            for p in it.get("players", []) or []:
                if p.get("espn_id") and p.get("nba_id") and str(p["espn_id"]) not in self.map:
                    self.map[str(p["espn_id"])] = int(p["nba_id"])
                    self.meta[str(p["espn_id"])] = {"method": "news_feed", "name": p.get("name")}

    def _name_index(self) -> dict[str, int]:
        if self._names is None:
            rows = db.q("SELECT pid, any_value(name) AS name FROM player_game WHERE pid < 9000000000 GROUP BY 1")
            idx: dict[str, int] = {}
            dup: set[str] = set()
            for r in rows:
                k = norm(r["name"])
                if k in idx and idx[k] != r["pid"]:
                    dup.add(k)
                idx[k] = r["pid"]
            for k in dup:
                idx.pop(k, None)   # ambiguous names are never matched by name
            self._names = idx
        return self._names

    def learn_from_espn_box(self, summary_json: dict) -> int:
        n = 0
        idx = self._name_index()
        for bt in summary_json.get("boxscore", {}).get("players", []):
            for a in (bt["statistics"][0].get("athletes", []) if bt.get("statistics") else []):
                ath = a.get("athlete") or {}
                eid = str(ath.get("id") or "")
                if not eid or eid in self.map:
                    continue
                pid = idx.get(norm(ath.get("displayName")))
                if pid:
                    self.map[eid] = int(pid)
                    self.meta[eid] = {"method": "name_match", "name": ath.get("displayName")}
                    n += 1
                else:
                    self.meta.setdefault(eid, {"method": "synthetic", "name": ath.get("displayName")})
        return n

    def stats(self) -> dict:
        c = {}
        for m in self.meta.values():
            c[m["method"]] = c.get(m["method"], 0) + 1
        return c
