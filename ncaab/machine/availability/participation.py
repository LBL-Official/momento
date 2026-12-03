"""Point-in-time participation features per (player, upcoming team game), from STRYKE-NCAAB `player_game` rows (2026-27 only for fitting).

Input rows: {game_id, date (YYYY-MM-DD), team_id, athlete_id, minutes, starter, did_not_play}. A player is in the candidate pool of a team game
if he appeared (minutes > 0) for that team in an earlier game. Every feature uses games strictly before the target game's date.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

FEATURES = ("played_last", "missed_streak", "log1p_streak", "avg_min_l5", "avg_min_l10", "start_rate", "games_obs", "played_share", "rest_days", "reg_flag")
TEAM_MIN = 200.0          # five players x 40 minutes


def _d(x) -> dt.date:
    return dt.date.fromisoformat(str(x)[:10])


def build(rows: list[dict]) -> list[dict]:
    """One output record per (team game, candidate player): features + `played` target (1 if minutes>0). Chronological, PIT."""
    by_team_game: dict[tuple, dict] = {}
    for r in rows:
        by_team_game.setdefault((r["team_id"], r["game_id"]), {"date": _d(r["date"]), "players": {}})["players"][r["athlete_id"]] = r
    by_team: dict[str, list] = defaultdict(list)
    for (t, g), v in by_team_game.items():
        by_team[t].append((v["date"], g, v["players"]))
    out = []
    for t, games in by_team.items():
        games.sort(key=lambda x: (x[0], x[1]))
        hist: dict[str, list] = defaultdict(list)       # athlete -> [(game_idx, minutes, starter)] for games he played
        last_date = None
        seen_before: set[str] = set()
        for gi, (date, gid, players) in enumerate(games):
            for a in sorted(seen_before):                # candidates = everyone who appeared earlier (PIT: set updated after the game)
                h = hist[a]
                last_gi = h[-1][0]
                streak = gi - 1 - last_gi                # consecutive team games missed just before this one
                l5 = [m for (i, m, s) in h if i >= gi - 5]
                l10 = [m for (i, m, s) in h if i >= gi - 10]
                n5, n10 = min(gi, 5), min(gi, 10)
                feats = {"played_last": 1.0 if streak == 0 else 0.0, "missed_streak": float(min(streak, 8)),
                         "log1p_streak": float(min(streak, 8)) ** 0.5, "avg_min_l5": sum(l5) / max(n5, 1), "avg_min_l10": sum(l10) / max(n10, 1),
                         "start_rate": sum(1 for (_, _, s) in h if s) / max(gi, 1), "games_obs": float(min(gi, 12)),
                         "played_share": len(h) / max(gi, 1), "rest_days": float(min((date - last_date).days, 7)) if last_date else 7.0}
                feats["reg_flag"] = 1.0 if feats["avg_min_l10"] >= 15.0 else 0.0
                p = players.get(a)
                played = 1.0 if (p is not None and (p["minutes"] or 0) > 0 and not p["did_not_play"]) else 0.0
                out.append({"team_id": t, "game_id": gid, "date": str(date), "athlete_id": a, "played": played,
                            "minutes": float((p or {}).get("minutes") or 0.0), "n_prior_team_games": gi, **feats})
            for a, p in players.items():
                if (p["minutes"] or 0) > 0 and not p["did_not_play"]:
                    hist[a].append((gi, float(p["minutes"]), bool(p["starter"])))
                    seen_before.add(a)
            last_date = date
    return out
