// Availability & rotation intelligence: player tab, game Q1→Q2 readiness view (with hidden actuals), team summary.
import { useEffect, useState } from "react";
import { getJson, Meta, Scope } from "../../api";
import { Bars, Dots, fmt3, pct } from "./charts";
import { Insufficient, Section } from "./AdvancedStats";

const GROUP_LABEL: Record<string, [string, string]> = { A_confirmed_q1_participant: ["Q1 participant", "official"], B_confirmed_eligible_unused: ["eligible, unused in Q1", "expected"], C_plausible_unconfirmed: ["plausible bench (unconfirmed)", "projected"], D_confirmed_unavailable: ["confirmed unavailable", "stale"], E_unknown: ["unknown", "stale"] };
const TIER_NOTE: Record<string, string> = { A: "Tier A — strict observed-as-of (recorded live receipt times)", B: "Tier B — verified publication (official injury-report slot times; Q1 events by feed wallclock + 45 s)", C: "Tier C — reconstructed (no injury-report coverage: Q1 observation + prior-game rosters only)", oracle: "ORACLE — hindsight diagnostic, never for production" };

export function TierBadge({ tier }: { tier?: string | null }) {
  if (!tier) return null;
  return <span className={"tag " + (tier === "A" ? "official" : tier === "B" ? "expected" : "projected")} title={TIER_NOTE[tier]}>{TIER_NOTE[tier] || tier}</span>;
}

