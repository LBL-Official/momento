// Historical Replay, Coverage, Model Comparison (walk-forward), Backtesting — point-in-time pages. Same visual system.
import { useEffect, useMemo, useState } from "react";
import { getJson, Meta, postJson } from "../api";
import { fmt, STYPE_LABEL } from "../format";
import { Abbr } from "./Stat";

const f4 = (v: any) => (v == null ? "—" : Number(v).toFixed(4));
const f3 = (v: any) => (v == null ? "—" : Number(v).toFixed(3));
function Section({ title, note, children }: { title: string; note?: React.ReactNode; children: React.ReactNode }) {
  return <div className="section"><div className="section-h"><h2>{title}</h2>{note && <span className="muted">{note}</span>}</div>{children}</div>;
}
const MODES: [string, string][] = [["completed_game", "completed-game (last event < cutoff)"], ["strict", "strict (finalization + 30 min ≤ cutoff)"], ["reconstructed_intragame", "reconstructed intragame"], ["retrospective", "retrospective (diagnostic)"]];

export function HistoryPage({ meta, sub }: { meta: Meta; sub: string }) {
  const tabs: [string, string][] = [["replay", "Historical Replay"], ["coverage", "Data Coverage"], ["models", "Model Comparison"], ["backtest", "Backtesting"]];
  const cur = tabs.some((t) => t[0] === sub) ? sub : "replay";
  return (
    <div>
      <div className="page-h"><h1>Historical</h1><span className="muted">point-in-time reconstruction from 2015-16 · nothing after the cutoff is used</span></div>
      <div className="tabs" style={{ position: "static" }}>{tabs.map(([k, l]) => <a key={k} href={`#/history/${k}`}><button className={cur === k ? "on" : ""}>{l}</button></a>)}</div>
      {cur === "replay" && <ReplayTab meta={meta} />}
      {cur === "coverage" && <CoverageTab />}
      {cur === "models" && <ModelsTab />}
      {cur === "backtest" && <BacktestTab />}
    </div>
  );
}

/** ISO offset of America/New_York on a calendar date (EST −05:00 / EDT −04:00), so the cutoff control is really ET. */
function etOffset(date: string): string {
  try {
    const tz = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", timeZoneName: "short" }).formatToParts(new Date(`${date}T12:00:00Z`)).find((p) => p.type === "timeZoneName")?.value;
    return tz === "EDT" ? "-04:00" : "-05:00";
  } catch { return "-05:00"; }
}

