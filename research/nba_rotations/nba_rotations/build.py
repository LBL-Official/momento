"""Assemble per-game views: team rosters with minutes, heat strips, ratings, live rotation read, MCS output,
and the market / predictions comparison. Used by run.py (live and daily) and tools/backtest.py (as of a date).
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from . import core, live, mcs, parse, profiles

ESPN_TO_NBA = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}
PRESEASON_SCALE = 0.6     # a player with no preseason game yet: last season's minutes x this, for a preseason game


def season_for(d: dt.date) -> str:
    y = d.year if d.month >= 8 else d.year - 1
    return f"{y}-{(y + 1) % 100:02d}"


def prev_season(s: str) -> str:
    y = int(s[:4]) - 1
    return f"{y}-{(y + 1) % 100:02d}"


def norm_name(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


_POS: dict | None = None


def ref_positions() -> dict:
    """{personId: 'G'|'F'|'C'} from the news session's ESPN roster reference (nba_news ref/players.json), used only
    where the NBA boxscore gives no position (it names one for starters only)."""
    global _POS
    if _POS is None:
        _POS = {}
        for d in core.NEWS_DIRS:
            for p in core.read_json(d / "ref" / "players.json", []) or []:
                if isinstance(p, dict) and p.get("nba_id") and p.get("pos"):
                    _POS[str(p["nba_id"])] = p["pos"]
    return _POS


WINDOWS = {
    "cur": "this season",
    "cur_pre": "this preseason",
    "cur_reg": "this regular season",
    "last_reg": "last regular season",
    "last_po": "last playoffs",
    "last_all": "last season (all)",
    "all": "all seasons",
}
DEFAULT_WINDOW = "cur"


class Context:
    """Profiles from `cur` (this season's records so far) and `last` (last season's records).

    Every figure on the page and every MCS input comes from one data window (WINDOWS). The default, "cur", is this
    season only: this preseason until the regular season starts, then this regular season only (no blending). Last
    season never shows as a figure in "cur"; a current player with no game in the window gets an expected-minutes
    estimate only, flagged `est_from`: his preseason minutes once the regular season is on (opening night), else
    last season's minutes (x 0.6 for a preseason game)."""

    def __init__(self, cur: list[dict], last: list[dict], last_any: dict | None = None, last_ratings: dict | None = None):
        self.cur, self.last = cur, last
        self.cur_reg = [g for g in cur if g["stype"] in ("regular", "cup")]
        self.cur_pre = [g for g in cur if g["stype"] == "preseason"]
        self.last_reg = [g for g in last if g["stype"] in ("regular", "cup")]
        self.last_po = [g for g in last if g["stype"] in ("playoffs", "play-in")]
        self.lg = profiles.league(self.last_reg + self.cur_reg) if (self.last_reg or self.cur_reg) else {"ppp": 1.14, "pace": 99.5}
        self.prior = last_ratings if last_ratings is not None else (profiles.ratings(self.last_reg, lg=self.lg) if self.last_reg else None)
        self.ratings = profiles.ratings(self.cur_reg, prior=self.prior, lg=self.lg)
        self._pl = {}
        self._rt = {}
        self.last_any = last_any if last_any is not None else (profiles.players_any(self.last_reg) if self.last_reg else {})

    def games(self, window: str, stype: str, tri: str) -> tuple[list[dict], str]:
        """(games, label) behind a window for this team and game type."""
        if window == "cur":
            # owner's rule: this preseason until the regular season starts, then this regular season only
            if stype == "preseason" or not self.cur_reg:
                return self.cur_pre, "this preseason"
            return self.cur_reg, "this regular season"
        return {"cur_pre": self.cur_pre, "cur_reg": self.cur_reg, "last_reg": self.last_reg, "last_po": self.last_po,
                "last_all": self.last, "all": self.last + self.cur}[window], WINDOWS[window]

    def pl(self, kind: str, tri: str, games: list[dict] | None = None) -> dict:
        k = (kind, tri)
        if k not in self._pl:
            if games is None:
                games = {"pre": self.cur_pre, "reg": self.cur_reg, "last": self.last_reg, "cur": self.cur}[kind]
            self._pl[k] = profiles.players(games, tri)
        return self._pl[k]

    def rating(self, window: str, label: str, games: list[dict], tri: str) -> dict:
        """Team rating behind a window.
        cur / cur_reg: this regular season's games shrunk toward last season (regressed 1/3, K = 1000 possessions),
                       the backtested definition; in preseason that is last season's prior alone (preseason results,
                       with starters resting, are not used for ratings in the default window)
        cur_pre:       this preseason's games, shrunk toward the same prior
        last_* / all:  those games' own ratings (shrunk only toward the league mean)"""
        if window in ("cur", "cur_reg"):
            r = self.ratings
        else:
            if window not in self._rt:
                if window == "cur_pre":
                    self._rt[window] = profiles.ratings(games, prior=self.prior, lg=self.lg)
                else:
                    self._rt[window] = profiles.ratings([g for g in games if g["stype"] != "preseason"] or games, lg=self.lg)
            r = self._rt[window]
        return r.get(tri) or {"ortg": self.lg["ppp"] * 100, "drtg": self.lg["ppp"] * 100, "pace": self.lg["pace"],
                              "net": 0.0, "n": 0, "poss": 0}

    def roster(self, tri: str) -> list[str]:
        """The current roster: the team's latest boxscore this season (DNP / inactive included), else last season's."""
        for g in reversed(self.cur or []):
            if tri in (g["home"], g["away"]):
                return [pid for pid, p in g["players"].items() if p.get("team") == tri]
        for g in reversed(self.last):
            if tri in (g["home"], g["away"]):
                return [pid for pid, p in g["players"].items() if p.get("team") == tri]
        return []

    def team(self, tri: str, stype: str, roster: list[str] | None = None, out: dict | None = None,
             questionable: dict | None = None, window: str = DEFAULT_WINDOW) -> dict:
        """Team view + MCS inputs for one data window. out / questionable: {pid: reason}."""
        out, questionable = out or {}, questionable or {}
        roster = roster or self.roster(tri)
        games, label = self.games(window, stype, tri)
        basis = self.pl(f"w:{label}", tri, games)
        cur_all = self.pl("cur", tri)
        base, est = {}, {}
        for pid in roster:
            b = basis.get(pid)
            if b and b["n_roster"]:
                base[pid] = b["mpg_roster"]
            elif window == "cur" and stype != "preseason" and (self.pl("pre", tri).get(pid) or {}).get("n_roster") \
                    and not sum(1 for g in self.cur_reg if tri in (g["home"], g["away"])):
                base[pid] = self.pl("pre", tri)[pid]["mpg_roster"]
                est[pid] = "this preseason's minutes (no regular-season game yet)"
            elif window == "cur" and self.last_any.get(pid):
                base[pid] = self.last_any[pid]["mpg_roster"] * (PRESEASON_SCALE if stype == "preseason" else 1.0)
                est[pid] = f"{self.last[0]['season'] if self.last else 'last season'} minutes" + (" x 0.6" if stype == "preseason" else "")
            else:
                base[pid] = 0.0
        exp = profiles.expected_minutes(base, set(out))
        rows, players_in = [], []
        for pid in roster:
            b = basis.get(pid) or {}
            la = self.last_any.get(pid) or {}
            c = cur_all.get(pid) or {}
            e, full = exp.get(pid, (0.0, 0.0))
            row = {
                "pid": pid, "name": c.get("name") or b.get("name") or la.get("name"),
                "nameI": c.get("nameI") or b.get("nameI") or la.get("nameI"),
                "pos": c.get("pos") or b.get("pos") or la.get("pos") or ref_positions().get(pid),
                "role": profiles.role(b) if b else "no games",
                "w_gp": b.get("gp"), "w_n": b.get("n_roster"), "w_mpg": b.get("mpg") if b else None,
                "w_mpg_roster": b.get("mpg_roster") if b else None, "start_rate": b.get("start_rate") if b else None,
                "ppg": b.get("ppg") if b else None,
                "l5": c.get("l5"), "l10": c.get("l10"), "last_game_min": c.get("last"),
                "ppm": b.get("ppm") or la.get("ppm") or profiles.LG_PPM,
                "onoff": b.get("onoff") if b else 0.0,
                "exp_min": e, "full_min": full, "heat": b.get("heat"), "heat_n": b.get("heat_n") or 0,
                "est_from": est.get(pid),
                "out": out.get(pid), "questionable": questionable.get(pid),
            }
            rows.append(row)
            players_in.append(mcs.PlayerIn(pid=pid, name=row["nameI"] or pid, exp_min=e, full_min=full, ppm=row["ppm"],
                                           onoff=row["onoff"] or 0.0, heat=row["heat"], starter=(row["start_rate"] or 0) >= 0.5,
                                           out=pid in out))
        rows.sort(key=lambda r: (-(r["exp_min"] or 0), -(r["w_mpg_roster"] or 0)))
        r = self.rating(window, label, games, tri)
        tg = [g for g in games if tri in (g["home"], g["away"])]
        return {
            "tri": tri, "window": window, "window_label": label,
            "rating": dict(r, through=max((g["date"] for g in (self.cur_reg if window in ("cur", "cur_reg") else games)
                                           if tri in (g["home"], g["away"])), default=None),
                           basis=("last season prior + this regular season" if window in ("cur", "cur_reg") else label)),
            "basis": {"kind": window, "label": label, "n_games": len(tg), "through": max((g["date"] for g in tg), default=None)},
            "depth": profiles.depth({p["pid"]: {"mpg_roster": p["exp_min"]} for p in rows}),
            "roster": rows,
            "_in": mcs.TeamIn(tri=tri, ortg=r["ortg"], drtg=r["drtg"], pace=r["pace"], players=players_in),
            "_basis": basis,
        }