// ------------------------------------------------------------------ Game: Q1 → Q2 readiness (pregame + Q2 12:00)
export function Q2Readiness({ meta, gid }: { meta: Meta; gid: string }) {
  const [fc, setFc] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [labels, setLabels] = useState<any>(null);
  const [ctxOk, setCtxOk] = useState<any>(null);
  const [parity, setParity] = useState<any>(null);
  useEffect(() => { setFc(null); setLabels(null); getJson<any>(`/api/rotation/forecast/${gid}`).then(setFc).catch((e) => setErr(e.message)); getJson<any>(`/api/machine/v2/q2context/${gid}`, { features: false }).then((c) => setCtxOk(c.validation)).catch(() => setCtxOk(null)); }, [gid]);
  const tm = (tri: string) => meta.teams.find((t) => t.tri === tri);
  if (err) return <div className="err">{err}</div>;
  if (!fc) return <div className="spin">Building the Q2 12:00 knowledge snapshot…</div>;
  if (fc.unsupported && !fc.snapshot) return <Insufficient reason={fc.reason} />;
  const snap = fc.snapshot; const q1 = snap.q1 || {};
  return (
    <div className="advanced">
      <div className="asec-h"><h3>Q1 → Q2 readiness · {tm(snap.away)?.name || snap.away} @ {tm(snap.home)?.name || snap.home} · {snap.date}</h3><TierBadge tier={fc.tier} /><span className="mini">cutoff {snap.cutoff} ({q1.complete ? "Q1 complete" : `Q1 observed to ${q1.horizon_s}s`}) · {snap.injury_report_rows_before_cutoff} injury-report rows before cutoff</span></div>
      {fc.limitations?.length > 0 && <div className="mini stale">limitations: {fc.limitations.join(" · ")}</div>}
      {fc.unsupported && <div className="mini stale">{fc.reason}</div>}
      <div className="cols c2">
        {[snap.home, snap.away].map((team) => {
          const v = fc.teams[team]; const f = v?.forecast; const groups = snap.players[team] || {};
          return (
            <Section key={team} title={<>{tm(team)?.name || team} <span className="dim">Q1 {q1.score?.[team === snap.home ? "home" : "away"]}</span></>} note={`on court at Q1 buzzer: ${(q1.on_court_at_horizon?.[team] || []).map((p: number) => nameOf(groups, p)).join(", ")}`}>
              <div className="caps">Known at the cutoff</div>
              {Object.entries(groups).filter(([, m]: any) => m.length).map(([g, members]: any) => (
                <div key={g} className="mini" style={{ marginBottom: 4 }}><span className={"tag " + GROUP_LABEL[g][1]}>{GROUP_LABEL[g][0]}</span> {members.map((m: any) => `${m.name || m.pid}${m.q1_minutes ? ` ${m.q1_minutes.toFixed(1)}′` : ""}${m.q1_fouls ? ` ${m.q1_fouls}PF` : ""}${m.report_status ? ` [${m.report_status}${m.report_reason ? ": " + m.report_reason : ""}]` : ""}${m.eligibility_prior != null ? ` p=${m.eligibility_prior}` : ""}`).join(" · ")}</div>
              ))}
              {f ? <>
                <div className="caps" style={{ marginTop: 8 }}>Predicted at the cutoff <span className="dim">model {f.model_id?.split("-").slice(-2).join("-")} · trained through {f.train_through} · {f.n_samples} samples</span></div>
                <table className="t"><thead><tr><th className="l">Q2-opening five (joint)</th><th>p</th></tr></thead><tbody>{f.q2_opening_lineups.slice(0, 5).map((L: any) => <tr key={L.lineup} className={labels && labels[team]?.q2_open_lineup === L.lineup ? "sel" : ""}><td className="l">{L.pids.map((p: number) => nameOf(groups, p)).join(" · ")}</td><td>{pct(L.p, 1)}</td></tr>)}</tbody></table>
                <div className="mini">entropy of the opening distribution {fmt3(f.opening_entropy_nats, 2)} nats · {f.n_distinct_openers_sampled} distinct fives sampled · expected minutes reconciled to {f.minutes_reconciled_to} (Σ {f.sum_expected_minutes})</div>
                <table className="t"><thead><tr><th className="l">player</th><th>grp</th><th>Q1 min</th><th>PF</th><th>P(enter Q2)</th><th>P(open Q2)</th><th>E[Q2 min]</th><th>80%</th><th>P(on court at half)</th>{labels && <><th className="rev">actual Q2 min</th><th className="rev">opened</th></>}</tr></thead>
                  <tbody>{f.players.sort((a: any, b: any) => b.expected_q2_minutes - a.expected_q2_minutes).map((p: any) => { const L = labels?.[team]?.players?.[String(p.pid)]; return <tr key={p.pid}><td className="l">{p.name || p.pid}</td><td>{p.group}</td><td>{fmt3(p.q1_minutes, 1)}</td><td>{p.fouls}</td><td>{pct(p.p_enter_q2, 0)}</td><td>{pct(p.p_open_q2, 0)}</td><td>{fmt3(p.expected_q2_minutes, 1)}</td><td className="dim">[{fmt3(p.q2_minutes_80pct[0], 1)}, {fmt3(p.q2_minutes_80pct[1], 1)}]</td><td>{pct(p.p_on_court_at_halftime, 0)}</td>{labels && <><td className="rev">{L ? fmt3(L.q2_minutes, 1) : "0.0"}</td><td className="rev">{L?.q2_opener ? "✓" : ""}</td></>}</tr>; })}</tbody></table>
                <div className="mini">most-occupied Q2 lineups (expected minutes): {f.occupancy.slice(0, 3).map((o: any) => `${o.lineup.split("-").map((p: string) => nameOf(groups, Number(p)).split(" ").slice(-1)[0]).join("/")} ${o.expected_minutes.toFixed(1)}′`).join(" · ")}</div>
                {v.baselines && <div className="mini">baselines — last-10: top five {pct(v.baselines.last10.q2_opening_lineups[0]?.p, 0)} · Q1-rule: top five {pct(v.baselines.q1_rule.q2_opening_lineups[0]?.p, 0)}</div>}
              </> : <Insufficient reason={fc.reason || "no eligible rotation model before the cutoff"} />}
            </Section>
          );
        })}
      </div>
      <div className="toolbar">
        {!labels ? <button className="btn" onClick={() => getJson<any>(`/api/rotation/labels/${gid}`, { reveal: true }).then((r) => setLabels(r.labels)).catch(() => null)}>reveal actual Q2 outcomes (evaluation only)</button> : <span className="tag stale">actual Q2 outcomes revealed — Tier D labels, never an input</span>}
        <button className="btn sm" onClick={() => getJson<any>(`/api/rotation/parity/${gid}`).then(setParity).catch(() => null)}>run live/replay parity check</button>
        {ctxOk && <span className={"tag " + (ctxOk.valid ? "official" : "stale")}>MACHINE Q2 context {ctxOk.valid ? "valid" : "invalid: " + ctxOk.problems.join("; ")}</span>}
        <span className="grow" />
        <span className="mini">sources: {snap.sources.join(" · ")} · excluded: {snap.excluded.join("; ")}</span>
      </div>
      {parity && <div className="mini">parity: features {parity.features_agree ? "identical" : "DIFFER"} · forecasts {parity.forecasts_agree == null ? "n/a" : parity.forecasts_agree ? "identical" : "DIFFER"} · admitted {parity.admitted.admitted_recorded} vs {parity.admitted.admitted_historical} events · {parity.stream}</div>}
    </div>
  );
}

