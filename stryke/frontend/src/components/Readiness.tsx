// MACHINE READINESS — operational and statistical diagnostics computed from persisted evidence (/api/readiness/*).
// Statuses are never set by hand: every gate shows the exact check and evidence behind it.
import { useEffect, useMemo, useState } from "react";
import { getJson, Meta, postJson } from "../api";
import { fmt3, pct } from "./advanced/charts";
import { Section } from "./advanced/AdvancedStats";
import { Categories, ExtraData, ExtraLive, ExtraModels } from "./ReadinessExtra";

const f3 = (v: any, d = 3) => (v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));
const STATUS_CLASS: Record<string, string> = { READY: "official", "READY WITH DOCUMENTED LIMITATIONS": "expected", "NOT READY": "projected", BLOCKED: "stale" };

export function StatusTag({ s }: { s?: string | null }) {
  if (!s) return <span className="tag stale">unknown</span>;
  return <span className={"tag " + (STATUS_CLASS[s] || "stale")}>{s}</span>;
}

export function ReadinessPage({ meta, sub, query }: { meta: Meta; sub: string; query: URLSearchParams }) {
  const tabs: [string, string][] = [["overview", "Readiness"], ["data", "Data"], ["models", "Models"], ["live", "Live"], ["history", "Historical testing"], ["docs", "Docs"]];
  const cur = tabs.some((t) => t[0] === sub) ? sub : "overview";
  return (
    <div>
      <div className="page-h"><h1>MACHINE readiness</h1><span className="muted">STRYKE → MACHINE boundary · every status is computed from persisted evidence · no simulation runs here</span></div>
      <div className="tabs" style={{ position: "static" }}>{tabs.map(([k, l]) => <a key={k} href={`#/readiness/${k}`}><button className={cur === k ? "on" : ""}>{l}</button></a>)}</div>
      {cur === "overview" && <OverviewTab />}
      {cur === "data" && <DataTab />}
      {cur === "models" && <ModelsTab />}
      {cur === "live" && <LiveTab />}
      {cur === "history" && <HistoryTab meta={meta} query={query} />}
      {cur === "docs" && <DocsTab slug={query.get("page")} />}
    </div>
  );
}

// ------------------------------------------------------------------ overview
function OverviewTab() {
  const [st, setSt] = useState<any>(null);
  const [jobs, setJobs] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const load = () => { getJson<any>("/api/readiness/status").then(setSt).catch((e) => setErr(e.message)); getJson<any>("/api/readiness/jobs").then(setJobs).catch(() => null); };
  useEffect(() => { load(); const h = setInterval(() => getJson<any>("/api/readiness/jobs").then(setJobs).catch(() => null), 5000); return () => clearInterval(h); }, []);
  if (err) return <div className="err">{err}</div>;
  if (!st) return <div className="spin">Computing readiness from evidence…</div>;
  const groups = ["hard", "statistical", "coverage"];
  return (
    <div className="advanced">
      <div className="toolbar"><span className="caps">Overall</span><StatusTag s={st.overall} /><span className="mini">computed {st.computed_at} · {Object.entries(st.counts || {}).map(([k, v]) => `${k}: ${v}`).join(" · ")}</span><span className="grow" />
        <button className="btn sm" onClick={() => postJson<any>("/api/readiness/run/status").then(setSt)}>recompute from evidence</button></div>
      <Categories st={st} />
      <Section title="Subsystems" note="READY / READY WITH DOCUMENTED LIMITATIONS / NOT READY / BLOCKED — rolled up from the gates below">
        <table className="t"><tbody>{Object.entries(st.subsystems || {}).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td className="l"><StatusTag s={v} /></td></tr>)}</tbody></table>
      </Section>
      {groups.map((g) => (
        <Section key={g} title={g === "hard" ? "Hard correctness gates" : g === "statistical" ? "Statistical quality gates" : "Coverage and live-operation gates"} note="click a gate to see the exact check, threshold and evidence">
          <table className="t"><thead><tr><th className="l">gate</th><th className="l">status</th><th className="l">evidence</th></tr></thead>
            <tbody>{(st.gates || []).filter((x: any) => x.group === g).map((x: any) => <tr key={x.id} className={open === x.id ? "sel" : ""} onClick={() => setOpen(open === x.id ? null : x.id)} style={{ cursor: "pointer" }}>
              <td className="l">{x.name}</td><td className="l"><StatusTag s={x.status} /></td><td className="l mini">{open === x.id ? <><div><b>check:</b> {x.check}</div><div><b>threshold:</b> {String(x.threshold)}</div><div><b>evidence:</b> {x.evidence}</div></> : x.evidence?.slice(0, 140)}</td></tr>)}</tbody></table>
        </Section>
      ))}
      <Section title="Evidence jobs" note="run inside the API process (single DuckDB writer); results persist under state/readiness/">
        <JobButtons jobs={jobs} refresh={load} />
      </Section>
    </div>
  );
}

const JOBS: [string, string, string][] = [["coverage", "coverage report", "/api/readiness/run/coverage"], ["reconstruction", "reconstruction audit (+coverage)", "/api/readiness/run/reconstruction"], ["features_audit", "24-feature audit", "/api/readiness/run/features-audit"],
  ["q2_dataset", "Q2 paths + labels + features", "/api/readiness/run/q2-dataset"], ["benchmarks", "Q2 benchmarks M1–M5 walk-forward", "/api/readiness/run/benchmarks"], ["assimilation", "Q1→Q2 assimilation", "/api/readiness/run/assimilation"],
  ["transitions", "transition estimators eval", "/api/readiness/run/transitions"], ["rotation_eval", "rotation evaluation", "/api/readiness/run/rotation-eval"], ["ablation_events", "baselines A–E ablation", "/api/readiness/run/ablation-events"],
  ["dependence", "dependence checks", "/api/readiness/run/dependence"], ["parity", "parity harness", "/api/readiness/run/parity"], ["acceptance", "acceptance experiment (M1–M7 + families)", "/api/readiness/run/acceptance"], ["tests", "pytest (temp store)", "/api/readiness/run/tests"],
  ["contamination", "contamination impact", "/api/readiness/run/contamination"], ["availability_targets", "availability targets", "/api/readiness/run/availability-targets"], ["rotation_openers", "opener investigation", "/api/readiness/run/rotation-openers"],
  ["load_enrichment", "load M6/M7 enrichment", "/api/readiness/run/load-enrichment"], ["ablation_q2", "M7 family ablation", "/api/readiness/run/ablation-q2"], ["kernel", "event kernel + timing", "/api/readiness/run/kernel"], ["latent", "dependence / latent", "/api/readiness/run/latent"],
  ["early_season", "ten-game launch", "/api/readiness/run/early-season"], ["inq2", "in-Q2 updating + bands", "/api/readiness/run/inq2"], ["wp", "win-probability dataset", "/api/readiness/run/wp"], ["enrichment_probe", "NBA Stats probe", "/api/readiness/run/enrichment-probe"]];