# ---------------------------------------------------------------- injuries / outs from the news session

def news_outs(date_et: str) -> tuple[dict, dict, str | None]:
    """(out, questionable, source) keyed by normalized player name -> reason. Tolerant of shape: any dict with a
    player name and a status / designation field. Returns empty when the news package has not produced data."""
    for d in core.NEWS_DIRS:
        p = d / "latest.json"
        doc = core.read_json(p)
        if not doc:
            continue
        out, q = {}, {}
        # nba_news shape: items[] with an item-level status and players[] carrying nba_id; newest status wins
        latest: dict[str, tuple] = {}
        for it in doc.get("items") or [] if isinstance(doc, dict) else []:
            st = it.get("status")
            if not isinstance(st, str) or not it.get("players"):
                continue
            for pl in it["players"]:
                why = f"{st.lower()} ({it.get('source')}, {(it.get('published_at') or '')[:16]})"
                for key in filter(None, [str(pl.get("nba_id") or ""), norm_name(pl.get("name"))]):
                    if key not in latest or (it.get("published_at") or "") > latest[key][0]:
                        latest[key] = (it.get("published_at") or "", st, why)
        for key, (_, st, why) in latest.items():
            s = st.lower()
            if re.search(r"\bout\b|doubtful|suspend|inactive", s):
                out[key] = why
            elif "question" in s or "game-time" in s or "day-to-day" in s:
                q[key] = why

        def walk(x):
            if isinstance(x, dict):
                name = x.get("player") or x.get("player_name") or x.get("name")
                status = x.get("status") or x.get("designation") or x.get("injury_status")
                if isinstance(name, str) and isinstance(status, str) and "headline" not in x:
                    s = status.lower()
                    why = (x.get("reason") or x.get("injury") or x.get("detail") or status)
                    if re.search(r"\bout\b|doubtful|suspend|inactive|ruled out|g league|two-way", s):
                        out[norm_name(name)] = f"{status}: {why}" if why != status else status
                    elif "question" in s or "game-time" in s or "gtd" in s:
                        q[norm_name(name)] = status
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(doc)
        return out, q, str(p)
    return {}, {}, None


