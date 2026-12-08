"""Point-in-time college game state and the THREE decision checkpoints of SM V1 (spec §2): pregame, halftime, first OBSERVED 2H media timeout.

Canonical ids: ESPN game_id / team_id / athlete_id strings (the STRYKE-NCAAB spine); Kalshi tickers map to ESPN game ids through the archive registry
(kalshi_archive.load_mapping). Non-D-I: a team with no D-I conference in the store (games.home_conf_id / away_conf_id NULL) is a NON-D-I opponent. They are
declared, never dropped silently: `game_class` = D1_VS_D1 | D1_VS_NONDI, and coverage / evaluation report the two classes separately (ratings: a non-D-I
opponent is pooled into one 'non-D-I' prior, never rated individually; that rule is the model session's, this module only labels).

Events come from `plays` (ESPN play-by-play, one row per play, `seq` = position in ESPN's list, `play_id` unique id, `wallclock_ns` = provider event time).
  Dedup:    key = play_id (else seq); a repeated key is dropped (counted). The store keeps only the FINAL revision of each play, so corrections are invisible.
  Ordering: ESPN list order (`seq`) is canonical. Same-clock events keep list order (fouls, free throws, rebounds, substitutions as ESPN lists them);
            violations (clock rising inside a period, score falling) are counted per game, never silently re-sorted.
Replay bases (always labelled, `basis`):
  event_time               events up to a feed position, ordered by seq (a corrected archive: NOT what the live app knew).
  receipt_time_reconstructed  as above plus the rule receipt(e) = wallclock + RECEIPT_LAG_S <= receipt of the trigger event (lcommon.events.receipt_of); the store has
                           NO recorded first-receipt time for backfilled games, so this is a reconstruction, labelled as such. A true `received_ns` column in a play row
                           (live-forward capture) would be used as-is and the snapshot would say `pit_basis: recorded`.
Checkpoints:
  pregame    cutoff = tip - cutoff_h (default 12 h). No events. Records the latest timestamp of every input handed in (`inputs_ts`).
  halftime   first period-1 'End Period' play with a plausible state (clock 0 or null, scores present, non-decreasing). State = events with seq <= that play.
             Nothing from period 2 is read.
  media_2h   first period-2 'OfficialTVTimeOut' play = OBSERVED media timeout. SAME-CLOCK CONVENTION: the timeout play itself and every earlier-listed play
             (including plays at the same game clock listed BEFORE it) are included; plays at the same clock listed AFTER it are excluded
             (`same_clock_after_excluded` counts them). If the game has no observed OfficialTVTimeOut in period 2 the checkpoint is `unavailable`
             (never imputed). An INFERRED candidate (the first charged team timeout of the second half, which Rule 5-14.10.d converts into the media
             timeout, or a stoppage near a scheduled mark) is reported under `inferred_candidate` with media_kind 'inferred' and is NOT used as the decision state.
Every snapshot has a canonical sha256 over (checkpoint, basis, cutoff position, state) so a replay is checkable byte for byte.
Research only; submits nothing.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHECKPOINTS = ("pregame", "halftime", "media_2h")
BASES = ("event_time", "receipt_time_reconstructed")
CONVENTION = ("media_2h: first period-2 OfficialTVTimeOut; included = that play and every play listed before it (same-clock plays listed before it included, "
              "same-clock plays listed after it excluded)")
POST_CUTOFF_KEYS = ("events_excluded_after", "same_clock_after_excluded")   # known only AFTER the cutoff: reported, never hashed
MARKS = {"three_per_half": (15, 10, 5), "four_per_half": (16, 12, 8, 4)}


def _events():
    from lcommon import events as EV
    return EV


def dedup_order(plays: list[dict]) -> tuple[list[dict], dict]:
    """Drop repeated play ids (else seq), keep ESPN list order, count order violations."""
    seen, out, dups = set(), [], 0
    for p in sorted(plays, key=lambda r: int(r["seq"])):
        k = p.get("play_id") or ("seq", p["seq"])
        if k in seen:
            dups += 1
            continue
        seen.add(k)
        out.append(p)
    viol_clock = viol_score = stale = 0
    prev = None
    mh = ma = None         # running max of the listed scores
    for p in out:
        if prev is not None and p["period"] == prev["period"] and p.get("clock_seconds") is not None and prev.get("clock_seconds") is not None \
                and p["clock_seconds"] > prev["clock_seconds"] + 1e-9:
            viol_clock += 1
        if p.get("home_score") is not None and p.get("away_score") is not None:
            if mh is not None and (p["home_score"] < mh or p["away_score"] < ma):
                viol_score += 1                          # a listed score below an earlier one (counted, never re-sorted)
                if not p.get("scoring"):
                    stale += 1                           # ESPN lists non-scoring rows (substitutions, timeouts) with the score from BEFORE the last basket
            mh = p["home_score"] if mh is None else max(mh, p["home_score"])
            ma = p["away_score"] if ma is None else max(ma, p["away_score"])
        prev = p
    return out, {"n_events": len(out), "duplicates_dropped": dups, "clock_order_violations": viol_clock, "score_order_violations": viol_score, "stale_score_nonscoring_rows": stale}


def identify(plays: list[dict]) -> dict:
    """Trigger positions in a deduplicated, ordered play list. Returns {'halftime': {...}|None, 'media_2h': {...}|None, 'inferred_candidate': {...}|None}."""
    half = None
    for i, p in enumerate(plays):
        if p["type_text"] == "End Period" and int(p["period"]) == 1:
            ok = (p.get("clock_seconds") in (0, 0.0, None)) and p.get("home_score") is not None and p.get("away_score") is not None
            if ok and i > 0 and plays[i - 1].get("home_score") is not None:
                ok = p["home_score"] >= plays[i - 1]["home_score"] and p["away_score"] >= plays[i - 1]["away_score"]
            half = {"index": i, "seq": int(p["seq"]), "reliable": bool(ok), "reason": None if ok else "End Period state implausible (clock/score)"}
            break
    media = cand = None
    for i, p in enumerate(plays):
        if int(p["period"]) != 2:
            continue
        if p["type_text"] == "OfficialTVTimeOut":
            same_after = sum(1 for q in plays[i + 1:] if q["period"] == 2 and q.get("clock_seconds") == p.get("clock_seconds"))
            same_before = sum(1 for q in plays[:i] if q["period"] == 2 and q.get("clock_seconds") == p.get("clock_seconds"))
            media = {"index": i, "seq": int(p["seq"]), "clock_s": p.get("clock_seconds"), "kind": "observed", "same_clock_before_included": same_before,
                     "same_clock_after_excluded": same_after, "nearest_mark_min": min([m for fmt in MARKS.values() for m in fmt], key=lambda m: abs(m * 60 - (p.get("clock_seconds") or 0)))}
            break
        if cand is None and p["type_text"] in ("RegularTimeOut", "ShortTimeOut"):
            cand = {"index": i, "seq": int(p["seq"]), "clock_s": p.get("clock_seconds"), "kind": "inferred",
                    "why": "first charged timeout of the second half (Rule 5-14.10.d converts it to the media timeout); no OfficialTVTimeOut observed before it"}
    return {"halftime": half, "media_2h": media, "inferred_candidate": cand if media is None else None}


def state_upto(plays: list[dict], gid, home, away, upto_index: int, basis: str = "event_time"):
    """LiveState after plays[0..upto_index]; for the receipt basis also drops plays whose reconstructed receipt is after the trigger's."""
    EV = _events()
    b = EV.Builder(gid, home, away)
    trig_receipt = EV.receipt_of(plays[upto_index]) if basis == "receipt_time_reconstructed" else None
    excluded_late = 0
    for p in plays[: upto_index + 1]:
        if trig_receipt is not None and EV.receipt_of(p) > trig_receipt:
            excluded_late += 1
            continue
        b.feed(p)
    return b.snapshot(), excluded_late