function JobButtons({ jobs, refresh }: { jobs: any; refresh: () => void }) {
  return (
    <div className="toolbar" style={{ gap: 6 }}>
      {JOBS.map(([k, label, url]) => { const j = jobs?.[k]; return <button key={k} className="btn sm" disabled={j?.running} title={j?.phase || ""} onClick={() => postJson<any>(url).then(refresh)}>{label}{j?.running ? ` · ${j.phase || "running"}` : j?.error ? " · failed" : j?.finished_at ? " ✓" : ""}</button>; })}
    </div>
  );
}

// ------------------------------------------------------------------ data
function DataTab() {
  const [cov, setCov] = useState<any>(null);
  const [rq, setRq] = useState<any>(null);
  const [ds, setDs] = useState<any>(null);
  useEffect(() => { getJson<any>("/api/readiness/coverage").then(setCov).catch(() => null); getJson<any>("/api/readiness/reconstruction").then(setRq).catch(() => null); getJson<any>("/api/q2/dataset").then(setDs).catch(() => null); }, []);
  return (
    <div className="advanced">
      <Section title="Historical coverage (stored vs expected)" note={cov?.generated_at ? `generated ${cov.generated_at} · coverage ≠ correctness` : "run the coverage job"}>
        {cov?.rows ? <table className="t"><thead><tr><th className="l">season</th><th className="l">comp</th><th>expected</th><th>final</th><th>gap</th><th>PBP ok</th><th>box ok</th><th>poss</th><th>lineups ok</th><th>unresolved</th><th>score ok</th><th>ESPN</th><th>strict</th><th>recon</th><th>quarantined</th><th>excluded</th></tr></thead>
          <tbody>{cov.rows.map((r: any) => <tr key={r.season + r.stype}><td className="l">{r.season}</td><td className="l">{r.stype}</td><td>{r.expected_completed ?? "—"}</td><td>{r.final}</td><td className={r.coverage_gap ? "stale" : ""}>{r.coverage_gap ?? "—"}</td><td>{r.pbp_complete}</td><td>{r.box_complete}</td><td>{r.possessions_reconstructed}</td><td>{r.lineups_valid}</td><td>{r.lineups_unresolved}</td><td>{r.score_reconciled}</td><td>{r.espn_sourced}</td><td>{r.eligible_strict}</td><td>{r.eligible_reconstructed}</td><td>{r.quarantined}</td><td>{r.excluded_from_evaluation}</td></tr>)}</tbody></table> : <div className="mini dim">no coverage report yet</div>}
        {cov?.notes && <ul className="mini">{cov.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>}
      </Section>
      <Section title="Reconstruction quality (mandatory invariants)" note={rq ? `${rq.n_games} games audited · ${rq.n_quarantined} quarantined · reasons ${JSON.stringify(rq.quarantine_reasons)}` : "run the reconstruction audit"}>
        {rq?.rows && <table className="t"><thead><tr><th className="l">season</th><th className="l">comp</th><th className="l">source</th><th>games</th><th>ok</th><th>tolerance</th><th>quarantined</th><th>strict %</th><th>recon %</th><th>non-5 segs</th><th>non-5 s</th><th>clock viol.</th><th>bad steps</th><th>unresolved ev.</th><th>score mismatch</th><th>min fail</th><th>stat fail</th><th>mean |Δmin|</th><th>FGM gap</th></tr></thead>
          <tbody>{rq.rows.map((r: any) => <tr key={r.season + r.stype + r.source}><td className="l">{r.season}</td><td className="l">{r.stype}</td><td className="l">{r.source}</td><td>{r.games}</td><td>{r.ok}</td><td>{r.tolerance_only}</td><td>{r.quarantined}</td><td>{pct(r.coverage_pct.eligible_strict, 0)}</td><td>{pct(r.coverage_pct.eligible_reconstructed, 0)}</td><td>{r.non5_segments}</td><td>{Math.round(r.non5_seconds)}</td><td>{r.clock_violations}</td><td>{r.bad_score_steps}</td><td>{r.unresolved_events}</td><td>{r.score_mismatch_games}</td><td>{r.minutes_fail}</td><td>{r.stat_fail}</td><td>{f3(r.mean_max_min_diff, 2)}</td><td>{f3(r.mean_fgm_gap, 2)}</td></tr>)}</tbody></table>}
        {rq && <div className="mini">tolerances: {JSON.stringify(rq.tolerances)} · {rq.feature_eligibility_consequence}</div>}
      </Section>
      <ExtraData />
      <Section title="Q2 trajectory dataset (future labels, evaluation access only)" note={ds ? `tables ${JSON.stringify(ds.counts)}` : "run the Q2 dataset job"}>
        {ds?.coverage && <table className="t"><thead><tr><th className="l">season</th><th className="l">comp</th><th>games</th><th>ok</th><th>events</th><th>subs</th><th>non-5</th><th>score issues</th><th>clock issues</th><th>box mismatch</th></tr></thead>
          <tbody>{ds.coverage.map((r: any) => <tr key={r.season + r.stype}><td className="l">{r.season}</td><td className="l">{r.stype}</td><td>{r.games}</td><td>{r.ok}</td><td>{r.events}</td><td>{r.subs}</td><td>{r.non5}</td><td>{r.score_issues}</td><td>{r.clock_issues}</td><td>{r.box_mismatch}</td></tr>)}</tbody></table>}
        {ds?.label_distribution?.n > 0 && <div className="mini">label distribution over {ds.label_distribution.n} ok games — Q2 total mean {f3(ds.label_distribution.q2_total.mean, 1)} sd {f3(ds.label_distribution.q2_total.sd, 1)} · margin change sd {f3(ds.label_distribution.q2_margin_change.sd, 1)} · P(no lead change) {pct(ds.label_distribution.lead_changes.p_zero, 0)} · P(run ≥ 8) {pct(ds.label_distribution.largest_run.p_ge_8, 0)} · P(path visits both +5 and −5) {pct(ds.label_distribution.excursion.p_both_sides_ge5, 1)} · threshold hit rates {Object.entries(ds.label_distribution.threshold_hit_rate).map(([k, v]: any) => `${k}:${pct(v, 0)}`).join(" ")}</div>}
      </Section>
    </div>
  );
}

// ------------------------------------------------------------------ models
function ModelsTab() {
  const [rot, setRot] = useState<any>(null);
  const [bench, setBench] = useState<any>(null);
  const [abl, setAbl] = useState<any>(null);
  const [tr, setTr] = useState<any>(null);
  const [asm, setAsm] = useState<any>(null);
  const [fa, setFa] = useState<any>(null);
  const [dep, setDep] = useState<any>(null);
  useEffect(() => { for (const [u, s] of [["/api/readiness/rotation", setRot], ["/api/readiness/benchmarks", setBench], ["/api/readiness/ablation", setAbl], ["/api/readiness/transitions", setTr], ["/api/readiness/assimilation", setAsm], ["/api/readiness/features", setFa], ["/api/readiness/dependence", setDep]] as [string, any][]) getJson<any>(u).then(s).catch(() => null); }, []);
  const seasons = rot?.seasons ? Object.entries(rot.seasons).filter(([, v]: any) => v.participation) : [];
  const bm = bench?.pooled ? Object.keys(bench.pooled) : [];
  return (
    <div className="advanced">
      <Section title="Rotation engine (Q2 12:00 cutoff, chronological)" note={rot?.ran_at ? `ran ${rot.ran_at} · model vs Q1-rule / last-10 baselines · candidate universe = groups A–C` : "run the rotation evaluation"}>
        {seasons.length > 0 && <table className="t"><thead><tr><th className="l">season</th><th>team-games</th><th>participation Brier</th><th>joint top-1 model</th><th>Q1-rule</th><th>last-10</th><th>joint log loss model</th><th>Q1-rule</th><th>minutes MAE</th><th>80% cov</th><th>occupancy |err| min</th><th>return-to-court Brier</th><th>exits pred/real</th></tr></thead>
          <tbody>{seasons.map(([s, v]: any) => <tr key={s}><td className="l">{s}</td><td>{v.n_team_games}</td><td>{f3(v.participation.brier.mean, 4)}</td><td>{f3(v.opener_joint.model.top1.mean)}</td><td>{f3(v.opener_joint.q1_rule.top1.mean)}</td><td>{f3(v.opener_joint.last10.top1.mean)}</td><td>{f3(v.opener_joint.model.logloss.mean)}</td><td>{f3(v.opener_joint.q1_rule.logloss.mean)}</td><td>{f3(v.minutes.mae.mean, 2)}</td><td>{pct(v.minutes.cov80.mean, 0)}</td><td>{f3(v.occupancy.abs_err_minutes_per_team.mean, 1)}</td><td>{f3(v.return_to_court.brier?.mean, 3)}</td><td>{Math.round(v.substitution_hazard.total_predicted_exits)}/{v.substitution_hazard.total_realised_exits}</td></tr>)}</tbody></table>}
        {seasons.length > 0 && <Reliability title="participation reliability (latest season)" rows={(seasons[seasons.length - 1][1] as any).participation.reliability} />}
        {seasons.length > 0 && <div className="mini">by role (latest): {Object.entries((seasons[seasons.length - 1][1] as any).by_role).map(([k, v]: any) => `${k}: Brier ${f3(v.enter_brier, 3)} (p̄ ${f3(v.enter_mean_p, 2)} / obs ${f3(v.enter_obs_rate, 2)}, min MAE ${f3(v.minutes_mae, 2)}, n ${v.n})`).join(" · ")}</div>}
        {seasons.length > 0 && <div className="mini">by report status (latest): {Object.entries((seasons[seasons.length - 1][1] as any).by_report_status).map(([k, v]: any) => `${k}: Brier ${f3(v.enter_brier, 3)} n ${v.n}`).join(" · ")}</div>}
      </Section>
      <Section title="Q2 outcome benchmarks (joint home/away Gaussian, walk-forward across seasons)" note={bench ? `run ${bench.run_id} · models trained on earlier seasons only · λ fixed` : "run the benchmarks job"}>
        {bm.length > 0 && <table className="t"><thead><tr><th className="l">model</th><th>n</th><th>MAE home</th><th>MAE away</th><th>MAE margin</th><th>MAE total</th><th>CRPS margin</th><th>CRPS total</th><th>log score</th><th>cov80 margin</th><th>cov80 total</th><th>Brier P(home wins Q2)</th><th>resid corr</th><th>Δ CRPS margin vs M1</th></tr></thead>
          <tbody>{bm.map((m) => { const a = bench.pooled[m]; const d = bench.pooled_improvement_vs_M1?.[m]?.crps_margin; return <tr key={m}><td className="l">{m}</td><td>{a.ae_margin?.n}</td><td>{f3(a.ae_home?.mean, 2)}</td><td>{f3(a.ae_away?.mean, 2)}</td><td>{f3(a.ae_margin?.mean, 2)}</td><td>{f3(a.ae_total?.mean, 2)}</td><td>{f3(a.crps_margin?.mean)}</td><td>{f3(a.crps_total?.mean)}</td><td>{f3(a.logscore?.mean)}</td><td>{pct(a.cov80_margin?.mean, 0)}</td><td>{pct(a.cov80_total?.mean, 0)}</td><td>{f3(a.brier_home_wins?.mean, 4)}</td><td>{f3(a.realised_resid_corr)}</td><td className={d?.significant && d.mean < 0 ? "official" : ""}>{d ? `${f3(d.mean)} [${f3(d.lo)}, ${f3(d.hi)}]` : "—"}</td></tr>; })}</tbody></table>}
        {bm.length > 0 && <div className="mini">PIT histogram (margin, {bm[bm.length - 1]}): {(bench.pooled[bm[bm.length - 1]].pit_hist_margin || []).join(" ")} · by season: {Object.entries(bench.seasons || {}).map(([s, v]: any) => `${s} (${v.mode}, n ${v.n_test_games})`).join(" · ")}</div>}
        {abl?.q2_families?.families && <div className="mini">family ablation of {abl.q2_families.base_model} ({abl.q2_families.n_games} games): {Object.entries(abl.q2_families.families).map(([f, v]: any) => `${f}: Δ CRPS margin when removed ${f3(v.removed_delta.crps_margin.mean)} [${f3(v.removed_delta.crps_margin.lo)}, ${f3(v.removed_delta.crps_margin.hi)}]`).join(" · ")}</div>}
      </Section>
      <Section title="Q1 → Q2 assimilation" note={asm ? `train ${asm.train_seasons.join(", ")} → test ${asm.test_seasons.join(", ")}` : "run the assimilation job"}>
        {asm && <>
          <div className="mini">team: prior MAE {f3(asm.team_eval.ae_prior.mean, 3)} → posterior {f3(asm.team_eval.ae_post.mean, 3)} (naive "Q2 = Q1" {f3(asm.team_eval.ae_naive_q1.mean, 3)}); Δ {f3(asm.team_eval.post_minus_prior_mae.mean)} [{f3(asm.team_eval.post_minus_prior_mae.lo)}, {f3(asm.team_eval.post_minus_prior_mae.hi)}] · Q1 scoring persistence slope {f3(asm.team.q1_scoring_persistence_slope)} · variance explained by Q1 {pct(asm.team.fit_quality.variance_explained_by_q1, 1)}</div>
          <table className="t"><thead><tr><th className="l">Q1 evidence</th><th>carry-over pts / sd (univariate)</th><th>90% CI</th><th>joint weight pts / sd</th></tr></thead>
            <tbody>{Object.entries(asm.team.univariate_carry_over).map(([k, v]: any) => <tr key={k}><td className="l" title={v.description}>{k}</td><td>{f3(v.carry_over_pts_per_sd)}</td><td className="dim">[{f3(v.lo)}, {f3(v.hi)}]</td><td>{f3(asm.team.update.weights_pts_per_sd[k])}</td></tr>)}</tbody></table>
          <div className="mini">player shot share: k = {asm.player.k} (binomial NLL per team FGA: prior {f3(asm.player_eval.nll_per_fga.prior, 4)}, naive Q1 {f3(asm.player_eval.nll_per_fga.naive_q1, 4)}, posterior {f3(asm.player_eval.nll_per_fga.posterior, 4)}) · {asm.player_eval.verdict}</div>
          <Reliability title="posterior Q2 share reliability" rows={asm.player_eval.reliability_posterior_share} />
        </>}
      </Section>
      <ExtraModels />
      <Section title="Event models: baselines A–E (held-out games after a chronological split)" note={abl?.events ? Object.keys(abl.events).join(", ") : "run the ablation job"}>
        {abl?.events && Object.entries(abl.events).map(([s, r]: any) => <div key={s}><div className="caps">{s} · split {r.split} · {r.n_test_games} games · bundle {r.bundle?.slice(-20)}</div>
          <table className="t"><thead><tr><th className="l">task</th><th>n</th><th>A league</th><th>B team</th><th>C last-10</th><th>D player+lineup</th><th>E STRYKE</th><th>Δ E vs A</th><th>Δ D vs A</th></tr></thead>
            <tbody>{Object.entries(r.tasks).map(([t, v]: any) => { const k = v.models.A?.logloss != null ? "logloss" : "mae_median_forecast"; return <tr key={t}><td className="l">{t}</td><td>{v.n}</td>{["A", "B", "C", "D", "E"].map((m) => <td key={m}>{f3(v.models[m]?.[k])}</td>)}<td className={v.delta_vs_A.E?.better ? "official" : ""}>{v.delta_vs_A.E ? `${f3(v.delta_vs_A.E.mean, 4)} [${f3(v.delta_vs_A.E.lo, 4)}, ${f3(v.delta_vs_A.E.hi, 4)}]` : "—"}</td><td>{v.delta_vs_A.D ? `${f3(v.delta_vs_A.D.mean, 4)}` : "—"}</td></tr>; })}</tbody></table>
          {r.tasks.make?.models?.E?.reliability && <Reliability title="shot make reliability (E)" rows={r.tasks.make.models.E.reliability} />}
        </div>)}
      </Section>
      <Section title="Q2 event-transition estimators" note={tr ? `evaluated on held-out Q2 events of ${Object.keys(tr.seasons).length} seasons` : "run the transitions job"}>
        {tr && <table className="t"><thead><tr><th className="l">season</th><th>possessions</th>{["possession_outcome_by_clock", "rebound_kind_after_miss", "foul_type", "turnover_type"].map((t) => <th key={t}>{t} model / uniform / prev</th>)}<th>P(made) max |p̄−obs|</th></tr></thead>
          <tbody>{Object.entries(tr.seasons).map(([s, v]: any) => v.unsupported ? null : <tr key={s}><td className="l">{s}</td><td>{v.n_possessions}</td>{["possession_outcome_by_clock", "rebound_kind_after_miss", "foul_type", "turnover_type"].map((t) => <td key={t}>{f3(v.tasks[t].logloss.model)} / {f3(v.tasks[t].logloss.uniform)} / {f3(v.tasks[t].logloss.prev_season)}</td>)}<td>{f3(Math.max(...v.tasks.possession_outcome_by_clock.reliability_p_made_fg.filter((x: any) => x.n >= 200).map((x: any) => Math.abs(x.mean_p - x.obs))), 3)}</td></tr>)}</tbody></table>}
      </Section>
      <Section title="Dependence checks" note={dep ? `seasons ${dep.seasons.join(", ")}` : "run the dependence job"}>
        {dep && <table className="t"><thead><tr><th className="l">relationship</th><th>statistic</th><th>90% CI</th><th>n</th><th className="l">modelled as</th></tr></thead>
          <tbody>{Object.entries(dep.checks).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>{f3(v.corr ?? v.excess_share_variance_across_lineups, 3)}</td><td className="dim">{v.lo != null ? `[${f3(v.lo, 3)}, ${f3(v.hi, 3)}]` : "—"}</td><td>{v.n ?? v.n_player_games ?? v.n_shots ?? "—"}</td><td className="l mini">{v.model_statement || v.note}</td></tr>)}</tbody></table>}
        {dep && <ul className="mini">{dep.interface_consequences.map((c: string) => <li key={c}>{c}</li>)}</ul>}
      </Section>
      <Section title="24 advanced feature families (audit)" note={fa ? `${fa.computed_on_sample}/${fa.n_features} compute on the sample · ${fa.with_eff_n} expose eff_n · ${fa.with_uncertainty} expose intervals · ${fa.validated_out_of_sample} have a held-out task` : "run the feature audit"}>
        {fa && <table className="t"><thead><tr><th>#</th><th className="l">feature</th><th className="l">family</th><th>impl</th><th>computes</th><th>uncertainty</th><th>eff n</th><th>quality</th><th>API</th><th>UI refs</th><th>docs refs</th><th>tests</th><th className="l">validation task</th></tr></thead>
          <tbody>{fa.rows.map((r: any) => <tr key={r.id}><td>{r.n}</td><td className="l">{r.name} <span className="dim">{r.id}</span></td><td className="l">{r.family}</td><td>{r.impl_resolves ? "✓" : "✗"}</td><td>{r.computed_on_sample ? "✓" : r.sample_reason || "✗"}</td><td>{r.uncertainty_field ? "✓" : "—"}</td><td>{r.eff_n_field ? "✓" : "—"}</td><td>{r.quality_flag ? "✓" : "—"}</td><td>{r.api ? "✓" : "—"}</td><td>{r.dashboard_refs}</td><td>{r.docs_refs}</td><td>{r.tests_refs}</td><td className="l mini">{r.validation_task}</td></tr>)}</tbody></table>}
      </Section>
    </div>
  );
}

