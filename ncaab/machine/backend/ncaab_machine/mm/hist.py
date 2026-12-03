"""Read-only STRYKE-NCAAB history (team box scores, player box scores, results) with the point-in-time access rule.

Source tables (ncaab/stryke/store/schema.py): games, team_game, player_game. DuckDB opened read_only with a memory cap.
"""
from __future__ import annotations

import bisect
import os
from collections import defaultdict
from pathlib import Path

FIT_SEASON = "2026-27"
BOX = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")
V1_COPY = Path.home() / "MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb"


class SeasonRefused(PermissionError):
    pass


def require_fit_season(season: str, infra: bool = False) -> None:
    """Owner rule: NCAAB models train/calibrate on 2026-27 only. Older seasons may exercise code paths (infra=True), nothing more."""
    if season != FIT_SEASON and not infra:
        raise SeasonRefused(f"season {season} refused: NCAAB models fit on {FIT_SEASON} only (pass infra=True for an infrastructure check, "
                            "outputs are then NOT_FOR_FORECASTS)")


def db_path() -> Path:
    env = os.environ.get("NCAAB_MM_DB")
    if env:
        return Path(env)
    try:
        from ..supervisor import stryke_db_path
        p = stryke_db_path()
        if p.exists():
            return p
    except Exception:  # noqa: BLE001
        pass
    return V1_COPY


class History:
    """All completed games of one season, indexed for PIT queries. `infra` marks a non-2026-27 season."""

    def __init__(self, season: str = FIT_SEASON, db: Path | None = None, infra: bool = False, max_games: int | None = None):
        import duckdb
        require_fit_season(season, infra)
        self.season, self.infra, self.db = season, infra, Path(db) if db else db_path()
        con = duckdb.connect(str(self.db), read_only=True)
        con.execute("pragma memory_limit='1GB'")
        con.execute("pragma threads=2")
        try:
            g = con.execute("""select game_id, cast(date_et as varchar), date_utc, home_team_id, away_team_id, home_score, away_score,
                                      coalesce(neutral_site,false), coalesce(conference_competition,false), periods, home_conf_id, away_conf_id
                               from games where season=? and completed and home_score is not null and away_score is not null
                               order by date_et, game_id""", [season]).fetchall()
            tg = con.execute(f"select game_id, team_id, home, points, {','.join(BOX)} from team_game where season=?", [season]).fetchall()
            pg = con.execute("""select game_id, team_id, athlete_id, display_name, coalesce(starter,false), coalesce(did_not_play,false), minutes,
                                       fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb, ast, stl, blk, tov, pf, pts
                                from player_game where season=?""", [season]).fetchall()
        finally:
            con.close()
        box = defaultdict(dict)
        for r in tg:
            box[r[0]][str(r[1])] = {"home": bool(r[2]), "points": r[3], **dict(zip(BOX, r[4:]))}
        self.games: list[dict] = []
        for (gid, d, du, h, a, hs, as_, neu, conf, per, hc, ac) in g:
            b = box.get(gid, {})
            h, a = str(h), str(a)
            if h not in b or a not in b:
                continue
            if any(b[t][k] is None for t in (h, a) for k in ("fga", "fgm", "fg3a", "fg3m", "fta", "ftm", "oreb", "dreb", "ast", "tov")):
                continue
            if b[h]["fga"] <= 0 or b[a]["fga"] <= 0:
                continue
            self.games.append({"gid": str(gid), "date": d[:10], "tip": du, "home": h, "away": a, "hs": int(hs), "as": int(as_), "neutral": bool(neu),
                               "conf": bool(conf), "periods": int(per or 2), "hc": (str(hc) if hc is not None and str(hc) != "None" else "NONE"), "ac": (str(ac) if ac is not None and str(ac) != "None" else "NONE"), "box": {h: b[h], a: b[a]}})
        if max_games:
            self.games = self.games[:max_games]
        self.by_gid = {x["gid"]: x for x in self.games}
        self._dates = [x["date"] for x in self.games]
        self.team_games: dict[str, list[tuple]] = defaultdict(list)       # team -> [(date, gid)]
        for x in self.games:
            for t in (x["home"], x["away"]):
                self.team_games[t].append((x["date"], x["gid"]))
        self._tdates = {t: [d for d, _ in v] for t, v in self.team_games.items()}
        self.pgames: dict[tuple, dict] = {}                              # (gid, team) -> {athlete: row}
        keep = set(self.by_gid)
        for r in pg:
            if r[0] not in keep:
                continue
            self.pgames.setdefault((str(r[0]), str(r[1])), {})[str(r[2])] = {
                "athlete_id": str(r[2]), "name": r[3], "starter": bool(r[4]), "did_not_play": bool(r[5]), "minutes": float(r[6] or 0.0),
                **dict(zip(("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts"), [x or 0 for x in r[7:]]))}

    # -- point in time ------------------------------------------------------------------------------
    def before(self, date_et: str) -> list[dict]:
        """Games dated strictly before `date_et` (the ET-date PIT rule)."""
        return self.games[:bisect.bisect_left(self._dates, date_et)]

    def on(self, date_et: str) -> list[dict]:
        lo, hi = bisect.bisect_left(self._dates, date_et), bisect.bisect_right(self._dates, date_et)
        return self.games[lo:hi]

    def team_prior(self, team: str, date_et: str, n: int | None = None) -> list[dict]:
        lst = self.team_games.get(str(team), [])
        k = bisect.bisect_left(self._tdates.get(str(team), []), date_et)
        out = [self.by_gid[g] for _, g in lst[:k]]
        return out[-n:] if n else out

    def dates(self) -> list[str]:
        return sorted(set(self._dates))

    def player_rows(self) -> list[dict]:
        """Rows in the shape availability.participation.build expects."""
        out = []
        for (gid, team), pl in self.pgames.items():
            d = self.by_gid[gid]["date"]
            for a, r in pl.items():
                out.append({"game_id": gid, "date": d, "team_id": team, "athlete_id": a, "minutes": r["minutes"], "starter": r["starter"], "did_not_play": r["did_not_play"]})
        return out