function ReplayTab({ meta }: { meta: Meta }) {
  const [date, setDate] = useState("2018-11-15");
  const [time, setTime] = useState("18:30");
  const [mode, setMode] = useState("completed_game");
  const [day, setDay] = useState<any>(null);
  const [gid, setGid] = useState<string | null>(null);
  const [tl, setTl] = useState<any>(null);
  const [idx, setIdx] = useState(0);
  const [res, setRes] = useState<any>(null);
  const [pre, setPre] = useState<any>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [err, setErr] = useState<string | null>(null);
  const [retro, setRetro] = useState(false);
  const cutoffIso = `${date}T${time}:00${etOffset(date)}`;
  useEffect(() => { setDay(null); getJson<any>("/api/historical/day", { date, cutoff: cutoffIso, mode }).then(setDay).catch((e) => setErr(e.message)); }, [date, time, mode]);
  useEffect(() => { if (!gid) { setTl(null); setRes(null); setPre(null); return; } setTl(null); setRes(null); getJson<any>(`/api/historical/replay/${gid}`).then((t) => { setTl(t); setIdx(0); }).catch((e) => setErr(e.message)); getJson<any>(`/api/historical/pregame/${gid}`, { mode: "completed_game", retrospective: retro }).then(setPre).catch(() => setPre(null)); }, [gid, retro]);
  const poss = tl?.possessions || [];
  const cur = poss[idx];
  useEffect(() => { if (!gid || !cur) return; const h = setTimeout(() => getJson<any>(`/api/historical/replay/${gid}`, { elapsed: cur.end_s, mode: mode === "completed_game" ? "reconstructed_intragame" : mode, retrospective: retro }).then(setRes).catch((e) => setErr(e.message)), 150); return () => clearTimeout(h); }, [gid, idx, mode, retro, cur?.end_s]);
  useEffect(() => { if (!playing) return; const h = setInterval(() => setIdx((i) => Math.min(poss.length - 1, i + 1)), 1600 / speed); return () => clearInterval(h); }, [playing, speed, poss.length]);
  const st = res?.state;
  const inf = res?.inference;
  const tm = (tri: string) => meta.teams.find((t) => t.tri === tri);
  return (
    <div>
      <div className="ctx">
        <label>Date <input type="date" min="2015-10-01" value={date} onChange={(e) => { setDate(e.target.value); setGid(null); }} /></label>
        <label>Time (ET) <input type="time" value={time} onChange={(e) => setTime(e.target.value)} /></label>
        <label>Integrity <select value={mode} onChange={(e) => setMode(e.target.value)}>{MODES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label><input type="checkbox" checked={retro} onChange={(e) => setRetro(e.target.checked)} /> retrospective bundle (diagnostic, labelled)</label>
        {day && <span className="small dim">{day.games_final_before_day} games final before this day · cutoff {fmt.time(day.cutoff)}</span>}
        {err && <span className="err">{err}</span>}
      </div>
      {day && (
        <Section title={`Games on ${fmt.dateLong(date)}`} note={<>{day.integrity.assumption} · certified zero-leakage: no (<Abbr id="pit_modes" label="why" />)</>}>
          {day.games.length === 0 ? <div className="mini">no stored games on this day (coverage tab shows imported seasons)</div> : (
            <table className="t"><thead><tr><th className="l">Game</th><th className="l">Tip (ET)</th><th className="l">Status at cutoff</th><th>Score</th><th className="l">Source</th><th className="l">Final known at (ET)</th><th /></tr></thead><tbody>
              {day.games.map((g: any) => <tr key={g.gid} className={gid === g.gid ? "" : ""}><td className="l">{tm(g.away)?.name || g.away} @ {tm(g.home)?.name || g.home} <span className="dim">{g.stype}</span></td><td className="l">{fmt.time(g.tip)}</td><td className="l"><span className={"tag " + (g.status_at_cutoff === "final_known" ? "official" : g.status_at_cutoff === "not_started" ? "projected" : "expected")}>{g.status_at_cutoff.replace(/_/g, " ")}</span></td>
                <td>{g.status_at_cutoff === "final_known" || mode === "retrospective" ? `${g.away_pts}–${g.home_pts}` : <span className="dim">hidden</span>}</td><td className="l mono small">{g.source_pbp?.split(":")[0]}</td><td className="l">{g.final_at ? fmt.time(g.final_at) : <span className="dim">unknown</span>}</td><td><button className="btn sm" onClick={() => setGid(g.gid)}>replay</button> <a className="btn sm" href={`#/q2/${g.gid}`}>Q2 readiness</a> <a className="btn sm" href={`#/team/${g.home}?season=${g.season}&stype=${g.stype}&as_of=${encodeURIComponent(cutoffIso)}&mode=${mode}`}>home board as-of</a></td></tr>)}
            </tbody></table>
          )}
        </Section>
      )}
      {gid && tl && (
        <Section title={`Replay ${gid}`} note={<>{poss.length} possessions · {tl.events.length} events · integrity: reconstructed intragame (event wallclock + 45 s latency)</>}>
          <div className="toolbar">
            <button className="btn sm" onClick={() => setIdx(0)}>⏮</button><button className="btn sm" onClick={() => setIdx((i) => Math.max(0, i - 1))}>prev poss</button>
            <button className={"btn sm" + (playing ? " on" : "")} onClick={() => setPlaying((p) => !p)}>{playing ? "pause" : "play"}</button><button className="btn sm" onClick={() => setIdx((i) => Math.min(poss.length - 1, i + 1))}>next poss</button>
            <div className="seg">{[1, 2, 4, 8].map((s) => <button key={s} className={speed === s ? "on" : ""} onClick={() => setSpeed(s)}>{s}×</button>)}</div>
            <input type="range" min={0} max={Math.max(0, poss.length - 1)} value={idx} onChange={(e) => setIdx(Number(e.target.value))} style={{ flex: 1 }} />
            <span className="num small">{cur ? fmt.elapsedQ(cur.end_s) : ""}</span>
          </div>
          {st && (
            <div className="live-h" style={{ marginTop: 8 }}>
              <div><div style={{ fontWeight: 600 }}>{tm(st.game.away)?.name}</div><div className="score">{st.score.away}</div></div>
              <div className="clock"><b>{fmt.elapsedQ(st.elapsed_s)}</b>possession {st.n_possessions} · {st.possession ? `ball: ${st.possession}` : ""}<br /><span className="dim">wallclock {st.event_wallclock ? fmt.time(st.event_wallclock) : "n/a"} → information cutoff {st.information_cutoff ? fmt.time(st.information_cutoff) : "n/a"}</span></div>
              <div style={{ textAlign: "right" }}><div style={{ fontWeight: 600 }}>{tm(st.game.home)?.name}</div><div className="score">{st.score.home}</div></div>
            </div>
          )}
          {st && (
            <div className="cols c2" style={{ marginTop: 10 }}>
              <div><div className="caps">{st.game.away} on court</div><div className="mini">{st.lineups.away.map((p: number) => `${st.names[String(p)] || p} (${st.fouls[String(p)] || 0} PF, ${st.minutes[String(p)] ?? 0} min)`).join(" · ")}</div>
                <div className="caps" style={{ marginTop: 6 }}>{st.game.home} on court</div><div className="mini">{st.lineups.home.map((p: number) => `${st.names[String(p)] || p} (${st.fouls[String(p)] || 0} PF, ${st.minutes[String(p)] ?? 0} min)`).join(" · ")}</div>
                <div className="mini" style={{ marginTop: 6 }}>bonus: {Object.entries(st.bonus).map(([t, b]: any) => `${t} ${b ? "yes" : "no"}`).join(" · ")} · last: {st.last_event?.description}</div></div>
              <div>
                {inf?.unsupported ? <div className="mini stale">{inf.reason}</div> : res?.rejected ? <div className="err">{res.reason}</div> : inf ? (
                  <>
                    <div className="caps">Inference at this state <span className="dim">bundle {inf.bundle_id?.split("-").slice(-2).join("-")} · trained through {inf.train_through} · {inf.retrospective ? "RETROSPECTIVE (diagnostic)" : inf.validation_status}</span></div>
                    <table className="t"><thead><tr><th className="l">Player (offence)</th><th>P(use)</th><th>rim</th><th>3</th><th>rim xFG</th><th>3 xFG</th></tr></thead><tbody>
                      {inf.results[0].players.map((p: any) => <tr key={p.pid}><td className="l">{st.names[String(p.pid)] || p.pid}</td><td>{fmt.pct(p.p_use)} <span className="dim">±{fmt.pct(p.p_use_sd)}</span></td><td>{fmt.pct0(p.zones.ra.p_zone)}%</td><td>{fmt.pct0(p.zones.atb3.p_zone + p.zones.corner3.p_zone)}%</td><td>{fmt.pct(p.zones.ra.p_make)}</td><td>{fmt.pct(p.zones.atb3.p_make)}</td></tr>)}
                    </tbody></table>
                    <div className="mini">outcome: FGA {fmt.pct(inf.results[0].outcome.fga)} · FT {fmt.pct(inf.results[0].outcome.ft_trip)} · TOV {fmt.pct(inf.results[0].outcome.turnover)} · xPPP {f3(inf.results[0].xppp)} · OREB cont. {fmt.pct(inf.results[0].p_oreb_continuation)}</div>
                    <div className="mini">audit: feature cutoff {res.audit.feature_data_cutoff ? fmt.time(res.audit.feature_data_cutoff) : "—"} · training cutoff {res.audit.training_data_cutoff} · excluded: {res.audit.excluded.join("; ")}</div>
                  </>
                ) : <div className="spin">inference…</div>}
              </div>
            </div>
          )}
          {pre && !pre.unsupported && pre.inference && !pre.inference.unsupported && (
            <div className="mini" style={{ marginTop: 10 }}>Pregame (cutoff = tip, bundle trained through {pre.inference.train_through}, {pre.inference.retrospective ? "retrospective" : pre.inference.validation_status}): home-offence xPPP {f3(pre.inference.results[0].xppp)}. {pre.audit.note}</div>
          )}
          {pre?.inference?.unsupported && <div className="mini stale">Pregame: {pre.inference.reason}</div>}
        </Section>
      )}
    </div>
  );
}

function CoverageTab() {
  const [c, setC] = useState<any>(null);
  const [st, setSt] = useState<any>(null);
  const refresh = () => { getJson<any>("/api/historical/coverage").then(setC); getJson<any>("/api/historical/status").then(setSt); };
  useEffect(() => { refresh(); const h = setInterval(refresh, 10000); return () => clearInterval(h); }, []);
  return (
    <Section title="Historical data coverage" note={c ? <>supported {c.supported_seasons[0]} → {c.supported_seasons[c.supported_seasons.length - 1]} · liveData from {c.livedata_from}, ESPN before</> : ""}>
      {st?.status && <div className="mini">ingestion: {st.running ? "running" : st.status.phase} · season {st.status.season} · done {st.status.done} · absent ids {st.status.absent} · failed {st.status.failed} · current {st.status.current} · {st.status.rate_per_min} games/min</div>}
      <table className="t"><thead><tr><th className="l">Season</th><th className="l">Competition</th><th>Games</th><th className="l">First</th><th className="l">Last</th><th>Possessions</th><th>Shots</th><th>with xy</th><th>Event wallclock</th><th>Mean min diff</th><th>Pts mismatch games</th><th>Non-5v5 segs</th><th className="l">Source</th><th className="l">Timestamp quality</th></tr></thead><tbody>
        {(c?.seasons || []).map((s: any) => <tr key={s.season + s.stype}><td className="l">{s.season}</td><td className="l">{STYPE_LABEL[s.stype] || s.stype}</td><td>{s.games}</td><td className="l">{s.first_date}</td><td className="l">{s.last_date}</td><td>{s.possessions}</td><td>{s.shots}</td><td>{s.shots ? fmt.pct0(s.shots_with_xy / s.shots) + "%" : "—"}</td><td>{s.event_wallclock_share != null ? fmt.pct0(s.event_wallclock_share) + "%" : "—"}</td><td>{f3(s.mean_min_diff)}</td><td>{s.pts_mismatch_games}</td><td>{s.non5v5_segments}</td><td className="l mono small">{s.source}</td><td className="l small">{s.timestamp_quality}</td></tr>)}
      </tbody></table>
      <p className="mini">Missing records and reconciliation failures are per-game flags (`max_min_diff`, `max_pts_diff`, `segments_not_5v5`) and per-season absent/failed id counts in the ingestion checkpoint. No season claims certified publication timestamps; the best available integrity level is "reconstructed intragame" (event wallclocks from the archived feed).</p>
    </Section>
  );
}

function ModelsTab() {
  const [wf, setWf] = useState<any>(null);
  const [season, setSeason] = useState("2025-26");
  const refresh = () => getJson<any>("/api/historical/walkforward").then(setWf).catch(() => {});
  useEffect(() => { refresh(); const h = setInterval(refresh, 10000); return () => clearInterval(h); }, []);
  return (
    <div>
      <Section title="Walk-forward model comparison" note="each cutoff bundle is trained only on games before its cutoff (prior = previous season's bundle) and scored on the next window it has never seen">
        <div className="toolbar"><select value={season} onChange={(e) => setSeason(e.target.value)}>{["2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26"].map((s) => <option key={s}>{s}</option>)}</select>
          <button className="btn sm" disabled={wf?.job?.running} onClick={() => postJson("/api/historical/walkforward", { season, stype: "regular", step_days: 30, warmup_days: 30 }).then(refresh)}>{wf?.job?.running ? `running… ${wf.job.phase || ""}` : "Run walk-forward"}</button>
          {wf?.job?.error && <span className="err">{wf.job.error}</span>}</div>
        {(wf?.results || []).map((r: any) => (
          <div key={r.season + r.stype} style={{ marginTop: 10 }}>
            <div className="caps">{r.season} {STYPE_LABEL[r.stype]} · {r.n_steps} cutoffs · weighted: make {f4(r.summary?.make_ll)} vs league {f4(r.summary?.make_ll_league)} · zone {f4(r.summary?.zone_ll)} vs {f4(r.summary?.zone_ll_league)} · usage {f4(r.summary?.usage_ll)} vs uniform {f4(r.summary?.usage_ll_uniform)}</div>
            <table className="t"><thead><tr><th className="l">Cutoff</th><th>Train games</th><th className="l">Prior</th><th>Prior strength (u/z/m)</th><th>Window games</th><th>Shots</th><th>Make LL</th><th>league</th><th>Zone LL</th><th>league</th><th>Usage LL</th><th className="l">Bundle</th></tr></thead><tbody>
              {r.steps.map((s: any) => <tr key={s.cutoff} className={s.cold_start ? "faint" : ""}><td className="l">{s.cutoff}</td><td>{s.train_games ?? "—"}</td><td className="l small">{s.prior || (s.cold_start ? "cold start" : "none")}</td><td>{s.prior_strength ? `${s.prior_strength.usage}/${s.prior_strength.selection}/${s.prior_strength.make}` : "—"}</td><td>{s.games}</td><td>{s.shots}</td><td>{f4(s.make_ll)}</td><td className="muted">{f4(s.make_ll_league)}</td><td>{f4(s.zone_ll)}</td><td className="muted">{f4(s.zone_ll_league)}</td><td>{f4(s.usage_ll)}</td><td className="l mono small">{s.bundle_id?.split("-").slice(-2).join("-")}</td></tr>)}
            </tbody></table>
          </div>
        ))}
        {(!wf || wf.results.length === 0) && <div className="mini">no walk-forward runs yet</div>}
      </Section>
    </div>
  );
}

function BacktestTab() {
  const [bt, setBt] = useState<any>(null);
  const [season, setSeason] = useState("2025-26");
  const [from, setFrom] = useState("2026-01-05");
  const [to, setTo] = useState("2026-01-10");
  const [train, setTrain] = useState(true);
  const [mode, setMode] = useState("completed_game");
  const [open, setOpen] = useState<any>(null);
  const refresh = () => getJson<any>("/api/historical/backtests").then(setBt).catch(() => {});
  useEffect(() => { refresh(); const h = setInterval(refresh, 10000); return () => clearInterval(h); }, []);
  return (
    <div>
      <Section title="Pregame backtests" note="cutoff = tip · projected starters · bundle trained before the cutoff (trained on demand when missing) · results persisted with audit records">
        <div className="toolbar"><select value={season} onChange={(e) => setSeason(e.target.value)}>{["2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26"].map((s) => <option key={s}>{s}</option>)}</select>
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /><input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
          <select value={mode} onChange={(e) => setMode(e.target.value)}>{MODES.slice(0, 2).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <label><input type="checkbox" checked={train} onChange={(e) => setTrain(e.target.checked)} /> train cutoff bundle if none eligible</label>
          <button className="btn sm" disabled={bt?.job?.running} onClick={() => postJson("/api/historical/backtest/pregame", { season, stype: "regular", from_date: from, to_date: to, max_games: 20, train_cutoff: train, mode }).then(refresh)}>{bt?.job?.running ? `running… ${bt.job.phase || ""}` : "Run pregame backtest"}</button>
          {bt?.job?.error && <span className="err">{bt.job.error}</span>}</div>
        <table className="t"><thead><tr><th className="l">Run</th><th className="l">Window</th><th className="l">Mode</th><th>Games</th><th>Predicted</th><th>Team PPP RMSE model / league pre-cutoff</th><th>mean xPPP / obs</th><th>Starters matched</th><th className="l">Ran</th><th /></tr></thead><tbody>
          {(bt?.runs || []).map((r: any) => <tr key={r.run_id}><td className="l mono small">{r.run_id}</td><td className="l">{r.kind === "pregame" ? `${r.window[0]} → ${r.window[1]}` : r.gid}</td><td className="l">{r.mode}</td><td>{r.games ?? r.n_rows}</td><td>{r.predicted ?? "—"}</td><td>{r.team_ppp ? `${f4(r.team_ppp.rmse_model)} / ${f4(r.team_ppp.rmse_league_pre_cutoff)}` : "—"}</td><td>{r.team_ppp ? `${f3(r.team_ppp.mean_xppp)} / ${f3(r.team_ppp.mean_obs)}` : "—"}</td><td>{r.starters_matched_mean != null ? f3(r.starters_matched_mean) : "—"}</td><td className="l dim">{fmt.time(r.ran_at)}</td><td><button className="btn sm" onClick={() => getJson<any>("/api/historical/backtests", { run_id: r.run_id }).then(setOpen)}>rows</button></td></tr>)}
        </tbody></table>
        {open && <div className="feed" style={{ maxHeight: 300, marginTop: 8 }}>{(open.rows || []).map((r: any, i: number) => <div key={i} style={{ gridTemplateColumns: "110px 1fr" }}><span className="dim">{r.gid}</span><span>{r.unsupported ? r.reason : Object.entries(r.teams).map(([t, v]: any) => `${t}: xPPP ${f3(v.xppp)} vs ${f3(v.obs_ppp)}, starters ${v.starters_matched}/5`).join(" · ") + ` · bundle through ${r.train_through}`}</span></div>)}</div>}
      </Section>
    </div>
  );
}
