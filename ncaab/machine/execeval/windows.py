"""Step 1 of the execution evaluation: per mapped NCAAB game, the halftime -> first-2H-media-timeout window in the archive host clock.
halftime_ns  = first_seen_ns of the 'End Period' play with period=1   (receipt time of the end of the first half)
media_ns     = first_seen_ns of the first period-2 'OfficialTVTimeOut' play (receipt time of the first 2H media timeout)
Inputs: espn_plays parquet + registry/games json pulled read-only from the archive (see docs/EXECUTION_EVAL.md). Output: windows.json."""
import duckdb, glob, json, sys, pathlib
RAW = pathlib.Path(sys.argv[1]); OUT = pathlib.Path(sys.argv[2])
m = {}
for f in sorted(glob.glob(str(RAW / "registry/games/*.json"))):
    d = json.load(open(f))
    for g in d["games"]:
        if g.get("sport") == "NCAAB" and g.get("espn_game_id") and len(g.get("tickers") or []) == 2:
            m[str(g["espn_game_id"])] = {**g, "schedule_date": d["schedule_date"]}          # later registry file wins
con = duckdb.connect(); con.execute("set memory_limit='1GB'"); con.execute("set threads=2")
ep = glob.glob(str(RAW / "espn_plays/*/*/*.parquet"))
q = f"""select espn_game_id,
 min(first_seen_ns) filter (where type_text='End Period' and period=1) halftime_ns,
 min(first_seen_ns) filter (where type_text='OfficialTVTimeOut' and period=2) media_ns,
 min(first_seen_ns) filter (where period=2) h2_first_play_ns,
 min(first_seen_ns) filter (where period=1) h1_first_play_ns,
 arg_min(prev_poll_ns, first_seen_ns) filter (where type_text='End Period' and period=1) ht_prev_poll_ns,
 arg_min(prev_poll_ns, first_seen_ns) filter (where type_text='OfficialTVTimeOut' and period=2) media_prev_poll_ns,
 count(*) n_plays,
 arg_max(score_home, sequence) filter (where type_text='End Game') fin_home,
 arg_max(score_away, sequence) filter (where type_text='End Game') fin_away,
 arg_max(score_home, sequence) filter (where type_text='End Period' and period=1) ht_home,
 arg_max(score_away, sequence) filter (where type_text='End Period' and period=1) ht_away,
 arg_min(score_home, first_seen_ns) filter (where type_text='OfficialTVTimeOut' and period=2) m_home,
 arg_min(score_away, first_seen_ns) filter (where type_text='OfficialTVTimeOut' and period=2) m_away
 from read_parquet({ep!r}) group by 1"""
rows = con.execute(q).fetchall(); cols = [c[0] for c in con.description]
out = []
for r in rows:
    d = dict(zip(cols, r)); gid = d["espn_game_id"]
    if gid not in m: continue
    g = m[gid]
    sfx = lambda t: t.rsplit("-", 1)[-1]
    d.update(game_key=g["game_key"], home_code=g["home_code"], away_code=g["away_code"], schedule_date=g["schedule_date"],
             home_ticker=[t for t in g["tickers"] if sfx(t) == g["home_code"]][0], away_ticker=[t for t in g["tickers"] if sfx(t) == g["away_code"]][0],
             start=g.get("scheduled_start_utc"), p5=g.get("p5_vs_p5"), confidence=g.get("mapping_confidence"))
    out.append(d)
OUT.write_text(json.dumps(out, indent=0))
ok = [d for d in out if d["halftime_ns"] and d["media_ns"] and d["media_ns"] > d["halftime_ns"]]
print("mapped games with plays", len(out), "with halftime+2H media", len(ok))