SHOT_TYPES = ("JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot")


def box_possessions(plays: list[dict], home: str, away: str) -> dict:
    """Possessions in the BOX convention from plays: per team FGA - OREB + TOV + 0.475 FTA (rows: shot types, 'Offensive Rebound', 'Lost Ball Turnover',
    'MadeFreeThrow' = every FT attempt). Verified on 2026-27 (3 259 team-games): FGA 99.8 %, FTA 99.9 %, OREB 99.9 %, TOV 99.6 % equal to the box counts; 'Dead Ball Rebound'
    is NOT an offensive rebound. Fouls: box PF = PersonalFoul + Technical Foul rows (97.7 % exact per team-game). Quantity labelled as an ESTIMATE (the 0.475 is a convention)."""
    c = {str(home): dict(fga=0, oreb=0, tov=0, fta=0, pf=0), str(away): dict(fga=0, oreb=0, tov=0, fta=0, pf=0)}
    for p in plays:
        t = str(p.get("team_id"))
        if t not in c:
            continue
        ty = p["type_text"]
        if ty in SHOT_TYPES:
            c[t]["fga"] += 1
        elif ty == "Offensive Rebound":
            c[t]["oreb"] += 1
        elif ty == "Lost Ball Turnover":
            c[t]["tov"] += 1
        elif ty == "MadeFreeThrow":
            c[t]["fta"] += 1
        elif ty in ("PersonalFoul", "Technical Foul"):
            c[t]["pf"] += 1
    est = {k: v["fga"] - v["oreb"] + v["tov"] + 0.475 * v["fta"] for k, v in c.items()}
    return {"home": est[str(home)], "away": est[str(away)], "total": est[str(home)] + est[str(away)], "components": c,
            "formula": "fga - oreb + tov + 0.475*fta (box convention)"}


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def snapshot(game: dict, plays: list[dict], checkpoint: str, basis: str = "event_time", cutoff_h: float = 12.0, inputs_ts: dict | None = None) -> dict:
    """One reproducible decision snapshot. game = {gid, home, away, tip (datetime, UTC), date_et, neutral, game_class}. Never raises: unavailable carries a reason."""
    import datetime as dt
    assert checkpoint in CHECKPOINTS and basis in BASES
    gid = game["gid"]
    base = {"gid": gid, "checkpoint": checkpoint, "basis": basis, "game_class": game.get("game_class"), "neutral": game.get("neutral"), "date_et": game.get("date_et"),
            "pit_basis": "reconstructed" if basis != "event_time" or not any(p.get("receipt_ns") for p in plays) else "recorded",
            "decision_note": ("event-time replay of a corrected archive: not what the live application knew" if basis == "event_time" else
                              "receipt time reconstructed as wallclock + RECEIPT_LAG_S (no recorded first-receipt time in the store)")}
    if checkpoint == "pregame":
        cutoff = game["tip"] - dt.timedelta(hours=cutoff_h)
        body = {"cutoff": cutoff.isoformat(), "tip": game["tip"].isoformat(), "inputs_ts": inputs_ts or {}}
        return base | {"status": "ok", "decision": body, "state": None, "events_included": 0, "sha256": _sha({"c": checkpoint, "b": basis, "d": body}),
                       "latest_input_ts_note": "each input's latest timestamp is in decision.inputs_ts (supplied by the caller: coefficient train_through, availability known_through, market capture)"}
    plays, dd = dedup_order(plays)
    base["event_quality"] = dd
    ident = identify(plays)
    key = "halftime" if checkpoint == "halftime" else "media_2h"
    t = ident[key]
    if t is None or (checkpoint == "halftime" and not t["reliable"]):
        reason = ("no period-1 End Period play" if t is None else t["reason"]) if checkpoint == "halftime" else "no observed OfficialTVTimeOut in period 2"
        return base | {"status": "unavailable", "reason": reason, "inferred_candidate": ident["inferred_candidate"], "state": None, "events_included": 0,
                       "sha256": _sha({"c": checkpoint, "b": basis, "unavailable": reason})}
    st, late = state_upto(plays, gid, game["home"], game["away"], t["index"], basis)
    trig = plays[t["index"]]
    excluded_after = len(plays) - t["index"] - 1
    canon = st.canon()
    inc = plays[: t["index"] + 1]
    if basis == "receipt_time_reconstructed":
        EV = _events()
        tr = EV.receipt_of(plays[t["index"]])
        inc = [p for p in inc if EV.receipt_of(p) <= tr]
    hs = sum(int(p["score_value"]) for p in inc if p.get("scoring") and p.get("score_value") and str(p.get("team_id")) == str(game["home"]))
    as_ = sum(int(p["score_value"]) for p in inc if p.get("scoring") and p.get("score_value") and str(p.get("team_id")) == str(game["away"]))
    cols = [(p["home_score"], p["away_score"]) for p in (inc[:-1] if basis == "receipt_time_reconstructed" else inc) if p.get("home_score") is not None and p.get("away_score") is not None]
    ch, ca = (max(c[0] for c in cols), max(c[1] for c in cols)) if cols else (0, 0)
    # score = max(sum of INCLUDED scoring plays, highest listed score among INCLUDED rows before the trigger). The trigger row's own columns are never read
    # (receipt basis: they can carry points of plays the receipt rule dropped); a scoring play missing its flag is still recovered from the earlier rows.
    direct, swapped = abs(ch - hs) + abs(ca - as_), abs(ch - as_) + abs(ca - hs)
    if (swapped + 4 < direct) or ((ch == as_ and ch != hs) or (ca == hs and ca != as_)):           # the listed home/away columns match the scoring plays only when swapped: ESPN column defect in this game, trust the plays
        canon["home"], canon["away"] = hs, as_
        canon["score_source"] = "included_scoring_play_sum (listed columns swapped)"
    else:
        canon["home"], canon["away"] = max(hs, ch), max(as_, ca)
        canon["score_source"] = "max(included_scoring_play_sum, highest_listed_before_trigger)"
    unmapped = sum(1 for p in inc if p["type_text"] in ("PersonalFoul", "Technical Foul") and str(p.get("team_id")) not in (str(game["home"]), str(game["away"])))
    canon["possessions_box_convention"] = box_possessions(inc, game["home"], game["away"])   # pace input in the box convention; Builder poss_n is a different count (see reconcile)
    canon["team_fouls_unknown"] = unmapped                       # fouls whose team is not one of the two teams are NOT in team_fouls; the count is kept, never silently 0
    body = {"trigger_seq": t["seq"], "trigger_type": trig["type_text"], "period": trig["period"], "clock_s": trig.get("clock_seconds"),
            "event_time_ns": trig.get("wallclock_ns"), "events_included": t["index"] + 1 - late, "events_excluded_after": excluded_after,
            "excluded_by_receipt_rule": late}
    if checkpoint == "media_2h":
        body |= {"media_kind": "observed", "same_clock_before_included": t["same_clock_before_included"], "same_clock_after_excluded": t["same_clock_after_excluded"],
                 "nearest_scheduled_mark_min": t["nearest_mark_min"], "convention": CONVENTION}
    return base | {"status": "ok", "decision": body, "state": canon, "score": {"home": canon["home"], "away": canon["away"]},
                   "events_included": body["events_included"], "sha256": _sha({"c": checkpoint, "b": basis, "d": {k: v for k, v in body.items() if k not in POST_CUTOFF_KEYS}, "s": canon})}