# ---------------------------------------------------------------- predictions / market

def predictions_for(date_et: str, away: str, home: str, preds: dict | None) -> dict | None:
    if not preds:
        return None
    for g in preds.get("games", []):
        a, h = ESPN_TO_NBA.get(g["away"], g["away"]), ESPN_TO_NBA.get(g["home"], g["home"])
        if g.get("game_date") == date_et and a == away and h == home:
            c = (g.get("consensus") or {}).get("moneyline") or {}
            mp = c.get("market_prob_home") or {}
            return {"event_id": g["event_id"], "kalshi_tip": mp.get("market:kalshi"), "polymarket": mp.get("market:polymarket"),
                    "books": mp.get("market:books-median") or mp.get("market:Draft Kings"),
                    "models": c.get("model_prob_home"), "n_models": c.get("n_models"), "close": g.get("close") or {}}
    return None


def mcs_lines(pred: dict | None) -> dict:
    cl = (pred or {}).get("close") or {}
    return {"spread_home": cl.get("spread_home"), "total": cl.get("total")}


# ---------------------------------------------------------------- one game

def _view(ctx: Context, g: dict, *, window: str = DEFAULT_WINDOW, live_rec: dict | None = None, box: dict | None = None, kalshi: dict | None = None,
              preds: dict | None = None, news: tuple | None = None, n_sims: int = 4000, params: mcs.Params | None = None,
              seed: int | None = 7) -> dict:
    """g: {gid, date, home, away, tip, stype, status}. live_rec: parse.build on the play-by-play so far."""
    params = params or mcs.Params.load()
    home, away, stype = g["home"], g["away"], g["stype"]
    outs: dict[str, dict] = {home: {}, away: {}}
    quest: dict[str, dict] = {home: {}, away: {}}
    rosters: dict[str, list] = {home: None, away: None}
    if box:
        for side in ("homeTeam", "awayTeam"):
            t = box[side]
            rosters[t["teamTricode"]] = [str(p["personId"]) for p in t.get("players", [])]
            for p in t.get("players", []):
                if p.get("status") == "INACTIVE" or (p.get("notPlayingReason") or "").startswith("INACTIVE"):
                    outs[t["teamTricode"]][str(p["personId"])] = p.get("notPlayingDescription") or p.get("notPlayingReason") or "inactive"
    news_src = None
    if news:
        n_out, n_q, news_src = news
        for tri in (home, away):
            for pid in rosters[tri] or ctx.roster(tri):
                nm = None
                for src in (ctx.pl("cur", tri), ctx.last_any):
                    if pid in src:
                        nm = norm_name(src[pid].get("name"))
                        break
                if pid in n_out or (nm and nm in n_out):
                    outs[tri].setdefault(pid, n_out.get(pid) or n_out[nm])
                elif pid in n_q or (nm and nm in n_q):
                    quest[tri][pid] = n_q.get(pid) or n_q[nm]
    teams = {tri: ctx.team(tri, stype, rosters[tri], outs[tri], quest[tri], window=window) for tri in (home, away)}
    pred = predictions_for(g["date"], away, home, preds)
    lines = mcs_lines(pred)
    live_in = None
    state = None
    if live_rec is not None and g.get("status") == 2:
        el = live_rec.get("_now_el") or 0.0
        sh, sa = live_rec["team"][home]["pts"], live_rec["team"][away]["pts"]
        if box:
            sh, sa = box["homeTeam"].get("score", sh), box["awayTeam"].get("score", sa)
        period = live_rec.get("_period") or live_rec.get("periods") or 1
        live_in = mcs.LiveIn(elapsed_s=el, home_pts=sh, away_pts=sa, period=period)
        state = {"elapsed_s": el, "period": period, "clock": live_rec.get("_clock"), "home_pts": sh, "away_pts": sa}
        for tri in (home, away):
            margin = (sh - sa) if tri == home else (sa - sh)
            exp = {p.pid: (p.exp_min, p.full_min) for p in teams[tri]["_in"].players}
            prof = {}
            for pid in set(teams[tri]["_basis"]) | set(ctx.last_any):
                b, la = teams[tri]["_basis"].get(pid), ctx.last_any.get(pid)
                if b or (la and pid in (rosters[tri] or [])):
                    prof[pid] = dict(b or {"heat": None, "heat_n": 0, "mpg_roster": 0.0, "start_rate": 0.0, "nameI": la.get("nameI")},
                                     mpg_ref=max((b or {}).get("mpg_roster", 0.0), (la or {}).get("mpg_roster", 0.0)))
            a = live.analyze(tri, live_rec, el, period, margin, prof, exp, set(outs[tri]))
            teams[tri]["live"] = a
            rows = {r["pid"]: r for r in a["rows"]}
            for p in teams[tri]["_in"].players:
                r = rows.get(p.pid)
                if r:
                    p.played_min, p.pts, p.pf, p.oncourt = r["min"], r["pts"], r["pf"], r["on"]
            # live absence rule: a usual starter with 0 minutes after minute 6, or anyone with 0 minutes at halftime,
            # is treated as out for the rest of the game; expected minutes are re-spread and the availability shift moves
            absent = []
            for p in teams[tri]["_in"].players:
                if p.out or p.played_min > 0 or p.oncourt or p.full_min <= 0:
                    continue
                if (p.starter and el >= 360) or el >= 1440:
                    absent.append(p)
            if absent:
                base = {p.pid: p.full_min for p in teams[tri]["_in"].players}
                gone = {p.pid for p in teams[tri]["_in"].players if p.out} | {p.pid for p in absent}
                ex = profiles.expected_minutes(base, gone)
                for p in teams[tri]["_in"].players:
                    p.exp_min = ex.get(p.pid, (p.exp_min, 0))[0]
                    if p.pid in gone:
                        p.out = True
                for p in absent:
                    a["alerts"].append({"kind": "absent", "pid": p.pid,
                                        "text": f"{p.name}: no minutes by {int(el // 60)}' (usual {p.full_min:.0f}); MCS treats him as out"})
            # a player in the game but not on the profile roster (call-up, new signing)
            known = {p.pid for p in teams[tri]["_in"].players}
            for pid, r in rows.items():
                if pid not in known:
                    teams[tri]["_in"].players.append(mcs.PlayerIn(pid=pid, name=r["name"], exp_min=0.0, full_min=0.0,
                                                                  played_min=r["min"], pts=r["pts"], pf=r["pf"], oncourt=r["on"]))
    sim = None
    if g.get("status") != 3:
        sim = mcs.simulate(teams[home]["_in"], teams[away]["_in"], ctx.lg, params, live=live_in, n=n_sims, lines=lines, seed=seed)
    k_mid = (kalshi or {}).get("mid")
    ref_mkt = k_mid if (k_mid is not None and g.get("status") == 2) else ((pred or {}).get("kalshi_tip") if pred else None)
    if ref_mkt is None and k_mid is not None:
        ref_mkt = k_mid
    edge = None
    if sim and ref_mkt is not None:
        edge = {"vs": "kalshi live mid" if g.get("status") == 2 and k_mid is not None else "kalshi",
                "market_home": round(ref_mkt, 4), "mcs_home": sim["p_home"], "edge_home": round(sim["p_home"] - ref_mkt, 4)}
    if sim and pred and pred.get("models") is not None:
        edge = dict(edge or {}, models_home=pred["models"], mcs_minus_models=round(sim["p_home"] - pred["models"], 4))
    for tri in teams:
        teams[tri].pop("_in")
        teams[tri].pop("_basis")
    return {**g, "teams": teams, "state": state, "mcs": sim, "kalshi": kalshi, "predictions": pred, "edge": edge,
            "news_source": news_src, "lines": lines}


ALT_SIMS = 1500


def game_view(ctx: Context, g: dict, *, windows: tuple | None = None, n_sims: int = 4000, **kw) -> dict:
    """The default window ("cur": this season) at full simulation count, plus every other data window
    (`windows`, default all of WINDOWS) under out["windows"][key]: teams, MCS and the market gap, so the page's
    window selector changes every average, depth figure and simulator input together."""
    out = _view(ctx, g, window=DEFAULT_WINDOW, n_sims=n_sims, **kw)
    out["window"] = DEFAULT_WINDOW
    alt = {}
    for w in (windows if windows is not None else [k for k in WINDOWS if k != DEFAULT_WINDOW]):
        v = _view(ctx, g, window=w, n_sims=ALT_SIMS, **kw)
        if v.get("mcs"):
            v["mcs"].pop("params", None)
        alt[w] = {"teams": v["teams"], "mcs": v["mcs"], "edge": v["edge"]}
    out["windows"] = alt
    out["window_labels"] = WINDOWS
    return out

