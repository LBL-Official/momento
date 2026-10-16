// Phase II views: Efficiency Intelligence, Possession Intelligence, Dependency Intelligence. Same visual system as the rest.
import { useEffect, useMemo, useState } from "react";
import { getJson, Scope, scopeParams } from "../api";
import { fmt } from "../format";
import { Abbr } from "./Stat";

const ZONES = ["ra", "paint", "mid_short", "mid_long", "corner3", "atb3"] as const;
const ZL: Record<string, string> = { ra: "Rim", paint: "Paint", mid_short: "Short mid", mid_long: "Long 2", corner3: "Corner 3", atb3: "ATB 3" };

function Section({ title, note, children }: { title: string; note?: React.ReactNode; children: React.ReactNode }) {
  return <div className="section"><div className="section-h"><h2>{title}</h2>{note && <span className="muted">{note}</span>}</div>{children}</div>;
}
const pp = (v: number | null | undefined, d = 1) => (v == null ? "—" : (v * 100).toFixed(d));
const sg = (v: number | null | undefined, d = 1) => (v == null ? "—" : (v > 0 ? "+" : "") + (v * 100).toFixed(d));

async function postJson<T>(path: string, body: any): Promise<T> {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) { let m = `${r.status}`; try { m = (await r.json()).detail || m; } catch { /* */ } throw new Error(m); }
  return r.json();
}