# --------------------------------------------------------------------------- store access
PLAY_COLS = ("season, game_id, seq, play_id, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, home_score, away_score, wallclock_ns")


def _con(db):
    import duckdb
    return duckdb.connect(str(db), read_only=True)


def game_class(home_conf, away_conf) -> str:
    """D1_VS_D1 when both teams have a D-I conference in the store; otherwise D1_VS_NONDI (one team has none) or NONDI_VS_NONDI."""
    h, a = home_conf is not None, away_conf is not None
    return "D1_VS_D1" if h and a else ("NONDI_VS_NONDI" if not h and not a else "D1_VS_NONDI")


def load_game(db, gid: str) -> tuple[dict, list[dict]]:
    import datetime as dt
    con = _con(db)
    try:
        g = con.execute("SELECT game_id, season, date_utc, date_et, neutral_site, home_team_id, away_team_id, home_score, away_score, home_conf_id, away_conf_id, periods, completed "
                        "FROM games WHERE game_id = ?", [str(gid)]).fetchone()
        if g is None:
            raise KeyError(gid)
        cur = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [str(gid)])
        cols = [d[0] for d in cur.description]
        plays = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        con.close()
    tip = g[2].replace(tzinfo=dt.timezone.utc)
    game = {"gid": str(g[0]), "season": g[1], "tip": tip, "date_et": str(g[3]), "neutral": bool(g[4]), "home": str(g[5]), "away": str(g[6]),
            "final": {"home": g[7], "away": g[8]}, "game_class": game_class(g[9], g[10]), "periods": g[11], "completed": bool(g[12])}
    return game, plays


