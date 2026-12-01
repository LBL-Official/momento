#!/usr/bin/env /Users/user/Desktop/Momento-machine-v1/.venv-v1/bin/python
"""Read-only: web/stack_winner.json = pregame STACK (Elo-anchored ensemble, ADDENDUM_97) win probabilities for the games on the current slate (web/slate_data.json).
Run with the V1 venv python (pandas, numpy, duckdb): /Users/user/Desktop/Momento-machine-v1/.venv-v1/bin/python bin/stack_winner_data.py   (self-check: tests/test_stack_winner.py)

LABEL: STACK (Elo-anchored ensemble): dev evidence 2023-24, small margin over Elo (Brier +0.0042), one season/one split, test not a clean holdout; development grade. Never VERIFIED. No edge claim. No Kalshi price, no outcome, nothing filled.

Formula (the registered runner tools/v1/ensemble_stack_runner.py, frozen coefficients ENSEMBLE_STACK_COEFFS_FROZEN.json, no refit):
  logit p = logit E + a + b'*logit E + sum_k c_k*(logit Mk - logit E),  k in M5..M8;  logits clip at 1e-4 (runner EPS), p clipped to [1e-4, 1-1e-4].
  Missing member: the registered runner sets that member's deviation to 0 (it did so in the fit for the M6/M7 cold start: 81 / 156 of 1319 dev records). That rule is applied ONLY to M6 and M7 and is listed per game
  (members_zero_dev). M5 and M8 were present on all 1319 dev records, so the runner defines no rule for their absence: no imputation, STACK_NOT_AVAILABLE, E alone is served.
E (baseline), same machinery as the study (marketeval.devseasons Elo + 4-feature logistic fit on strictly EARLIER seasons; a result updates Elo only from tip + 4 h, as simquality_runner.elo_table):
  games = dev snapshot (<= 2023-24) + nba.sqlite 2024-25, 2025-26 (final) + stryke.duckdb 2026-27 regular final games + the not-yet-final 2026-27 schedule (tips only: they feed rest/back-to-back, never Elo).
Members: shadow_forecasts.sqlite (machine-prospective store, same file the Mac pushes to hz-1): the exact versions of the dev fit (M5 m5-hier-eb-1.0.0, M6 m6-stack-mlp-refit-1.0.0, M7 m7-rf-std-ha-1.0.0,
  M8 m8-refit-three_game_weighted-int-1.0.0), latest status=forecast row recorded strictly before the tip (a post-tip row is never used)."""
import hashlib, json, math, os, sqlite3, sys, time, warnings

warnings.filterwarnings("ignore")

HERE = os.path.dirname(os.path.abspath(__file__))
V1 = os.environ.get("STACK_V1_ROOT", "/Users/user/Desktop/Momento-machine-v1")
OUT = os.path.join(HERE, "..", "web", "stack_winner.json")
SLATE = os.path.join(HERE, "..", "web", "slate_data.json")
COEFFS = os.path.join(V1, "docs/v1/evidence/heavy_rows/simquality/ENSEMBLE_STACK_COEFFS_FROZEN.json")
NBA_SQLITE = os.path.expanduser("~/MomentoArchive/rotations/data/nba.sqlite")
STRYKE = os.path.expanduser("~/MomentoArchive/stryke-local-2026-11-30/stryke.duckdb")   # 2026-11-17 dir vanished 2026-11-30; copy = hz-1 slim copy (mtime 2026-11-29 09:25Z)
SCHEDULE = os.path.expanduser("~/MomentoArchive/stryke-local-2026-11-30/schedule_v2.json")
SIDECAR = os.path.expanduser("~/MomentoArchive/stryke-local-2026-11-30/results_sidecar.json")   # ESPN finals for dates after the duckdb (bin/stack_winner_sidecar.py)
SHADOW = os.path.expanduser("~/MomentoArchive/machine-prospective/store/shadow_forecasts.sqlite")
CACHE = os.path.expanduser("~/MomentoArchive/machine-feeds/stack_winner_games_cache.json")
SEASON, EPS, LAG_H = "2026-27", 1e-4, 4.0
MEMBERS = ("M5", "M6", "M7", "M8")
VERSIONS = {"M5": "m5-hier-eb-1.0.0", "M6": "m6-stack-mlp-refit-1.0.0", "M7": "m7-rf-std-ha-1.0.0", "M8": "m8-refit-three_game_weighted-int-1.0.0"}
ZERO_DEV_OK = ("M6", "M7")   # the registered runner's missing-member rule was exercised (cold start) for these only
LABEL = ("STACK (Elo-anchored ensemble): dev evidence 2023-24, small margin over Elo (Brier +0.0042), one season/one split, test not a clean holdout; development grade")
STYPES = ("regular", "playoffs", "playin", "cup")