function Reliability({ title, rows }: { title: string; rows: any[] }) {
  if (!rows?.length) return null;
  return <div className="mini" style={{ marginTop: 6 }}><span className="caps">{title}</span> {rows.map((r: any) => `${r.bucket}: p̄ ${f3(r.mean_p, 2)} obs ${f3(r.obs, 2)} (n ${r.n ?? r.n_fga})`).join(" · ")}</div>;
}

// ------------------------------------------------------------------ live
function LiveTab() {
  const [live, setLive] = useState<any>(null);
  const [par, setPar] = useState<any>(null);
  useEffect(() => { getJson<any>("/api/readiness/live", { refresh: true }).then(setLive).catch(() => null); getJson<any>("/api/readiness/parity").then(setPar).catch(() => null); }, []);
  return (
    <div className="advanced">
      <Section title="Live 2026-27 readiness" note={live ? `checked ${live.checked_at} · ${live.verdict}` : "…"}>
        {live && <table className="t"><thead><tr><th className="l">required input</th><th className="l">adapter / evidence</th><th>archived rows</th><th className="l">status</th></tr></thead>
          <tbody>{live.capabilities.map((c: any) => <tr key={c.input}><td className="l">{c.input}</td><td className="l mini">{c.adapter}</td><td>{c.archived_rows ?? "—"}</td><td className="l"><span className={"tag " + (c.status === "VERIFIED" ? "official" : c.status === "PARTIAL" ? "stale" : "projected")}>{c.status}</span></td></tr>)}</tbody></table>}
        {live && <div className="mini">staleness: last archive receipt {live.staleness.last_archive_rx || "never"} ({live.staleness.seconds_since_last_rx != null ? `${Math.round(live.staleness.seconds_since_last_rx)} s ago` : "—"}) · tier-A snapshots {live.tier_a_snapshots.n} · 2026-27 stored: {JSON.stringify(live.season_2026_27.stored)} · regular season starts {live.season_2026_27.regular_season_starts} · {live.season_2026_27.note}</div>}
        {live?.latency?.games?.length > 0 && <table className="t"><thead><tr><th className="l">game</th><th>responses</th><th>latency median s</th><th>p90</th><th>max</th><th>poll gap median</th><th>stale gaps &gt;120 s</th></tr></thead><tbody>{live.latency.games.map((g: any) => <tr key={g.gid}><td className="l">{g.gid}</td><td>{g.responses}</td><td>{f3(g.latency_s.median, 1)}</td><td>{f3(g.latency_s.p90, 1)}</td><td>{f3(g.latency_s.max, 1)}</td><td>{f3(g.poll_gap_s.median, 1)}</td><td>{g.poll_gap_s.stale_gaps_gt_120s}</td></tr>)}</tbody></table>}
        {live && <ul className="mini">{live.degraded_states.map((d: string) => <li key={d}>{d}</li>)}</ul>}
        {live?.sources?.sources && <div className="mini">sources: {live.sources.sources.map((s: any) => `${s.id}: ${s.ok ? "ok" : "down"}`).join(" · ")}</div>}
      </Section>
      <ExtraLive />
      <Section title="Live / historical parity" note={par ? `${par.summary.n} games · ${par.summary.all_parity ? "PARITY" : "DEFECTS: " + par.summary.failed_tests.join(", ")} · live-archive streams: ${par.summary.live_archive_games}` : "run the parity job"}>
        {par && <table className="t"><thead><tr><th className="l">game</th><th className="l">stream</th><th className="l">tier</th>{Object.keys(par.games.find((g: any) => g.tests)?.tests || {}).map((t) => <th key={t}>{t}</th>)}<th className="l">verdict</th></tr></thead>
          <tbody>{par.games.filter((g: any) => g.tests).map((g: any) => <tr key={g.gid}><td className="l">{g.gid}</td><td className="l mini">{g.stream_source}</td><td className="l">{g.tier}</td>{Object.values(g.tests).map((t: any, i) => <td key={i}>{t.pass === true ? "✓" : t.pass === false ? "✗" : "n/a"}</td>)}<td className="l">{g.verdict}</td></tr>)}</tbody></table>}
      </Section>
    </div>
  );
}