function nameOf(groups: any, pid: number): string {
  for (const members of Object.values(groups || {}) as any[]) for (const m of members) if (m.pid === pid) return m.name || String(pid);
  return String(pid);
}

// ------------------------------------------------------------------ Player: Availability & Rotation tab
export function AvailabilityTab({ pid, scope, team }: { pid: number; scope: Scope; team: string | null }) {
  const [hist, setHist] = useState<any>(null);
  const [status, setStatus] = useState<any>(null);
  const [recent, setRecent] = useState<any[]>([]);
  useEffect(() => { getJson<any>(`/api/availability/player/${pid}/history`, { season: scope.season }).then(setHist).catch(() => setHist({ rows: [] })); getJson<any>("/api/availability/status").then(setStatus).catch(() => null); }, [pid, scope.season]);
  useEffect(() => { if (!team) return; getJson<any>(`/api/features/player/${pid}/games`, { season: scope.season, stype: scope.stype }).then((g) => setRecent((g.games || []).slice(-3).reverse())).catch(() => setRecent([])); }, [pid, scope.season, team]);
  const rows = hist?.rows || [];
  const byGame: Record<string, any[]> = {};
  for (const r of rows) (byGame[r.gid] = byGame[r.gid] || []).push(r);
  const cov = status?.coverage?.find((c: any) => c.season === scope.season);
  return (
    <div className="advanced">
      <Section title="Public injury designations (official NBA injury reports)" note={cov ? `${scope.season}: ${cov.files} report files over ${cov.dates_with_reports} dates · ${cov.games_with_rows} games with rows · player match ${pct(cov.player_match_rate, 0)}` : "no injury-report coverage ingested for this season yet (POST /api/availability/injury-reports/backfill)"}>
        {rows.length === 0 ? <div className="mini dim">no report rows for this player in scope — absence from a report is never inferred as healthy.</div> : (
          <table className="t"><thead><tr><th className="l">game</th><th className="l">status timeline (publication time ET → status)</th><th className="l">reason</th><th className="l">source</th></tr></thead>
            <tbody>{Object.entries(byGame).slice(0, 25).map(([g, rs]: any) => <tr key={g}><td className="l">{rs[0].date} {rs[0].away}@{rs[0].home}</td><td className="l">{[...rs].sort((a, b) => String(a.known_at).localeCompare(String(b.known_at))).map((r: any) => `${String(r.known_at).slice(5, 16)} ${r.status}`).join(" → ")}</td><td className="l">{rs[rs.length - 1].reason_raw}</td><td className="l dim">{rs[0].source} · tier {rs[0].tier}</td></tr>)}</tbody></table>
        )}
      </Section>
      <Section title="Recent Q2 forecasts for this player's games" note="forecast frozen at Q2 12:00 from cutoff-eligible information; actual outcomes hidden until revealed on the game page">
        {recent.length === 0 ? <div className="mini dim">—</div> : <div className="mini">{recent.map((g: any) => <a key={g[1]} href={`#/q2/${g[1]}`} className="btn sm" style={{ marginRight: 6 }}>{g[0]} · open Q2 readiness</a>)}</div>}
      </Section>
    </div>
  );
}