// ---------------------------------------------------------------- efficiency
export function EfficiencyTab({ pid, scope }: { pid: number; scope: Scope }) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setD(null); getJson<any>(`/api/players/${pid}/efficiency`, scopeParams(scope)).then(setD).catch((e) => setErr(e.message)); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  if (err) return <div className="err">{err}</div>;
  if (!d) return <div className="spin">Loading…</div>;
  if (!d.available) return <div className="empty">No games in scope.</div>;
  const o = d.observed, x = d.expected, v = d.variance;
  return (
    <div>
      {!x && <p className="mini stale">No fitted model bundle for this competition yet (Settings → Conditional models). Observed values only.</p>}
      <div className="cols c32">
        <Section title="Observed vs expected shooting" note={x ? <>model {x.model_version} · trained through {x.train_through} · {x.n_shots} attempts</> : "observed only"}>
          <table className="t"><thead><tr><th className="l">Quantity</th><th>Observed</th><th>Expected</th><th>Δ</th></tr></thead><tbody>
            <tr><td className="l">FG%</td><td>{pp(x?.obs_fg ?? (o.fga ? null : null))}{!x && pp(null)}</td><td>{pp(x?.xfg)}{x ? <span className="dim"> ±{pp(x.xfg_sd)}</span> : ""}</td><td className={(x?.fg_above_expected ?? 0) >= 0 ? "good" : "bad"}>{sg(x?.fg_above_expected)}</td></tr>
            <tr><td className="l">League-surface FG% of his attempts (<Abbr id="shot_difficulty" label="shot quality" />)</td><td className="muted">—</td><td>{pp(x?.mean_surface_fg)}</td><td className="muted">diff {x ? fmt.signed(x.shot_difficulty_index, 2) : "—"} sd</td></tr>
            <tr><td className="l">Underlying ability FG% (player level)</td><td className="muted">—</td><td>{pp(x?.ability_fg)}</td><td /></tr>
            <tr><td className="l"><Abbr id="ts" />{x ? " vs expected TS" : ""}</td><td>{pp(o.ts)}</td><td>{pp(x?.x_ts)}</td><td className={(x?.ts_above_expected ?? 0) >= 0 ? "good" : "bad"}>{sg(x?.ts_above_expected)}</td></tr>
            <tr><td className="l"><Abbr id="efg" /></td><td>{pp(o.efg)}</td><td className="muted">—</td><td /></tr>
            <tr><td className="l">Points per FGA (FT incl.)</td><td>{fmt.n(o.pts_per_fga, 2)}</td><td>{fmt.n(x?.x_pts_per_fga, 2)}</td><td className={(o.pts_per_fga ?? 0) - (x?.x_pts_per_fga ?? 0) >= 0 ? "good" : "bad"}>{x ? fmt.signed(o.pts_per_fga - x.x_pts_per_fga, 2) : "—"}</td></tr>
            <tr><td className="l">Points above expected (FG only)</td><td>{x ? fmt.signed(x.points_above_expected, 0) : "—"}</td><td className="muted">0</td><td /></tr>
            <tr><td className="l">FT points · share of points</td><td>{o.ft_pts} · {pp(o.ft_share, 0)}%</td><td className="muted">{x?.ft_assumption}</td><td /></tr>
            <tr><td className="l">Turnover-adjusted points</td><td>{fmt.n(o.tov_adjusted_pts, 0)}</td><td className="muted">pts − TOV × league PPP ({fmt.n(o.league_ppp, 2)})</td><td /></tr>
            <tr><td className="l">Scoring contribution (share of team points on court)</td><td>{pp(o.scoring_contribution)}</td><td className="muted">—</td><td /></tr>
            <tr><td className="l">On-court ORtg · DRtg · PPP</td><td>{fmt.n(o.on_ortg)} · {fmt.n(o.on_drtg)} · {fmt.n(o.on_ppp, 3)}</td><td className="muted">league PPP {fmt.n(o.league_ppp, 3)}</td><td /></tr>
          </tbody></table>
        </Section>
        <Section title="Why his FG% differs from the league" note={<Abbr id="fg_decomposition" label="definition" />}>
          {x ? (
            <>
              {[["Shot selection", x.decomposition.selection], ["Shooting ability", x.decomposition.ability], ["Context (defence · lineup · state)", x.decomposition.context], ["Residual (unmodelled / luck)", x.decomposition.residual]].map(([lab, val]: any) => (
                <div key={lab} className="hbar" style={{ gridTemplateColumns: "190px 1fr 60px" }}><span className="lab">{lab}</span><div className="bar" style={{ position: "relative" }}><i style={{ left: val >= 0 ? "50%" : `${50 + val * 250}%`, width: `${Math.min(50, Math.abs(val) * 250)}%`, background: val >= 0 ? "var(--good)" : "var(--bad)" }} /><i style={{ left: "50%", width: 1, background: "var(--fg-3)" }} /></div><span className={"num " + (val >= 0 ? "good" : "bad")}>{sg(val)}</span></div>
              ))}
              <dl className="kv" style={{ marginTop: 8 }}><dt>Observed FG%</dt><dd>{pp(x.decomposition.observed)}</dd><dt>League FG%</dt><dd>{pp(x.decomposition.league_fg)}</dd><dt>Sum of parts</dt><dd>{sg(x.decomposition.selection + x.decomposition.ability + x.decomposition.context + x.decomposition.residual)}</dd></dl>
              <p className="mini">Context is a modelled personnel / lineup / state effect on these attempts; it is not a causal matchup effect. Ability is the empirical-Bayes offset (shrunk), so a short sample shows a small ability term even when the observed number is extreme.</p>
            </>
          ) : <div className="mini">model not fitted</div>}
        </Section>
      </div>
      <div className="cols c2">
        <div>
          <Section title="Expected value by zone" note="observed vs model, his attempts">
            {x ? <table className="t"><thead><tr><th className="l">Zone</th><th>n</th><th>FG%</th><th>xFG%</th><th>surface</th><th>PPA</th><th>xPPA</th><th>diff</th></tr></thead><tbody>
              {ZONES.map((z) => x.by_zone[z] ? <tr key={z}><td className="l">{ZL[z]}</td><td>{x.by_zone[z].n}</td><td>{pp(x.by_zone[z].obs_fg)}</td><td>{pp(x.by_zone[z].xfg)}</td><td className="muted">{pp(x.by_zone[z].surface)}</td><td>{fmt.n(x.by_zone[z].obs_ppa, 2)}</td><td>{fmt.n(x.by_zone[z].xppa, 2)}</td><td className="muted">{fmt.signed(x.by_zone[z].difficulty, 2)}</td></tr> : null)}
            </tbody></table> : <div className="mini">—</div>}
          </Section>
          <Section title="Efficiency variance" note="game level">
            {v ? <dl className="kv"><dt>Games (≥5 FGA)</dt><dd>{v.games}</dd><dt>TS% game SD</dt><dd>{pp(v.ts_sd)}</dd><dt>TS% Q1 – Q3</dt><dd>{pp(v.ts_q1)} – {pp(v.ts_q3)}</dd><dt>Binomial SD from attempts alone</dt><dd>{pp(v.binomial_sd_expected)}</dd></dl> : <div className="mini">fewer than 5 games with 5+ FGA</div>}
            <p className="mini">If the observed SD is close to the binomial SD, game-to-game swings are mostly attempt-count noise rather than changing ability.</p>
          </Section>
        </div>
        <div />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- possessions
export function PossessionTab({ pid, scope }: { pid: number; scope: Scope }) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setD(null); getJson<any>(`/api/players/${pid}/possessions`, scopeParams(scope)).then(setD).catch((e) => setErr(e.message)); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  if (err) return <div className="err">{err}</div>;
  if (!d) return <div className="spin">Loading…</div>;
  if (!d.available) return <div className="empty">No possessions in scope.</div>;
  const o = d.observed, m = d.model, off = d.off_court;
  const row = (lab: React.ReactNode, a: any, b: any, c: any, kind: "pct" | "n2" | "n1" | "int" = "pct") => {
    const f = (v: any) => (v == null ? "—" : kind === "pct" ? pp(v) : kind === "n2" ? fmt.n(v, 2) : kind === "int" ? fmt.i(v) : fmt.n(v, 1));
    return <tr><td className="l">{lab}</td><td>{f(a)}</td><td>{f(b)}</td><td className="muted">{f(c)}</td></tr>;
  };
  return (
    <div>
      <div className="cols c2">
        <Section title="Possession structure — observed" note={<>{o.n_poss} offensive possessions with him on court · <Abbr id="poss_usg" label="possession attribution" /></>}>
          <table className="t"><thead><tr><th className="l">Quantity</th><th>On court</th><th>He ended it</th><th>Off court</th></tr></thead><tbody>
            {row("Possessions", o.n_poss, null, off.n_poss, "int")}
            {row("Points per possession", o.ppp, o.ppp_when_ended, off.ppp, "n2")}
            {row("Share of possessions he ended", o.share_ended, null, null)}
            {row("P(turnover) · his own", o.p_turnover, o.p_turnover_own, off.p_turnover)}
            {row("P(FT trip ends it) · his own", o.p_ft_trip, o.p_ft_trip_own, null)}
            {row("P(FGA ends it) · his own", o.p_fga_end, o.p_fga_end_own, null)}
            {row(<Abbr id="p_oreb" label="P(OREB continuation | miss)" />, o.p_oreb_continuation, null, off.p_oreb_continuation)}
            {row("Second-chance PPP", o.second_chance_ppp, null, null, "n2")}
            {row(<Abbr id="poss_duration" label="Mean duration (s)" />, o.mean_duration_s, o.mean_duration_when_ended_s, off.mean_duration_s, "n1")}
            {row("FGA · FTA per possession", o.fga_per_poss, o.fta_per_poss, null, "n2")}
          </tbody></table>
          <table className="t" style={{ marginTop: 10 }}><thead><tr><th className="l">Split</th><th>Poss</th><th>PPP</th><th>He ended</th><th>P(TOV)</th><th>OREB cont.</th></tr></thead><tbody>
            {Object.entries(d.splits).map(([k, s]: any) => <tr key={k}><td className="l">{k === "q1" ? "1st quarter" : k === "q4" ? "4th quarter" : "Close (±5)"}</td><td>{s.n_poss}</td><td>{fmt.n(s.ppp, 2)}</td><td>{pp(s.share_ended)}</td><td>{pp(s.p_turnover)}</td><td>{pp(s.p_oreb_continuation)}</td></tr>)}
          </tbody></table>
          <p className="mini">"He ended it" = his action was the terminal usage event of the team possession (an offensive rebound keeps the possession open). An individual FGA, FT or turnover that was followed by an OREB is an offensive action, not a possession end.</p>
        </Section>
        <Section title="Possession structure — model" note={m ? <>{m.model_version} · through {m.train_through} · <Abbr id="poss_outcome" label="definition" /></> : "model not fitted"}>
          {m ? (
            <>
              <p className="mini">{m.note}: {m.lineup.join(" · ")} ({m.n_poss_lineup} possessions observed with this five).</p>
              <table className="t"><thead><tr><th className="l">Quantity</th><th>Model</th><th>Observed (all his poss.)</th></tr></thead><tbody>
                <tr><td className="l"><Abbr id="cond_usage" label="P(he ends the possession)" /></td><td>{pp(m.p_use)} <span className="dim">±{pp(m.p_use_sd)}</span></td><td>{pp(o.share_ended)}</td></tr>
                <tr><td className="l">P(terminal action = FGA)</td><td>{pp(m.outcome.fga)}</td><td>{pp(o.p_fga_end)}</td></tr>
                <tr><td className="l">P(terminal action = FT trip)</td><td>{pp(m.outcome.ft_trip)}</td><td>{pp(o.p_ft_trip)}</td></tr>
                <tr><td className="l">P(terminal action = turnover)</td><td>{pp(m.outcome.turnover)}</td><td>{pp(o.p_turnover)}</td></tr>
                <tr><td className="l">P(turnover | he uses it)</td><td>{pp(m.p_tov_given_use)}</td><td>{pp(o.share_ended ? o.p_turnover_own / o.share_ended : null)}</td></tr>
                <tr><td className="l"><Abbr id="p_oreb" label="P(OREB continuation)" /></td><td>{pp(m.p_oreb_continuation)}</td><td>{pp(o.p_oreb_continuation)}</td></tr>
                <tr><td className="l"><Abbr id="xppp" label="Team xPPP" /></td><td>{fmt.n(m.xppp_team, 3)}</td><td>{fmt.n(o.ppp, 3)}</td></tr>
                <tr><td className="l">His expected points per FGA</td><td>{fmt.n(m.exp_pts_per_fga, 2)}</td><td className="muted">—</td></tr>
              </tbody></table>
              <table className="t" style={{ marginTop: 10 }}><thead><tr><th className="l">Zone</th><th>P(zone)</th><th>xFG%</th></tr></thead><tbody>
                {ZONES.map((z) => <tr key={z}><td className="l">{ZL[z]}</td><td>{pp(m.zones[z].p_zone)}</td><td>{pp(m.zones[z].p_make)}</td></tr>)}
              </tbody></table>
              <div className="mini" style={{ marginTop: 8 }}>Duration quantiles (s): {Object.entries(m.duration).map(([k, v]: any) => v ? `${k} ${v.q.map((q: number) => q.toFixed(0)).join("/")}` : "").join(" · ")}</div>
            </>
          ) : <div className="mini">Fit the bundle for this competition in Settings to see modelled possession probabilities.</div>}
        </Section>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- dependency
export function DependencyTab({ pid, scope, team }: { pid: number; scope: Scope; team: string | null }) {
  const [board, setBoard] = useState<any>(null);
  const [opp, setOpp] = useState<string>("");
  const [oppBoard, setOppBoard] = useState<any>(null);
  const [off, setOff] = useState<number[]>([]);
  const [def, setDef] = useState<number[]>([]);
  const [state, setState] = useState({ period: 1, clock_rem: 720, score_diff: 0 });
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [corr, setCorr] = useState<any>(null);
  const [curve, setCurve] = useState<any>(null);
  const [teams, setTeams] = useState<any[]>([]);
  useEffect(() => { getJson<any>("/api/teams").then((t) => setTeams(t.teams)); }, []);
  useEffect(() => { if (!team) return; getJson<any>(`/api/teams/${team}/board`, scopeParams(scope)).then((b) => { setBoard(b); const five = b.lineup.starters.map((s: any) => s.pid); if (!five.includes(pid) && five.length === 5) five[4] = pid; setOff(five); }); }, [team, scope.season, scope.stype]);
  useEffect(() => { if (!opp) { setOppBoard(null); setDef([]); return; } getJson<any>(`/api/teams/${opp}/board`, scopeParams(scope)).then((b) => { setOppBoard(b); setDef(b.lineup.starters.map((s: any) => s.pid)); }); }, [opp, scope.season, scope.stype]);
  useEffect(() => { getJson<any>("/api/dependency/correlations", { season: scope.season, stype: scope.stype }).then(setCorr).catch(() => {}); getJson<any>("/api/dependency/distance_curve", { season: scope.season, stype: scope.stype }).then(setCurve).catch(() => setCurve(null)); }, [scope.season, scope.stype]);
  const roster = board?.players || [];
  const oppRoster = oppBoard?.players || [];
  const nameOf = (id: number) => (roster.find((p: any) => p.pid === id) || oppRoster.find((p: any) => p.pid === id))?.name_i || String(id);
  const run = async () => {
    if (off.length !== 5 || def.length !== 5) { setErr("Pick five offensive and five defensive players."); return; }
    setBusy(true); setErr(null);
    const variations: any[] = [];
    // teammate swaps: each bench player replacing each non-selected teammate? keep it compact: swap each other starter for the top bench option
    const others = off.filter((x) => x !== pid);
    const bench = roster.filter((p: any) => !off.includes(p.pid) && p.gp > 0).slice(0, 3);
    for (const b of bench) for (const o of others.slice(0, 2)) variations.push({ label: `${nameOf(b.pid)} for ${nameOf(o)}`, swap_teammate: [o, b.pid] });
    const oppBench = oppRoster.filter((p: any) => !def.includes(p.pid) && p.gp > 0).slice(0, 2);
    for (const b of oppBench) for (const d of def.slice(0, 2)) variations.push({ label: `vs ${nameOf(b.pid)} for ${nameOf(d)}`, swap_defender: [d, b.pid] });
    variations.push({ label: "Q4, down 4, 2:00 left", period: 4, clock_rem: 120, score_diff: -4 }, { label: "Q4, up 18", period: 4, score_diff: 18 }, { label: "Q1 start", period: 1, clock_rem: 720, score_diff: 0 });
    try { setRes(await postJson<any>("/api/dependency/scenario", { season: scope.season, stype: scope.stype, pid, off, def, ...state, variations })); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const swap = (list: number[], setList: (l: number[]) => void, i: number, v: number) => { const n = [...list]; n[i] = v; setList(n); };
  const q = res?.base?.q;
  return (
    <div>
      <Section title="Scenario" note={<Abbr id="dependency_scenario" label="how deltas are computed" />}>
        <div className="cols c2">
          <div>
            <div className="caps">Offensive five ({team})</div>
            {[0, 1, 2, 3, 4].map((i) => <select key={i} value={off[i] ?? ""} onChange={(e) => swap(off, setOff, i, Number(e.target.value))} style={{ display: "block", marginTop: 4, width: 260 }}>{roster.map((p: any) => <option key={p.pid} value={p.pid}>{p.name}</option>)}</select>)}
          </div>
          <div>
            <div className="caps">Defensive five <select value={opp} onChange={(e) => setOpp(e.target.value)}><option value="">league average (no personnel)</option>{teams.filter((t) => t.tri !== team).map((t) => <option key={t.tri} value={t.tri}>{t.city} {t.name}</option>)}</select></div>
            {opp ? [0, 1, 2, 3, 4].map((i) => <select key={i} value={def[i] ?? ""} onChange={(e) => swap(def, setDef, i, Number(e.target.value))} style={{ display: "block", marginTop: 4, width: 260 }}>{oppRoster.map((p: any) => <option key={p.pid} value={p.pid}>{p.name}</option>)}</select>) : <div className="mini">Pick a team to condition on actual defensive personnel.</div>}
          </div>
        </div>
        <div className="ctx" style={{ marginTop: 10 }}>
          <label>Period <select value={state.period} onChange={(e) => setState({ ...state, period: Number(e.target.value) })}>{[1, 2, 3, 4, 5].map((p) => <option key={p} value={p}>{p <= 4 ? "Q" + p : "OT"}</option>)}</select></label>
          <label>Clock left <input style={{ width: 60 }} value={state.clock_rem} onChange={(e) => setState({ ...state, clock_rem: Number(e.target.value) || 0 })} /> s</label>
          <label>Score diff <input style={{ width: 50 }} value={state.score_diff} onChange={(e) => setState({ ...state, score_diff: Number(e.target.value) || 0 })} /></label>
          <button className="btn" onClick={run} disabled={busy || (!!opp && def.length !== 5)}>{busy ? "computing…" : "Run scenario"}</button>
          {err && <span className="err">{err}</span>}
        </div>
      </Section>
      {q && (
        <>
          <Section title="Base state" note={<>{res.model_version} · through {res.train_through} · support: {res.support.poss_with_this_offense} poss with this offence, {res.support.poss_vs_this_defense} vs this defence, {res.support.poss_exact_matchup} exact</>}>
            <div className="keystats" style={{ gridTemplateColumns: "repeat(7, minmax(0,1fr))", borderTop: 0 }}>
              <K lab="P(use)" val={pp(q.p_use)} sub={`90% ${pp(q.p_use_ci90[0])}–${pp(q.p_use_ci90[1])}${res.support.observed_usage_in_this_offense != null ? ` · obs ${pp(res.support.observed_usage_in_this_offense)}` : ""}`} />
              <K lab="P(FGA)" val={pp(q.p_fga)} sub={`TOV ${pp(q.p_tov)} · FT ${pp(q.p_ft_trip)}`} />
              <K lab="Rim share" val={pp(q.zones.ra.p_zone)} sub={`90% ${pp(q.zones.ra.p_zone_ci90[0])}–${pp(q.zones.ra.p_zone_ci90[1])}`} />
              <K lab="Rim xFG%" val={pp(q.zones.ra.p_make)} sub={`90% ${pp(q.zones.ra.p_make_ci90[0])}–${pp(q.zones.ra.p_make_ci90[1])}`} />
              <K lab="xPPA" val={fmt.n(q.xppa, 2)} sub={`90% ${fmt.n(q.xppa_ci90[0], 2)}–${fmt.n(q.xppa_ci90[1], 2)}`} />
              <K lab="Team xPPP" val={fmt.n(q.xppp_team, 3)} sub={`OREB cont. ${pp(q.p_oreb_continuation)}`} />
              <K lab="Eff. n" val={`${q.eff_n.usage_poss}`} sub={`poss · ${q.eff_n.shots} shots`} />
            </div>
            <table className="t" style={{ marginTop: 10 }}><thead><tr><th className="l">Zone</th><th>P(zone)</th><th>90%</th><th>xFG%</th><th>90%</th><th>xPPA</th><th>P(OREB|miss)</th></tr></thead><tbody>
              {ZONES.map((z) => <tr key={z}><td className="l">{ZL[z]}</td><td>{pp(q.zones[z].p_zone)}</td><td className="dim">{pp(q.zones[z].p_zone_ci90[0])}–{pp(q.zones[z].p_zone_ci90[1])}</td><td>{pp(q.zones[z].p_make)}</td><td className="dim">{pp(q.zones[z].p_make_ci90[0])}–{pp(q.zones[z].p_make_ci90[1])}</td><td>{fmt.n(q.zones[z].xppa, 2)}</td><td>{pp(q.zones[z].p_oreb_if_miss)}</td></tr>)}
            </tbody></table>
            <p className="mini">Intervals are epistemic (parameter) uncertainty from 200 draws; they do not include the randomness of a single possession. Defensive indices in this state: {Object.entries(q.def_indices).filter(([k]) => !k.includes("_sd") && !k.includes("_n") && !k.startsWith("team_")).map(([k, v]: any) => `${k} ${fmt.signed(v, 2)}`).join(" · ")}</p>
          </Section>
          <Section title="Responses to a change" note="Δ vs base in the units shown · support = observed possessions behind the variation">
            <table className="t"><thead><tr><th className="l">Variation</th><th>P(use)</th><th>Δ</th><th>P(TOV)</th><th>Δ</th><th>Rim share</th><th>Δ</th><th>3 share Δ</th><th>Rim xFG%</th><th>Δ</th><th>xPPA</th><th>Δ</th><th>Team xPPP</th><th>Δ</th><th>Support</th></tr></thead><tbody>
              {res.variations.map((v: any) => <tr key={v.label}><td className="l">{v.label}</td><td>{pp(v.q.p_use)}</td><td className={v.delta.p_use >= 0 ? "good" : "bad"}>{sg(v.delta.p_use)}</td><td>{pp(v.q.p_tov)}</td><td className={v.delta.p_tov <= 0 ? "good" : "bad"}>{sg(v.delta.p_tov)}</td><td>{pp(v.q.zones.ra.p_zone)}</td><td>{sg(v.delta.rim_share)}</td><td>{sg(v.delta.three_share)}</td><td>{pp(v.q.zones.ra.p_make)}</td><td className={v.delta.rim_xfg >= 0 ? "good" : "bad"}>{sg(v.delta.rim_xfg)}</td><td>{fmt.n(v.q.xppa, 2)}</td><td className={v.delta.xppa >= 0 ? "good" : "bad"}>{fmt.signed(v.delta.xppa, 3)}</td><td>{fmt.n(v.q.xppp_team, 3)}</td><td className={v.delta.xppp_team >= 0 ? "good" : "bad"}>{fmt.signed(v.delta.xppp_team, 3)}</td><td className="dim">{v.support.poss_with_this_offense} · {v.support.poss_vs_this_defense} · {v.support.poss_exact_matchup}</td></tr>)}
            </tbody></table>
            <p className="mini">Modelled responses, not causal effects. A variation with little support is an estimate from shared parameters (teammate composition, defensive personnel indices), which is exactly why the support column is shown next to it.</p>
          </Section>
        </>
      )}
      <div className="cols c2">
        <Section title="Within-player correlations" note={corr ? <>{corr.n_players} players · {corr.n_games} games · <Abbr id="within_player_corr" label="definition" /></> : ""}>
          {corr?.pairs ? <table className="t"><thead><tr><th className="l">Pair</th><th>r</th><th>shrunk</th><th>95%</th><th>n</th></tr></thead><tbody>
            {corr.pairs.map((p: any) => <tr key={p.a + p.b}><td className="l">{p.a} × {p.b}</td><td>{fmt.n(p.r, 3)}</td><td className={Math.abs(p.r_shrunk) > 0.1 ? "" : "muted"}>{fmt.n(p.r_shrunk, 3)}</td><td className="dim">{fmt.n(p.ci95[0], 2)} – {fmt.n(p.ci95[1], 2)}</td><td className="dim">{p.n}</td></tr>)}
          </tbody></table> : <div className="mini">—</div>}
          <p className="mini">Game-level values with each player's own mean removed, so this is how a player's statistics move together from game to game. Not causal.</p>
        </Section>
        <Section title="Distance → accuracy (league surface)" note={curve ? curve.note : "model not fitted"}>
          {curve ? <Curve pts={curve.curve} /> : <div className="mini">—</div>}
        </Section>
      </div>
    </div>
  );
}

function K({ lab, val, sub }: { lab: React.ReactNode; val: string; sub?: string }) {
  return <div><div className="lab">{lab}</div><div className="val">{val}</div>{sub && <div className="sub">{sub}</div>}</div>;
}

function Curve({ pts }: { pts: { dist: number; p_make: number; xpts: number }[] }) {
  const w = 420, h = 120, pad = 24;
  const x = (d: number) => pad + ((d - 1) / 29) * (w - 2 * pad);
  const yp = (v: number) => h - pad - v * (h - 2 * pad);
  const yx = (v: number) => h - pad - (v / 1.6) * (h - 2 * pad);
  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", height: 140 }}>
      <path d={pts.map((p, i) => `${i ? "L" : "M"}${x(p.dist).toFixed(1)},${yp(p.p_make).toFixed(1)}`).join("")} fill="none" stroke="#ddd" strokeWidth="1.4" />
      <path d={pts.map((p, i) => `${i ? "L" : "M"}${x(p.dist).toFixed(1)},${yx(p.xpts).toFixed(1)}`).join("")} fill="none" stroke="#c9a35a" strokeWidth="1.4" strokeDasharray="3 2" />
      {[5, 10, 15, 20, 25, 30].map((d) => <text key={d} x={x(d)} y={h - 6} fontSize="9" fill="#888" textAnchor="middle">{d} ft</text>)}
      <text x={pad} y={12} fontSize="9" fill="#ddd">P(make)</text><text x={pad + 60} y={12} fontSize="9" fill="#c9a35a">expected points (dashed)</text>
    </svg>
  );
}