// ------------------------------------------------------------------ historical testing
function HistoryTab({ meta, query }: { meta: Meta; query: URLSearchParams }) {
  const [season, setSeason] = useState(query.get("season") || "2025-26");
  const [games, setGames] = useState<any[]>([]);
  const [gid, setGid] = useState<string | null>(query.get("gid"));
  const [ctx, setCtx] = useState<any>(null);
  const [labels, setLabels] = useState<any>(null);
  const [path, setPath] = useState<any>(null);
  const [rq, setRq] = useState<any>(null);
  const [fc, setFc] = useState<any[]>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { getJson<any>("/api/q2/games", { season }).then((r) => setGames(r.games)).catch(() => setGames([])); }, [season]);
  useEffect(() => {
    if (!gid) return;
    setCtx(null); setLabels(null); setPath(null); setErr(null);
    getJson<any>(`/api/q2/context/${gid}`, { features: false }).then(setCtx).catch((e) => setErr(e.message));
    getJson<any>(`/api/readiness/reconstruction/${gid}`).then(setRq).catch(() => setRq(null));
    getJson<any>(`/api/q2/forecasts/${gid}`).then((r) => setFc(r.rows)).catch(() => setFc([]));
  }, [gid]);
  const tm = (tri: string) => meta.teams.find((t) => t.tri === tri)?.name || tri;
  const rot = ctx?.predictive?.rotation || {};
  const names = useMemo(() => { const m: Record<string, string> = {}; for (const [, groups] of Object.entries(ctx?.observed?.player_groups || {})) for (const members of Object.values(groups as any)) for (const x of members as any[]) m[String(x.pid)] = x.name || String(x.pid); return m; }, [ctx]);
  const nm = (p: any) => names[String(p)] || String(p);
  return (
    <div className="advanced">
      <div className="toolbar"><span className="caps">Season</span><select value={season} onChange={(e) => setSeason(e.target.value)}>{Array.from(new Set(meta.options.map((o) => o.season))).map((s) => <option key={s} value={s}>{s}</option>)}</select>
        <span className="caps">Game</span><select value={gid || ""} onChange={(e) => setGid(e.target.value || null)}><option value="">— pick a game —</option>{games.map((g) => <option key={g.gid} value={g.gid}>{g.date} {g.away} @ {g.home} {g.quality !== "ok" ? `· ${g.quality}` : ""}{g.has_features ? "" : " · no features"}</option>)}</select>
        <span className="mini">cutoff = Q2 12:00 (last Q1 wallclock + 45 s) · inputs are cutoff-eligible only · realised Q2 is revealed only on request</span></div>
      {err && <div className="err">{err}</div>}
      {gid && !ctx && !err && <div className="spin">Building the Q2PredictionContext…</div>}
      {ctx?.unsupported && <div className="mini stale">unsupported: {ctx.reason}</div>}
      {ctx && !ctx.unsupported && <>
        <Section title={`Input snapshot · ${tm(ctx.observed.away)} @ ${tm(ctx.observed.home)}`} note={<>tier {ctx.metadata.replay_tier} · cutoff {ctx.observed.cutoff} · latest Q1 observation {ctx.metadata.actual_latest_observation} · hash {ctx.context_id} · <span className={"tag " + (ctx.validation.valid ? "official" : "stale")}>{ctx.validation.valid ? "contract valid" : "invalid: " + ctx.validation.problems.join("; ")}</span></>}>
          <div className="mini">Q1 score {ctx.observed.q1_score?.home}–{ctx.observed.q1_score?.away} (home–away) · possession at Q2 12:00: {ctx.observed.possession_entitlement.team || "unresolved"} (p {ctx.observed.possession_entitlement.p ?? "—"}; {ctx.observed.possession_entitlement.basis}) · Q1 team fouls {JSON.stringify(ctx.observed.team_fouls_q1.fouls_by_team)} · Q1 subs {ctx.observed.q1_subs?.length} · source quality: {ctx.observed.source_quality.limitations?.join("; ") || "none"}</div>
          <div className="mini">versions: {JSON.stringify(ctx.metadata.feature_versions)} · models: {JSON.stringify(ctx.metadata.model_versions)} · training cutoffs: {JSON.stringify(ctx.metadata.training_cutoffs)}</div>
          {rq && <div className="mini">reconstruction quality: {rq.quality} · strict-eligible {String(rq.eligible_strict)} · non-5 segments {rq.n_non5_segments} · unresolved events {rq.n_unresolved_events} · |Δmin| {f3(rq.max_min_diff, 2)} · pts diff {rq.pts_diff}</div>}
          <div className="cols c2">{[ctx.observed.home, ctx.observed.away].map((team) => <div key={team}><div className="caps">{tm(team)} — known at the cutoff</div>{Object.entries(ctx.observed.player_groups[team] || {}).filter(([, m]: any) => m.length).map(([g, members]: any) => <div key={g} className="mini"><b>{g.replace(/_/g, " ")}</b>: {members.map((m: any) => `${m.name || m.pid}${m.q1_minutes ? ` ${m.q1_minutes.toFixed(1)}′` : ""}${m.q1_fouls ? ` ${m.q1_fouls}PF` : ""}${m.report_status ? ` [${m.report_status}]` : ""}`).join(" · ")}</div>)}</div>)}</div>
        </Section>
        <Section title="Predicted Q2 rotation (frozen at the cutoff)" note={`rotation model ${ctx.predictive.rotation_model_id || "none"}`}>
          <div className="cols c2">{[ctx.observed.home, ctx.observed.away].map((team) => { const f = rot[team]; return <div key={team}><div className="caps">{tm(team)}</div>{f ? <><table className="t"><thead><tr><th className="l">Q2-opening five (joint)</th><th>p</th></tr></thead><tbody>{f.q2_opening_lineups.slice(0, 5).map((L: any) => <tr key={L.lineup} className={labels && labels[team]?.q2_open_lineup === L.lineup ? "sel" : ""}><td className="l">{L.pids.map(nm).join(" · ")}</td><td>{pct(L.p, 1)}</td></tr>)}</tbody></table>
            <table className="t"><thead><tr><th className="l">player</th><th>grp</th><th>P(enter)</th><th>P(open)</th><th>E[min]</th><th>80%</th><th>P(half)</th>{labels && <><th className="rev">actual min</th><th className="rev">opened</th></>}</tr></thead><tbody>{f.players.slice().sort((a: any, b: any) => b.expected_q2_minutes - a.expected_q2_minutes).map((p: any) => { const L = labels?.[team]?.players?.[String(p.pid)]; return <tr key={p.pid}><td className="l">{p.name || p.pid}</td><td>{p.group}</td><td>{pct(p.p_enter_q2, 0)}</td><td>{pct(p.p_open_q2, 0)}</td><td>{fmt3(p.expected_q2_minutes, 1)}</td><td className="dim">[{fmt3(p.q2_minutes_80pct[0], 1)}, {fmt3(p.q2_minutes_80pct[1], 1)}]</td><td>{pct(p.p_on_court_at_halftime, 0)}</td>{labels && <><td className="rev">{L ? fmt3(L.q2_minutes, 1) : "0.0"}</td><td className="rev">{L?.q2_opener ? "✓" : ""}</td></>}</tr>; })}</tbody></table></> : <div className="mini stale">no rotation forecast ({ctx.predictive.reason || "no eligible model"})</div>}</div>; })}</div>
        </Section>
        <Section title="Predicted statistical distributions" note="assimilation (Q1 evidence → Q2 expectation), transition set for the predicted openers, frozen benchmark forecasts">
          {ctx.predictive.assimilation?.team ? <table className="t"><thead><tr><th className="l">team</th><th>prior Q2 pts</th><th>posterior</th><th>Q1 update</th><th className="l">largest evidence contributions</th></tr></thead><tbody>{Object.entries(ctx.predictive.assimilation.team).map(([t, v]: any) => <tr key={t}><td className="l">{tm(t)}</td><td>{f3(v.prior_q2_points, 1)}</td><td>{f3(v.posterior_q2_points, 1)}</td><td>{f3(v.q1_update, 2)}</td><td className="l mini">{v.evidence.slice().sort((a: any, b: any) => Math.abs(b.contribution_pts) - Math.abs(a.contribution_pts)).slice(0, 4).map((e: any) => `${e.name} z=${f3(e.z, 2)} → ${f3(e.contribution_pts, 2)}`).join(" · ")}</td></tr>)}</tbody></table> : <div className="mini dim">team assimilation: {ctx.predictive.assimilation?.team_note || ctx.predictive.assimilation?.team_error || "not available"}</div>}
          {ctx.predictive.assimilation?.q1_evidence_features && <div className="mini">Q1 evidence (home): {Object.entries(ctx.predictive.assimilation.q1_evidence_features[ctx.observed.home] || {}).map(([k, v]: any) => `${k} ${f3(v, 2)}`).join(" · ")}</div>}
          {ctx.predictive.transitions && !ctx.predictive.transitions.skipped && <div className="mini">transitions: {ctx.predictive.transitions.validation.valid ? "valid" : "INVALID"} · bundle {ctx.predictive.transitions.bundle?.bundle_id?.slice(-24) || ctx.predictive.transitions.bundle?.reason} · xPPP home offence {f3(ctx.predictive.transitions.bundle?.states?.home_offence?.xppp)} / away offence {f3(ctx.predictive.transitions.bundle?.states?.away_offence?.xppp)} · league Q2 outcome mix (12–9): {Object.entries(ctx.predictive.transitions.empirical?.league?.possession_outcome_by_clock?.["12-9"]?.p || {}).map(([k, v]: any) => `${k} ${pct(v, 0)}`).join(" ")}</div>}
          {ctx.predictive.transitions?.bundle?.states?.home_offence && <div className="mini">shooter distribution (home offence): {Object.entries(ctx.predictive.transitions.bundle.states.home_offence.shooter_distribution.p).map(([p, v]: any) => `${nm(p)} ${pct(v, 0)}`).join(" · ")} · terminal {Object.entries(ctx.predictive.transitions.bundle.states.home_offence.terminal_outcome.p || {}).map(([k, v]: any) => `${k} ${pct(v, 0)}`).join(" ")}</div>}
          {fc.length > 0 ? <table className="t"><thead><tr><th className="l">frozen forecast run</th><th className="l">model</th><th>μ home</th><th>μ away</th><th>σ home</th><th>σ away</th><th>ρ</th><th className="l">trained through</th><th className="l">tier</th></tr></thead><tbody>{fc.map((r: any, i) => <tr key={i}><td className="l mini">{r.run_id}</td><td className="l">{r.model}</td><td>{f3(r.mu_home, 1)}</td><td>{f3(r.mu_away, 1)}</td><td>{f3(r.sd_home, 1)}</td><td>{f3(r.sd_away, 1)}</td><td>{f3(r.rho, 2)}</td><td className="l">{r.train_through}</td><td className="l">{r.tier}</td></tr>)}</tbody></table> : <div className="mini dim">no frozen benchmark forecast for this game (run the benchmarks / acceptance job)</div>}
        </Section>
        <div className="toolbar">
          {!labels ? <button className="btn" onClick={() => { getJson<any>(`/api/rotation/labels/${gid}`, { reveal: true }).then((r) => setLabels(r.labels)).catch(() => null); getJson<any>(`/api/q2/labels/${gid}`, { reveal: true }).then((r) => setPath(r.labels)).catch(() => null); }}>reveal realised Q2 (evaluation mode)</button> : <span className="tag stale">realised Q2 revealed — Tier D labels, never an input</span>}
          <span className="grow" /><a className="btn sm" href={`#/q2/${gid}`}>rotation readiness view</a><a className="btn sm" href={`#/game/${gid}`}>game</a>
        </div>
        {path && <Section title="Realised Q2 path (labels)" note={`halftime ${path.halftime.home}–${path.halftime.away} · Q2 ${JSON.stringify(path.q2_points)} · total ${path.q2_total} · margin change ${path.q2_margin_change}`}>
          <div className="mini">lead changes {path.lead_changes.n} (first at {path.lead_changes.first_s ?? "—"} s) · MFE/MAE (home) {path.max_favorable_excursion_home}/{path.max_adverse_excursion_home} · largest runs {JSON.stringify(path.largest_run)} · longest droughts {JSON.stringify(Object.fromEntries(Object.entries(path.longest_drought_s).map(([k, v]: any) => [k, Math.round(v)])))} s · first-passage ordering {path.first_passage_ordering.join(" → ") || "none"} · possessions {JSON.stringify(path.possessions.n)} · duration median {f3(path.possessions.duration_q?.[2], 1)} s · substitutions {JSON.stringify(path.substitutions)}</div>
          <PathChart traj={path.margin_trajectory} q1={path.q1_margin} />
          {fc.length > 0 && <div className="mini">benchmark check: realised margin change {path.q2_margin_change} vs {fc.slice(0, 3).map((r: any) => `${r.model} μ ${f3(r.mu_home - r.mu_away, 1)} ± ${f3(Math.sqrt(r.sd_home ** 2 + r.sd_away ** 2 - 2 * r.rho * r.sd_home * r.sd_away), 1)}`).join(" · ")}</div>}
        </Section>}
      </>}
    </div>
  );
}