def logit(p):
    p = min(max(p, EPS), 1 - EPS)
    return math.log(p / (1 - p))


def sigmoid(z):
    z = min(max(z, -30.0), 30.0)
    return 1 / (1 + math.exp(-z))


def stack_p(pE, members, coef):
    """members: {M: p_home or None}. Scalar twin of ensemble_stack_runner.design()+sigmoid()+clip; returns (p, members_zero_dev)."""
    lE = logit(pE)
    z = lE + coef["intercept"] + coef["b_prime_logitE"] * lE
    zero = []
    for m in MEMBERS:
        v = members.get(m)
        if v is None:
            zero.append(m)
        else:
            z += coef["c_" + m] * (logit(v) - lE)
    return min(max(sigmoid(z), EPS), 1 - EPS), zero


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def utc(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def slate_games(path=SLATE):
    out = []
    for g in json.load(open(path)).get("games", []):
        tip = g.get("tip_ns")
        tip = utc(tip / 1e9) if tip else g.get("cutoff_utc")
        out.append({"gid": str(g["gid"]), "away": g["away"], "home": g["home"], "tip": tip})
    return out


def final_2627(stryke, sqlite_path):
    """2026-27 regular final games: stryke.duckdb copy (read-only); if another process holds its lock, the last successful read (small cache file); otherwise raise (every game NO_E, never a stale-results E). -> (df, (max_date, max_known_at), source label)"""
    import pandas as pd, duckdb
    cols = ["gid", "season", "stype", "date", "tip", "home", "away", "home_pts", "away_pts"]
    for _ in range(3):
        try:
            d = duckdb.connect(stryke, read_only=True)
            r = d.execute("select gid,season,stype,cast(date as varchar),cast(tip as varchar),home,away,home_pts,away_pts from games where season=? and stype='regular' and final and home_pts is not null", [SEASON]).fetchdf()
            mx = d.execute("select cast(max(date) as varchar), cast(max(known_at) as varchar) from games where season=? and stype='regular' and final", [SEASON]).fetchone()
            d.close(); r.columns = cols
            try:
                tmp = CACHE + ".tmp"; json.dump({"saved_utc": utc(time.time()), "max": list(mx), "rows": r.values.tolist()}, open(tmp, "w")); os.replace(tmp, CACHE)
            except OSError:
                pass
            return r, mx, "stryke.duckdb (live read)"
        except Exception:
            time.sleep(0.4)
    try:
        c = json.load(open(CACHE)); r = pd.DataFrame(c["rows"], columns=cols)
        return r, tuple(c["max"]), "cache of the last stryke.duckdb read at " + c["saved_utc"] + " (duckdb locked by another process)"
    except (OSError, ValueError, KeyError):
        pass
    raise RuntimeError("stryke.duckdb locked by another process and no cache yet: 2026-27 results unavailable (the NBA sqlite is stale since 2026-11-11 and is deliberately not used for 2026-27)")


ESPN_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates="
ESPN_ABBR = {"SA": "SAS", "UTAH": "UTA", "NY": "NYK", "NO": "NOP", "GS": "GSW", "WSH": "WAS"}
SIDECAR_MAX_AGE_S, ATTEMPT_MIN_GAP_S, MAX_REQ, REQ_TIMEOUT = 600, 120, 6, 8


def _espn_get(url):
    import urllib.request
    return json.load(urllib.request.urlopen(url, timeout=REQ_TIMEOUT))


def refresh_sidecar(sidecar, sched, last_date, fetch=None, now=None, force=False):
    """Keep the ESPN results sidecar fresh. If its fetched_utc is older than 10 min: fetch the ESPN scoreboard for every US-Eastern date from last_date (duckdb last result) through today (<= 6 requests),
    keep FINAL regular-season games only (STATUS_FINAL and completed; never in-progress), map to gid via the schedule (home+away tricode, start within 90 min), write atomically.
    known_at rule (applied in games_frame): ESPN game start time + 4 h, identical to the duckdb rows (tip + 4 h). Any failure keeps the old sidecar untouched.
    -> {"sidecar_error", "sidecar_stale_since", "sidecar_fetched_utc", "sidecar_refreshed"}"""
    import datetime as dt
    fetch = fetch or _espn_get; now = now if now is not None else time.time()
    old = {}
    try:
        old = json.load(open(sidecar))
    except (OSError, ValueError):
        pass
    ft = old.get("fetched_utc")
    def age(t):
        return now - dt.datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    st = {"sidecar_error": None, "sidecar_stale_since": None, "sidecar_fetched_utc": ft, "sidecar_refreshed": False}
    if not force and ft and age(ft) < SIDECAR_MAX_AGE_S:
        return st
    attempt = os.path.join(os.path.dirname(sidecar), "results_sidecar_attempt.json")
    try:
        a = json.load(open(attempt))
        if not force and a.get("error") and age(a["attempt_utc"]) < ATTEMPT_MIN_GAP_S:   # do not hammer a failing source on every run
            st.update(sidecar_error=a["error"], sidecar_stale_since=ft or a["attempt_utc"]); return st
    except (OSError, ValueError, KeyError):
        pass
    err = None; games = dict(old.get("games", {})); dates_f = dict(old.get("fetched_utc_by_date", {})); unmapped = []
    try:
        et = lambda t: (dt.datetime.fromtimestamp(t, dt.timezone.utc) - dt.timedelta(hours=5)).date()   # US-Eastern calendar day (EST in Nov-Mar; ESPN scoreboard days run to ~ET morning)
        d0, d1 = dt.date.fromisoformat(str(last_date)[:10]), et(now)
        days = [d0 + dt.timedelta(n) for n in range((d1 - d0).days + 1)][-MAX_REQ:]
        if (d1 - d0).days + 1 > MAX_REQ:
            err = f"gap longer than {MAX_REQ} days since last result {last_date}: only the latest {MAX_REQ} dates fetched"
        sm = {}
        for gd in json.load(open(sched)).get("gameDates", []):
            for x in gd.get("games", []):
                if x["gameId"].startswith("00226"):
                    sm.setdefault((x["homeTeam"]["teamTricode"], x["awayTeam"]["teamTricode"]), []).append((x["gameId"], x["gameDateTimeUTC"]))
        fresh, stamp = {}, utc(now)
        for d in days:
            ds = d.strftime("%Y%m%d"); j = fetch(ESPN_URL + ds)
            for e in j["events"]:
                c = e["competitions"][0]; t = c["status"]["type"]
                if not t.get("completed") or t.get("name") != "STATUS_FINAL" or e.get("season", {}).get("slug") != "regular-season":
                    continue
                co = {x["homeAway"]: x for x in c["competitors"]}
                h, a_ = (ESPN_ABBR.get(co[k]["team"]["abbreviation"], co[k]["team"]["abbreviation"]) for k in ("home", "away"))
                start = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
                m = [g for g in sm.get((h, a_), []) if abs((dt.datetime.fromisoformat(g[1].replace("Z", "+00:00")) - start).total_seconds()) < 5400]
                if len(m) != 1:
                    unmapped.append([ds, h, a_, e["date"]]); continue
                fresh[m[0][0]] = {"gid": m[0][0], "espn_id": e["id"], "espn_date": ds, "tip_utc": e["date"], "home": h, "away": a_, "home_pts": int(co["home"]["score"]), "away_pts": int(co["away"]["score"]), "status": t["name"]}
            dates_f[ds] = stamp
        games.update(fresh)
        out = {"source": "ESPN site.api scoreboard (public), final regular-season games only", "url_template": ESPN_URL + "YYYYMMDD", "fetched_utc": stamp, "fetched_utc_by_date": dates_f,
               "known_at_rule": "ESPN game start time + 4 h (same as duckdb rows: tip + 4 h)", "unmapped": unmapped, "n_games": len(games), "games": dict(sorted(games.items()))}
        tmp = sidecar + ".tmp"; json.dump(out, open(tmp, "w"), indent=1); os.replace(tmp, sidecar)
        st.update(sidecar_fetched_utc=stamp, sidecar_refreshed=True, sidecar_error=err, sidecar_stale_since=None)
        try: os.remove(attempt)
        except OSError: pass
    except Exception as ex:   # keep the old sidecar; never fabricate
        msg = f"{type(ex).__name__}: {ex}"[:200]
        st.update(sidecar_error=msg, sidecar_stale_since=ft or utc(now))
        try: json.dump({"attempt_utc": utc(now), "error": msg}, open(attempt, "w"))
        except OSError: pass
    return st


def games_frame(slate, stryke=STRYKE, sched=SCHEDULE, sqlite_path=NBA_SQLITE, extra_seasons=("2024-25", "2025-26"), sidecar=SIDECAR, refresh=True, fetch=None, now=None):
    """The game table the study's Elo is built from, extended with 2026-27 (see module doc). Returns (DataFrame, coverage dict)."""
    import pandas as pd, duckdb
    sys.path.insert(0, os.path.join(V1, "machine", "marketeval"))
    from marketeval import devseasons as D
    g = D.load_games()
    c = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    q = ",".join("'%s'" % s for s in extra_seasons)
    s = pd.read_sql("select gid,season,stype,date,tip,home,away,home_pts,away_pts from games where status=3 and season in (%s) and stype in ('regular','playoffs','playin','cup') and home_pts is not null" % q, c)
    c.close()
    s["tip"] = pd.to_datetime(s["tip"], utc=True)
    s["known_at"] = s["tip"] + pd.Timedelta(hours=LAG_H)
    r, mx, src = final_2627(stryke, sqlite_path)
    r["tip"] = pd.to_datetime(r["tip"], utc=True)
    r["known_at"] = r["tip"] + pd.Timedelta(hours=LAG_H)
    side_dates = []
    sst = refresh_sidecar(sidecar, sched, mx[0], fetch=fetch, now=now) if (sidecar and refresh) else {}
    if sidecar and os.path.exists(sidecar):   # final 2026-27 regular results after the duckdb's last result; gids the duckdb already has win; Elo definition unchanged (known_at = tip + 4 h)
        sc = json.load(open(sidecar)); have = set(r.gid); rows = []
        for gid, x in sc.get("games", {}).items():
            if gid in have or x.get("status") != "STATUS_FINAL" or not gid.startswith("00226"):
                continue
            t = pd.Timestamp(x["tip_utc"])
            rows.append({"gid": gid, "season": SEASON, "stype": "regular", "date": str(t.tz_convert("America/Los_Angeles").date()), "tip": t, "home": x["home"], "away": x["away"],
                         "home_pts": float(x["home_pts"]), "away_pts": float(x["away_pts"]), "known_at": t + pd.Timedelta(hours=LAG_H)})
            side_dates.append(str(t.tz_convert("America/Los_Angeles").date()))
        if rows:
            r = pd.concat([r, pd.DataFrame(rows)], ignore_index=True)
    n_side = len(side_dates)
    done = set(r.gid)
    tips = {x["gid"]: x for x in slate}
    horizon = max(pd.Timestamp(x["tip"]) for x in slate) if slate else pd.Timestamp.now(tz="UTC")
    pend = {}
    if os.path.exists(sched):
        for gd in json.load(open(sched)).get("gameDates", []):
            for x in gd.get("games", []):
                gid = x["gameId"]
                if not gid.startswith("00226") or gid in done:
                    continue
                t = pd.Timestamp(x["gameDateTimeUTC"])
                if t <= horizon:
                    pend[gid] = (x["homeTeam"]["teamTricode"], x["awayTeam"]["teamTricode"], t)
    for gid, x in tips.items():
        if gid not in done:
            pend[gid] = (x["home"], x["away"], pd.Timestamp(x["tip"]))
    p = pd.DataFrame([{"gid": k, "season": SEASON, "stype": "regular", "date": str(v[2].date()), "tip": v[2], "home": v[0], "away": v[1], "home_pts": float("nan"), "away_pts": float("nan"), "known_at": pd.NaT} for k, v in pend.items()])
    allg = pd.concat([g, s, r, p], ignore_index=True).sort_values(["tip", "gid"]).reset_index(drop=True)
    cov = {"games_2026_27_final_used": int(len(r)), "games_2026_27_source": src, "max_final_date": str(mx[0]), "max_known_at": str(mx[1]), **sst, "sidecar_games_added": n_side, "sidecar_dates_added": sorted(set(side_dates)), "sidecar_file": sidecar if n_side else None, "pending_schedule_games_in_rest_only": int(len(p)),
           "result_lag_h": LAG_H, "completed_gids": sorted(done)}
    return allg, cov


def elo_E(allg, season=SEASON):
    from marketeval import devseasons as D
    f = D.build_features(allg)
    ev = D.season_models(f, season)
    return ev, f.attrs, ev.attrs


def members_for(slate, path=SHADOW):
    """{gid: {M: {p, recorded_at, info_cutoff_utc, version} or None}} : latest status=forecast row recorded strictly before the tip."""
    res = {x["gid"]: {m: None for m in MEMBERS} for x in slate}
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return res, None
    try:
        for x in slate:
            for m in MEMBERS:
                row = c.execute("select p_home,recorded_at,info_cutoff_utc,model_version from forecasts where gid=? and model_family=? and model_version=? and status='forecast' and p_home is not null "
                                "and julianday(recorded_at) < julianday(?) order by id desc limit 1", (x["gid"], m, VERSIONS[m], x["tip"])).fetchone()
                if row:
                    res[x["gid"]][m] = {"p": row[0], "recorded_at": row[1], "info_cutoff_utc": row[2], "version": row[3]}
        newest = c.execute("select max(recorded_at) from forecasts").fetchone()[0]
    except sqlite3.Error:
        newest = None
    c.close()
    return res, newest


def make(slate=None, now=None):
    t0 = time.time()
    slate = slate if slate is not None else slate_games()
    coefs = json.load(open(COEFFS))["fits"]["STACK"]["coefficients"]
    out = {"built_utc": utc(now or time.time()), "label": LABEL, "grade": "development", "verified": False, "claim": "none: no edge claim, no price, no outcome; nothing filled",
           "formula": "logit p = logit E + a + b'*logit E + sum_k c_k*(logit Mk - logit E), k=M5..M8; frozen coefficients, no refit; missing M6/M7 -> deviation 0 (registered runner rule); missing M5/M8 -> STACK_NOT_AVAILABLE, E served",
           "coefficients": {k: coefs[k] for k in sorted(coefs)}, "coefficients_sha256": sha256(COEFFS), "coefficients_file": os.path.relpath(COEFFS, V1), "addendum": "ADDENDUM_97_ensemble_stack_elo_anchored",
           "dev_evidence": {"season": "2023-24", "n_test": 520, "split": "later 40% by date", "brier_gain_vs_E": 0.0042, "brier_gain_ci95": [0.0007, 0.0075], "logloss_gain_vs_E": 0.0103, "main_member": "M5 (coef +0.30)",
                            "caveat": "not a clean holdout (verdicts read before registration); one season, one split; small margin"},
           "member_versions": VERSIONS, "games": {}}
    if not slate:
        out["games_note"] = "no games on slate"
        return out
    mem, newest = members_for(slate)
    out["sources"] = {"members": SHADOW, "members_newest_recorded_at": newest, "nba_sqlite_2024_26": NBA_SQLITE, "nba_sqlite_mtime_utc": utc(os.path.getmtime(NBA_SQLITE)),
                      "stryke_2026_27": STRYKE, "stryke_mtime_utc": utc(os.path.getmtime(STRYKE)), "stryke_copy_origin": "hz-1 /home/momento-grid/MomentoArchive/stryke-local-2026-11-17/ (mtime 2026-11-29T09:25Z), pulled 2026-12-01 after the Mac dir vanished", "sidecar": SIDECAR if os.path.exists(SIDECAR) else None, "schedule": SCHEDULE, "slate": "web/slate_data.json"}
    E, cov, fit_n = {}, {}, None
    try:
        allg, cov = games_frame(slate)
        ev, _, att = elo_E(allg)
        E = {r.gid: r for r in ev.itertuples()}
        fit_n = att.get("fit_n")
        import pandas as pd
        fin = allg[allg.known_at.notna() & (allg.season == SEASON)]
        pe_err = None
    except Exception as e:  # E not computable: every game NO_E
        pe_err = f"{type(e).__name__}: {e}"[:200]
        fin = None
    completed = set(cov.get("completed_gids", []))
    out["e_source"] = {"description": "marketeval.devseasons Elo + 4-feature logistic fit on strictly earlier seasons (study machinery); 2026-27 results from stryke.duckdb copy",
                       "logistic_fit_rows": fit_n, "error": pe_err, **{k: v for k, v in cov.items() if k != "completed_gids"},
                       "coverage_note": "2026-27 final games through max_final_date; results after that (e.g. today's finished games) are NOT in Elo until the copy is refreshed; the NBA sqlite store is stale since 2026-11-11 and is used only for 2024-25/2025-26"}
    for x in slate:
        gid = x["gid"]; r = E.get(gid); m = mem[gid]
        rec = {"gid": gid, "away": x["away"], "home": x["home"], "tip": x["tip"], "p_home_stack": None, "p_home_E": None, "p_home_serve": None, "serve": None,
               "members": {k: (None if m[k] is None else {"p_home": m[k]["p"], "known_at": m[k]["recorded_at"], "info_cutoff_utc": m[k]["info_cutoff_utc"], "version": m[k]["version"]}) for k in MEMBERS},
               "members_zero_dev": [], "missing_members": [k for k in MEMBERS if m[k] is None], "status": None, "stack_status": None}
        if r is None:
            rec["status"] = "NO_E"; rec["stack_status"] = "STACK_NOT_AVAILABLE: no Elo baseline (E) for this game"
        else:
            pE = float(r.p_E); rec["p_home_E"] = round(pE, 6)
            rec["E_inputs"] = {"elo_home": round(float(r.elo_h), 2), "elo_away": round(float(r.elo_a), 2), "rest_home": int(r.rest_h), "rest_away": int(r.rest_a), "b2b_home": int(r.b2b_h), "b2b_away": int(r.b2b_a),
                               "completed_2026_27_in_elo": int(((fin.known_at <= r.tip) & fin.gid.isin(completed)).sum()) if fin is not None else None,
                               "scheduled_before_tip_without_result": sorted(a for a in set(allg[(allg.season == SEASON) & (allg.tip < r.tip)].gid) - completed)[:12] if fin is not None else None}
            need = [k for k in MEMBERS if m[k] is None and k not in ZERO_DEV_OK]
            if need:
                rec["status"] = "NO_MEMBERS"; rec["stack_status"] = "STACK_NOT_AVAILABLE: member missing (" + ",".join(need) + ")"
                rec["p_home_serve"], rec["serve"] = rec["p_home_E"], "E"
            else:
                p, zero = stack_p(pE, {k: (m[k]["p"] if m[k] else None) for k in MEMBERS}, coefs)
                rec["p_home_stack"] = round(p, 6); rec["members_zero_dev"] = zero
                rec["status"] = "OK"; rec["stack_status"] = "OK" + (f" (members {','.join(zero)} absent: deviation 0 per registered runner rule)" if zero else "")
                rec["p_home_serve"], rec["serve"] = rec["p_home_stack"], "STACK"
        out["games"][gid] = rec
    out["n_games"] = len(out["games"]); out["status_counts"] = {s: sum(1 for g in out["games"].values() if g["status"] == s) for s in ("OK", "NO_E", "NO_MEMBERS")}
    out["elapsed_s"] = round(time.time() - t0, 2)
    return out


def write(obj, path=OUT):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


if __name__ == "__main__":
    o = make(); write(o)
    print("stack_winner:", o.get("n_games"), "games", o.get("status_counts"), o.get("elapsed_s"), "s", os.path.getsize(OUT), "bytes")