def snapshots_for(db, gid: str, basis: str = "event_time", cutoff_h: float = 12.0, inputs_ts: dict | None = None) -> dict:
    game, plays = load_game(db, gid)
    return {"game": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in game.items()},
            "snapshots": {c: snapshot(game, plays, c, basis, cutoff_h, inputs_ts) for c in CHECKPOINTS}}


# --------------------------------------------------------------------------- reconciliation (per game)
def reconcile(db, season: str, limit: int | None = None):
    """Yield one reconciliation row per game with plays: checkpoint availability, replayed final score vs games / box, scoring-play sums,
    replayed possessions vs box possessions, box minutes vs 200 + 25 per OT, PersonalFoul counts vs box PF. Halftime scores cannot be reconciled against
    the box score (the store has no half splits): they are checked for internal consistency only (<= final, per-team monotone)."""
    EV = _events()
    con = _con(db)
    games = con.execute("SELECT game_id, date_et, date_utc, neutral_site, home_team_id, away_team_id, home_score, away_score, home_conf_id, away_conf_id, periods "
                        "FROM games WHERE season = ? AND completed AND home_score IS NOT NULL AND EXISTS (SELECT 1 FROM plays p WHERE p.game_id = games.game_id) ORDER BY date_utc",
                        [season]).fetchall()
    if limit:
        games = games[:limit]
    box = {}
    for r in con.execute("SELECT game_id, team_id, points, fga, fta, oreb, tov, pf FROM team_game WHERE season = ?", [season]).fetchall():
        box[(r[0], r[1])] = r[2:]
    mins = {}
    for r in con.execute("SELECT game_id, team_id, sum(minutes) FROM player_game WHERE season = ? GROUP BY 1, 2", [season]).fetchall():
        mins[(r[0], r[1])] = r[2]
    cur = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE season = ? ORDER BY game_id, seq", [season])
    cols = [d[0] for d in cur.description]

    def _rows():
        while True:
            batch = cur.fetchmany(50_000)
            if not batch:
                return
            yield from batch
    gidx = {g[0]: g for g in games}
    buf, cur_gid = [], None

    def flush(gid, rows):
        g = gidx.get(gid)
        if g is None or not rows:
            return None
        import datetime as dt
        game = {"gid": gid, "home": str(g[4]), "away": str(g[5]), "tip": g[2].replace(tzinfo=dt.timezone.utc), "date_et": str(g[1]), "neutral": bool(g[3]),
                "game_class": game_class(g[8], g[9])}
        nw = sum(1 for r in rows if r.get("wallclock_ns") is None)
        rows = [dict(r, wallclock_ns=r["wallclock_ns"] if r.get("wallclock_ns") is not None else 0) for r in rows]   # event replay does not need it; counted
        plays, dd = dedup_order(rows)
        ident = identify(plays)
        out = {"gid": gid, "season": season, "date_et": str(g[1]), "game_class": game["game_class"], "neutral": bool(g[3]), "periods": g[10], "n_events": dd["n_events"],
               "dups": dd["duplicates_dropped"], "clock_viol": dd["clock_order_violations"], "score_viol": dd["score_order_violations"], "null_wallclock": nw}
        for c, key in (("halftime", "halftime"), ("media_2h", "media_2h")):
            t = ident[key]
            out[c] = bool(t and (key != "halftime" or t["reliable"]))
        out["media_inferred_only"] = bool(ident["inferred_candidate"])
        b = EV.Builder(gid, game["home"], game["away"])
        ht_state = None
        for i, p in enumerate(plays):
            b.feed(p)
            if ident["halftime"] and i == ident["halftime"]["index"]:
                ht_state = b.snapshot()
        fin = b.snapshot()
        out["final_replay_vs_games"] = (fin.home == g[6] and fin.away == g[7])
        last = plays[-1]
        out["last_play_score_vs_games"] = (last.get("home_score") == g[6] and last.get("away_score") == g[7])
        tg_h, tg_a = box.get((gid, str(g[4]))), box.get((gid, str(g[5])))
        out["box_points_vs_games"] = bool(tg_h and tg_a and tg_h[0] == g[6] and tg_a[0] == g[7])
        sc = [0, 0]
        for p in plays:
            if p.get("scoring") and p.get("score_value"):
                sc[0 if str(p["team_id"]) == game["home"] else 1] += int(p["score_value"])
        out["scoring_play_sum_vs_games"] = (sc[0] == g[6] and sc[1] == g[7])
        if ht_state is not None:
            out["halftime_consistent"] = ht_state.home <= g[6] and ht_state.away <= g[7]
            out["halftime_home"], out["halftime_away"] = ht_state.home, ht_state.away
        bc = box_possessions(plays, game["home"], game["away"])
        out["pf_rows"] = bc["components"][game["home"]]["pf"] + bc["components"][game["away"]]["pf"]
        if tg_h and tg_a and all(v is not None for v in tg_h[1:] + tg_a[1:]):
            out["poss_conv"] = bc["total"]
            bp = [(x[1] - x[3] + x[4] + 0.475 * x[2]) for x in (tg_h, tg_a)]       # fga - oreb + tov + 0.475 fta
            out["poss_box"] = sum(bp)
            out["poss_replay"] = fin.poss_n[0] + fin.poss_n[1]
            out["pf_box"] = tg_h[5] + tg_a[5]
            out["pf_replay"] = sum(fin.player_fouls.values())
        m = [mins.get((gid, str(g[4]))), mins.get((gid, str(g[5])))]
        if all(x is not None for x in m):
            ot = max((g[10] or 2) - 2, 0)
            out["minutes_box"] = m
            out["minutes_expected"] = 200 + 25 * ot
        return out

    for r in _rows():
        d = dict(zip(cols, r))
        if d["game_id"] != cur_gid:
            res = flush(cur_gid, buf)
            if res:
                yield res
            cur_gid, buf = d["game_id"], []
        buf.append(d)
    res = flush(cur_gid, buf)
    if res:
        yield res
    con.close()