function PathChart({ traj, q1 }: { traj: { t: number; m: number }[]; q1: number }) {
  const w = 560, h = 120, pad = 24;
  const pts = [{ t: 0, m: q1 }, ...traj, { t: 720, m: traj.length ? traj[traj.length - 1].m : q1 }];
  const ms = pts.map((p) => p.m); const lo = Math.min(...ms, q1 - 2), hi = Math.max(...ms, q1 + 2);
  const sx = (t: number) => pad + (t / 720) * (w - 2 * pad); const sy = (m: number) => h - pad - ((m - lo) / (hi - lo || 1)) * (h - 2 * pad);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${sx(p.t).toFixed(1)},${sy(p.m).toFixed(1)}`).join(" ");
  return <svg viewBox={`0 0 ${w} ${h}`} width="100%" style={{ display: "block", maxWidth: 560 }}><line x1={pad} x2={w - pad} y1={sy(q1)} y2={sy(q1)} stroke="var(--fg-3)" strokeDasharray="3 3" /><line x1={pad} x2={w - pad} y1={sy(0)} y2={sy(0)} stroke="var(--line)" /><path d={d} fill="none" stroke="#8ab4f8" strokeWidth="1.5" /><text x={pad} y={10} fontSize="9" fill="var(--fg-3)">home margin over Q2 (dashed = Q1-ending margin {q1 > 0 ? "+" : ""}{q1})</text></svg>;
}

// ------------------------------------------------------------------ docs
function DocsTab({ slug }: { slug: string | null }) {
  const [pages, setPages] = useState<any[]>([]);
  const [doc, setDoc] = useState<any>(null);
  useEffect(() => { getJson<any>("/api/readiness/docs").then((r) => setPages(r.pages)).catch(() => setPages([])); }, []);
  useEffect(() => { const s = slug || pages[0]?.slug; if (!s) return; getJson<any>(`/api/readiness/docs/${s}`).then(setDoc).catch(() => setDoc(null)); }, [slug, pages.length]);
  return (
    <div className="advanced" style={{ display: "grid", gridTemplateColumns: "260px 1fr", gap: 18 }}>
      <div><div className="caps">STRYKE → MACHINE readiness</div>{pages.map((p) => <div key={p.slug}><a href={`#/readiness/docs?page=${p.slug}`} className={"mini " + ((slug || pages[0]?.slug) === p.slug ? "" : "dim")}>{p.title}</a></div>)}<div className="mini dim" style={{ marginTop: 8 }}>source: stryke/docs/machine_readiness/</div></div>
      <div className="doc">{doc ? <Markdown text={doc.markdown} /> : <div className="mini dim">select a page</div>}</div>
    </div>
  );
}

