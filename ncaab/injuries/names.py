"""Name / id resolution onto the ESPN spine (team_id, athlete_id) from the ESPN team roster feed (cached in the store)."""
from __future__ import annotations
import re
import unicodedata
from collections import defaultdict

_SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v"}


def norm_tokens(name: str) -> list[str]:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'`]", "", s).replace("-", " ")
    s = re.sub(r"[^a-z ]", " ", s)
    return [t for t in s.split() if t not in _SUFFIX]


def team_key(s: str) -> str:
    return " ".join(norm_tokens(s))


class Resolver:
    """teams: {team_id: displayName}; athletes: [(team_id, athlete_id, full_name)] (the CURRENT roster; transfers keep their new team)."""

    def __init__(self, teams: dict[str, str], athletes: list[tuple[str, str, str]]):
        self.team_by_name = {team_key(n): t for t, n in teams.items()}
        self.team_name = dict(teams)
        self.by_team: dict[str, list[tuple[str, list[str]]]] = defaultdict(list)
        self.by_full: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for tid, aid, full in athletes:
            toks = norm_tokens(full)
            if not toks:
                continue
            self.by_team[tid].append((aid, toks))
            self.by_full[" ".join(toks)].add((tid, aid))

    def team_id(self, display: str, mascot: str = "") -> str | None:
        return self.team_by_name.get(team_key(f"{display} {mascot}".strip())) or self.team_by_name.get(team_key(display))

    def in_team(self, tid: str, name: str) -> str | None:
        """'M. Vaughns' (initial + last) or a full name within a team; None if absent or ambiguous."""
        n = norm_tokens(name)
        if not n or tid not in self.by_team:
            return None
        if len(n[0]) == 1:
            c = {a for a, t in self.by_team[tid] if t[-1] == n[-1] and t[0][:1] == n[0]}
        else:
            c = {a for a, t in self.by_team[tid] if t == n} or {a for a, t in self.by_team[tid] if t[-1] == n[-1] and t[0] == n[0]}
        return next(iter(c)) if len(c) == 1 else None

    def global_full(self, name: str) -> tuple[str, str] | None:
        """Full name -> (team_id, athlete_id) if unique across all rosters."""
        c = self.by_full.get(" ".join(norm_tokens(name)))
        return next(iter(c)) if c and len(c) == 1 else None