/** Minimal Markdown renderer (headings, paragraphs, lists, tables, code, inline code / bold) — no external library. */
export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n"); const out: React.ReactNode[] = []; let i = 0; let key = 0;
  const inline = (s: string) => { const parts = s.split(/(`[^`]+`|\*\*[^*]+\*\*)/g); return parts.map((p, k) => p.startsWith("`") ? <code key={k}>{p.slice(1, -1)}</code> : p.startsWith("**") ? <b key={k}>{p.slice(2, -2)}</b> : <span key={k}>{p}</span>); };
  while (i < lines.length) {
    const l = lines[i];
    if (l.startsWith("```")) { const buf: string[] = []; i++; while (i < lines.length && !lines[i].startsWith("```")) buf.push(lines[i++]); i++; out.push(<pre key={key++} className="mini" style={{ whiteSpace: "pre-wrap", background: "var(--bg-1)", padding: 8, border: "1px solid var(--line)" }}>{buf.join("\n")}</pre>); continue; }
    if (/^#{1,4} /.test(l)) { const lvl = l.match(/^#+/)![0].length; const t = l.replace(/^#+ /, ""); out.push(lvl === 1 ? <h2 key={key++}>{inline(t)}</h2> : lvl === 2 ? <h3 key={key++} style={{ marginTop: 14 }}>{inline(t)}</h3> : <div key={key++} className="caps" style={{ marginTop: 10 }}>{inline(t)}</div>); i++; continue; }
    if (l.startsWith("|")) { const rows: string[][] = []; while (i < lines.length && lines[i].startsWith("|")) { const cells = lines[i].split("|").slice(1, -1).map((c) => c.trim()); if (!cells.every((c) => /^-+$/.test(c))) rows.push(cells); i++; } out.push(<table key={key++} className="t"><thead><tr>{rows[0].map((c, k) => <th key={k} className="l">{inline(c)}</th>)}</tr></thead><tbody>{rows.slice(1).map((r, ri) => <tr key={ri}>{r.map((c, k) => <td key={k} className="l">{inline(c)}</td>)}</tr>)}</tbody></table>); continue; }
    if (/^\s*[-*] /.test(l)) { const items: string[] = []; while (i < lines.length && /^\s*[-*] /.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*] /, "")); out.push(<ul key={key++}>{items.map((it, k) => <li key={k}>{inline(it)}</li>)}</ul>); continue; }
    if (/^\s*\d+\. /.test(l)) { const items: string[] = []; while (i < lines.length && /^\s*\d+\. /.test(lines[i])) items.push(lines[i++].replace(/^\s*\d+\. /, "")); out.push(<ol key={key++}>{items.map((it, k) => <li key={k}>{inline(it)}</li>)}</ol>); continue; }
    if (l.trim() === "") { i++; continue; }
    const buf: string[] = []; while (i < lines.length && lines[i].trim() !== "" && !/^(#|\||```|\s*[-*] |\s*\d+\. )/.test(lines[i])) buf.push(lines[i++]);
    out.push(<p key={key++}>{inline(buf.join(" "))}</p>);
  }
  return <div className="md">{out}</div>;
}

// ------------------------------------------------------------------ player Q2 12:00 view (used by PlayerDetail)
export function PlayerQ2Tab({ pid, team, scope }: { pid: number; team: string | null; scope: { season: string; stype: string } }) {
  const [games, setGames] = useState<any[]>([]);
  const [gid, setGid] = useState<string>("");
  const [view, setView] = useState<any>(null);
  const [ctx, setCtx] = useState<any>(null);
  const [labels, setLabels] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { getJson<any>(`/api/players/${pid}/gamelog`, { season: scope.season, stype: scope.stype }).then((r) => { const gs = (r.games || r.rows || []).slice(0, 40); setGames(gs); if (gs[0] && !gid) setGid(gs[0].gid); }).catch(() => setGames([])); }, [pid, scope.season, scope.stype]);
  useEffect(() => { if (!gid) return; setView(null); setCtx(null); setLabels(null); setErr(null); getJson<any>(`/api/q2/player/${pid}/${gid}`).then(setView).catch((e) => setErr(e.message)); getJson<any>(`/api/q2/context/${gid}`, { features: false, transitions: true }).then(setCtx).catch(() => setCtx(null)); }, [gid, pid]);
  const f = ctx?.predictive?.rotation?.[view?.team || team || ""]; const me = f?.players?.find((p: any) => p.pid === pid);
  const st = ctx?.predictive?.transitions?.bundle?.states; const side = ctx && view?.team === ctx.observed.home ? "home_offence" : "away_offence"; const shooter = st?.[side]?.shooter_distribution?.p?.[String(pid)]; const zones = st?.[side]?.players?.find((p: any) => p.pid === pid)?.zones;
  const L = labels?.[view?.team]?.players?.[String(pid)];
  return (
    <div className="advanced">
      <div className="toolbar"><span className="caps">Game (Q2 12:00 view)</span><select value={gid} onChange={(e) => setGid(e.target.value)}>{games.map((g: any) => <option key={g.gid} value={g.gid}>{g.date} {g.matchup || `${g.opp ? "vs " + g.opp : g.gid}`}</option>)}</select><span className="mini">everything below uses only pregame information and Q1 of this game; the realised Q2 is hidden until you enter evaluation mode</span></div>
      {err && <div className="err">{err}</div>}
      {view && <Section title="Usage at the cutoff" note={`k = ${view.k} · ${view.note}`}>
        <table className="t"><thead><tr><th className="l">quantity</th><th>value</th></tr></thead><tbody>
          <tr><td className="l">pregame expected shot share (prior games, shrunk)</td><td>{pct(view.pregame_expected_shot_share, 1)} <span className="dim">(exposure {view.prior_exposure_team_fga_on} team FGA on court)</span></td></tr>
          <tr><td className="l">Q1 observed shot share</td><td>{view.q1_observed_shot_share == null ? "did not play in Q1" : `${pct(view.q1_observed_shot_share, 1)} of ${view.q1_team_fga_on_court} team FGA`}</td></tr>
          <tr><td className="l">Q1 usage surprise</td><td>{view.q1_usage_surprise == null ? "—" : (view.q1_usage_surprise > 0 ? "+" : "") + pct(view.q1_usage_surprise, 1)}</td></tr>
          <tr><td className="l">weight given to Q1 evidence</td><td>{f3(view.q1_weight, 2)}</td></tr>
          <tr><td className="l"><b>expected Q2 shot share (posterior)</b></td><td><b>{pct(view.expected_q2_shot_share, 1)}</b></td></tr>
        </tbody></table>
      </Section>}
      {ctx && !ctx.unsupported && <Section title="Rotation and lineup context at the cutoff" note={`tier ${ctx.metadata.replay_tier} · rotation model ${ctx.predictive.rotation_model_id || "none"} · context ${ctx.context_id}`}>
        {me ? <div className="mini">P(enter Q2) {pct(me.p_enter_q2, 0)} · P(open Q2) {pct(me.p_open_q2, 0)} · expected Q2 minutes {fmt3(me.expected_q2_minutes, 1)} [{fmt3(me.q2_minutes_80pct[0], 1)}, {fmt3(me.q2_minutes_80pct[1], 1)}] · P(on court at half) {pct(me.p_on_court_at_halftime, 0)} · Q1 minutes {fmt3(me.q1_minutes, 1)} · fouls {me.fouls} · group {me.group}{me.report_status ? ` · report ${me.report_status}` : ""}</div> : <div className="mini dim">not in the rotation candidate set for this game</div>}
        {f && <div className="mini">most likely Q2-opening five: {f.q2_opening_lineups[0]?.pids.map((p: number) => { for (const groups of Object.values(ctx.observed.player_groups as any)) for (const members of Object.values(groups as any)) for (const x of members as any[]) if (x.pid === p) return x.name || p; return p; }).join(" · ")} ({pct(f.q2_opening_lineups[0]?.p, 0)}) · teammates confirmed unavailable: {(ctx.observed.player_groups[view?.team]?.D_confirmed_unavailable || []).map((x: any) => x.name || x.pid).join(", ") || "none"}</div>}
        {shooter != null && <div className="mini">conditional shooter probability in the predicted opening five: {pct(shooter, 1)} · expected shot selection: {zones ? Object.entries(zones).sort((a: any, b: any) => b[1].p_zone - a[1].p_zone).slice(0, 4).map(([z, v]: any) => `${z} ${pct(v.p_zone, 0)} (make ${pct(v.p_make, 0)})`).join(" · ") : "—"}</div>}
        <div className="mini">model versions {JSON.stringify(ctx.metadata.model_versions)} · uncertainty: prior exposure {view?.prior_exposure_team_fga_on} team FGA; rotation minutes interval above; bundle p_make sd per zone in /api/q2/transitions/{gid}</div>
        <div className="toolbar">{!labels ? <button className="btn sm" onClick={() => getJson<any>(`/api/rotation/labels/${gid}`, { reveal: true }).then((r) => setLabels(r.labels)).catch(() => null)}>enter evaluation mode (reveal actual Q2)</button> : <span className="tag stale">evaluation mode — actual Q2: {L ? `${fmt3(L.q2_minutes, 1)} min, opened ${L.q2_opener ? "yes" : "no"}, entered ${L.q2_entered ? "yes" : "no"}` : "did not play in Q2"}</span>}</div>
      </Section>}
    </div>
  );
}
