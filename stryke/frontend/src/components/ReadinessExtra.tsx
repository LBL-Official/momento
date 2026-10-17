// Pre-MACHINE mandate additions to the MACHINE READINESS page: readiness categories, joint event kernel + semi-Markov
// timing, scoring dependence, early-season launch regime, availability targets, opener investigation, in-Q2 updating,
// contamination repair, win-probability preparation and the optional NBA Stats probe. Every number is read from
// /api/readiness/* evidence files; nothing is hard-coded.
import { useEffect, useState } from "react";
import { getJson } from "../api";
import { pct } from "./advanced/charts";
import { Section } from "./advanced/AdvancedStats";
import { StatusTag } from "./Readiness";

const f3 = (v: any, d = 3) => (v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));
const ci = (x: any, d = 3) => (x ? `${f3(x.mean, d)} [${f3(x.lo, d)}, ${f3(x.hi, d)}]` : "—");

function useEvidence<T = any>(path: string): T | null {
  const [v, setV] = useState<T | null>(null);
  useEffect(() => { getJson<T>(path).then(setV).catch(() => setV(null)); }, [path]);
  return v && !(v as any).missing ? v : null;
}

export function Categories({ st }: { st: any }) {
  if (!st?.categories) return null;
  return (
    <Section title="Readiness categories" note="A can be ready while B and C are not — accurate NBA forecasting is not executable trading alpha">
      <table className="t"><thead><tr><th className="l">category</th><th className="l">status</th><th className="l">blocking evidence / limitations</th></tr></thead>
        <tbody>{Object.entries(st.categories).map(([k, c]: any) => <tr key={k}><td className="l">{c.name}</td><td className="l"><StatusTag s={c.status} /></td>
          <td className="l mini">{c.reason || (c.failing_gates?.length ? c.failing_gates.map((g: any) => `${g.id}: ${g.evidence}`).join(" · ") : (c.limitations || []).slice(0, 4).join(" · ") || "none")}</td></tr>)}</tbody></table>
    </Section>
  );
}

export function ExtraModels() {
  const kr = useEvidence<any>("/api/readiness/kernel");
  const lt = useEvidence<any>("/api/readiness/latent");
  const es = useEvidence<any>("/api/readiness/early-season");
  const av = useEvidence<any>("/api/readiness/availability-targets");
  const ro = useEvidence<any>("/api/readiness/rotation-openers");
  const iq = useEvidence<any>("/api/readiness/inq2");
  return (
    <>
      <Section title="Joint event kernel and semi-Markov timing" note={kr ? `P(next class, elapsed game clock | state); trained on the three seasons before each test season; ${Object.keys(kr.seasons).length} test seasons` : "run the kernel job"}>
        {kr && <table className="t"><thead><tr><th className="l">season</th><th>test events</th><th>anomaly rate</th><th className="l">selection (depth, α)</th><th>joint log score: independent / league phase / selected</th><th>Δ selected vs league [CI]</th><th>class log loss</th><th>timing CRPS s</th><th>timing MAE s</th><th className="l">timing PIT deciles</th></tr></thead>
          <tbody>{Object.entries(kr.seasons).map(([s, v]: any) => v.unsupported ? <tr key={s}><td className="l">{s}</td><td colSpan={9} className="l dim">{v.reason}</td></tr> : <tr key={s}><td className="l">{s}</td><td>{v.n_test}</td><td>{pct(v.audit_test.anomaly_rate, 2)}</td><td className="l">{v.selection?.choice ? `${v.selection.choice.depth}, ${v.selection.choice.alpha}` : "—"}</td>
            <td>{f3(v.scores.independent_phase.joint_logscore.mean)} / {f3(v.scores.league_phase.joint_logscore.mean)} / {f3(v.scores.selected.joint_logscore.mean)}</td><td className={v.joint_delta_vs_league_phase.selected?.better ? "official" : ""}>{ci(v.joint_delta_vs_league_phase.selected, 4)}</td>
            <td>{f3(v.scores.selected.class_logloss.mean)}</td><td>{f3(v.scores.selected.timing_crps_s.mean, 2)}</td><td>{f3(v.scores.selected.timing_mae_median_s.mean, 2)}</td><td className="l mini">{(v.scores.selected.timing_pit_hist || []).join(" ")}</td></tr>)}</tbody></table>}
        {kr && (() => { const last: any = Object.values(kr.seasons).filter((v: any) => !v.unsupported).slice(-1)[0]; return last ? <>
          <div className="mini">possession duration (life table, censored at the quarter end): {Object.entries(last.durations.possession_duration).map(([k, v]: any) => `${k}: log loss ${f3(v.logloss?.mean)} MAE ${f3(v.mae_median_s?.mean, 1)} s cov80 ${pct(v.cov80_bins, 0)}`).join(" · ")}</div>
          <div className="mini">time between a team's scores: {Object.entries(last.durations.time_between_team_scores).map(([k, v]: any) => `${k}: log loss ${f3(v.logloss?.mean)} MAE ${f3(v.mae_median_s?.mean, 1)} s`).join(" · ")}</div>
          <div className="mini">wall clock vs game clock (median seconds before the event): {Object.entries(last.wall_clock).slice(0, 8).map(([c, v]: any) => `${c} wall ${f3(v.median_wall_s, 1)} / game ${f3(v.median_game_clock_s, 1)}`).join(" · ")}</div>
          <div className="mini">feed anomalies (excluded): {JSON.stringify(last.audit_test.anomalies)}</div></> : null; })()}
      </Section>
      <Section title="Scoring dependence and latent game states" note={lt ? "tested, not assumed: overdispersion, serial dependence, permutation nulls" : "run the latent job"}>
        {lt && <>
          <table className="t"><thead><tr><th className="l">season</th><th>dispersion ratio (train)</th><th>τ² game effect</th><th>−log score independent / latent</th><th>latent better?</th><th>serial: Δ log loss (prev own possession)</th><th>lag helps?</th></tr></thead>
            <tbody>{Object.keys(lt.overdispersion).map((s) => { const o = lt.overdispersion[s]; const r = lt.serial[s]; return <tr key={s}><td className="l">{s}</td><td>{f3(o.dispersion_ratio_train)}</td><td>{f3(o.fit.tau2, 5)}</td><td>{f3(o.independent.neg_logscore, 4)} / {f3(o.latent_game_effect.neg_logscore, 4)}</td><td>{o.latent_minus_independent.latent_better ? "yes" : "no"}</td><td>{ci(r.delta, 5)}</td><td>{r.delta.lag_helps ? "yes" : "no"}</td></tr>; })}</tbody></table>
          {Object.entries(lt.permutation.nulls).map(([name, d]: any) => <div key={name}><div className="caps" style={{ marginTop: 6 }}>{name} null — {lt.permutation.interpretation[name]}</div>
            <table className="t"><thead><tr><th className="l">path statistic</th><th>observed</th><th>null</th><th>diff [95%]</th><th>mean PIT</th><th className="l">reading</th></tr></thead>
              <tbody>{Object.entries(d).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>{f3(v.observed_mean, 2)}</td><td>{f3(v.null_mean, 2)}</td><td>{f3(v.diff, 2)} [{f3(v.diff_ci95[0], 2)}, {f3(v.diff_ci95[1], 2)}]</td><td>{f3(v.mean_pit)}</td><td className="l">{v.reading}</td></tr>)}</tbody></table></div>)}
        </>}
      </Section>
      <Section title="Ten-game launch regime (early season)" note={es ? "launch = first date every team has 10 completed regular-season games; frozen-at-launch vs cross-season vs monthly refit" : "run the early-season job"}>
        {es && <>
          <table className="t"><thead><tr><th className="l">protocol | model</th><th>CRPS margin</th><th>CRPS total</th><th>cov80 margin</th><th>cov80 total</th>{["games_10_15", "games_16_30", "games_31_50", "games_51_plus"].map((p) => <th key={p}>{p.replace("games_", "")} CRPS m (n)</th>)}</tr></thead>
            <tbody>{Object.entries(es.pooled).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>{f3(v.all.crps_margin?.mean)}</td><td>{f3(v.all.crps_total?.mean)}</td><td>{pct(v.all.cov80_margin?.mean, 1)}</td><td>{pct(v.all.cov80_total?.mean, 1)}</td>{["games_10_15", "games_16_30", "games_31_50", "games_51_plus"].map((p) => <td key={p}>{f3(v.by_phase[p]?.crps_margin)} ({v.by_phase[p]?.n})</td>)}</tr>)}</tbody></table>
          <div className="mini">launch dates: {Object.entries(es.seasons).map(([s, v]: any) => `${s} ${v.launch_date || v.reason}`).join(" · ")} · monthly refit vs cross-season (CRPS margin): {Object.entries(es.pooled_refit_vs_cross || {}).map(([m, d]: any) => `${m} ${ci(d.crps_margin, 4)}`).join(" · ")} · M7 vs M5 after launch: {Object.entries(es.pooled_M7_vs_M5_after_launch || {}).map(([p, d]: any) => `${p} ${ci(d.crps_margin, 4)}`).join(" · ")}</div>
        </>}
      </Section>
      <Section title="Target-specific availability probabilities" note={av ? "fitted on earlier seasons; compared with the fixed multipliers previously used for unconfirmed bench players" : "run the availability-targets job"}>
        {av && <table className="t"><thead><tr><th className="l">season</th>{["active", "appears_game", "appears_q1", "enters_q2_not_q1", "active_not_q1"].map((t) => <th key={t}>{t} Brier fitted / legacy</th>)}</tr></thead>
          <tbody>{Object.entries(av.seasons).map(([s, v]: any) => <tr key={s}><td className="l">{s}</td>{["active", "appears_game", "appears_q1", "enters_q2_not_q1", "active_not_q1"].map((t) => { const e = v.evaluation[t]; return <td key={t} className={e?.delta_brier?.fitted_better ? "official" : ""}>{e ? `${f3(e.brier_fitted, 4)} / ${f3(e.brier_legacy_multipliers, 4)}` : "—"}</td>; })}</tr>)}</tbody></table>}
      </Section>
      <Section title="Q2-opening five investigation" note={ro ? "continuity of the Q1-buzzer five across the quarter break, model mass on it, and the out-of-sample mixture" : "run the rotation-openers job"}>
        {ro && <table className="t"><thead><tr><th className="l">season</th><th>continuity (all games)</th><th>team-games</th><th>model top-1</th><th>Q1-rule top-1</th><th>model mass on Q1 five</th><th>log loss model</th><th>w (from prev. season)</th><th>log loss mixture (OOS)</th><th>OOS gain</th></tr></thead>
          <tbody>{Object.entries(ro.seasons).map(([s, v]: any) => v.unsupported ? null : <tr key={s}><td className="l">{s}</td><td>{pct(ro.continuity[s]?.share_q2_opener_equals_q1_buzzer_five, 1)}</td><td>{v.team_games}</td><td>{pct(v.model_top1_hit, 1)}</td><td>{pct(v.q1rule_top1_hit, 1)}</td><td>{pct(v.model_mass_on_q1five_mean, 1)}</td><td>{f3(v.logloss_model)}</td><td>{v.oos_mixture ? f3(v.oos_mixture.w_from_previous_season, 2) : "—"}</td><td>{v.oos_mixture ? f3(v.oos_mixture.logloss_mixture) : "—"}</td><td className={v.oos_mixture?.gain_vs_model > 0 ? "official" : ""}>{v.oos_mixture ? f3(v.oos_mixture.gain_vs_model) : "—"}</td></tr>)}</tbody></table>}
      </Section>
      <Section title="Continuous in-Q2 updating, latency and multiscale bands" note={iq ? `frozen forecasts ${iq.horizons?.run_id_forecasts}` : "run the in-Q2 job"}>
        {iq?.horizons?.horizons && <>
          <div className="mini">leakage: {iq.horizons.leakage.states_checked} in-Q2 states checked, {iq.horizons.leakage.states_with_post_cutoff_events} admitted a post-cutoff event</div>
          <table className="t"><thead><tr><th className="l">cutoff</th><th>stale by (s)</th><th>CRPS margin scaled / naive</th><th>CRPS total scaled / naive</th><th>cov80 margin</th><th>Δ CRPS margin [CI]</th></tr></thead>
            <tbody>{Object.entries(iq.horizons.horizons).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>{f3(v.stale_by_s_mean, 1)}</td><td>{f3(v.scaled_frozen_M5.crps_margin)} / {f3(v.naive_league_rate.crps_margin)}</td><td>{f3(v.scaled_frozen_M5.crps_total)} / {f3(v.naive_league_rate.crps_total)}</td><td>{pct(v.scaled_frozen_M5.cov80_margin, 0)}</td><td>{ci(v.delta_crps_margin)}</td></tr>)}</tbody></table></>}
        {iq?.latency?.by_latency_s && <div className="mini">latency sensitivity (share of states whose score / lineups differ from zero latency): {Object.entries(iq.latency.by_latency_s).map(([L, v]: any) => `${L}s: score ${pct(v.share_score_differs, 0)} lineup ${pct(v.share_lineup_differs, 0)} (withheld ${f3(v.mean_events_withheld, 1)})`).join(" · ")}</div>}
        {iq?.bands && !iq.bands.unsupported && <div className="mini">multiscale bands: pointwise 80% coverage by minute {iq.bands.pointwise_cov80_by_minute.map((x: number) => pct(x, 0)).join(" ")}; whole-path coverage of those pointwise bands {pct(iq.bands.simultaneous_coverage_of_pointwise_80_bands, 1)}; simultaneous multiplier k = {f3(iq.bands.simultaneous_multiplier_k, 2)} (calibrated on earlier seasons) → {pct(iq.bands.simultaneous_coverage_with_k, 1)} on the test seasons</div>}
      </Section>
    </>
  );
}

export function ExtraData() {
  const ct = useEvidence<any>("/api/readiness/contamination");
  const wp = useEvidence<any>("/api/readiness/wp");
  return (
    <>
      <Section title="Quarantine-contamination repair (features-1.1.0)" note={ct ? "same players, research override (pre-repair) vs feature-specific eligibility" : "run the contamination job"}>
        {ct && <table className="t"><thead><tr><th className="l">season</th><th>quarantined share</th>{["css", "oei", "fgi", "orrp", "xsv", "csmr", "sdd_n_fga"].map((k) => <th key={k}>{k} mean / max rel. change</th>)}</tr></thead>
          <tbody>{Object.entries(ct.seasons).map(([s, v]: any) => <tr key={s}><td className="l">{s}</td><td>{pct(v.quarantined_share_of_games, 1)}</td>{["css", "oei", "fgi", "orrp", "xsv", "csmr", "sdd_n_fga"].map((k) => <td key={k}>{v.aggregate[k]?.n ? `${pct(v.aggregate[k].mean_rel_change, 1)} / ${pct(v.aggregate[k].max_rel_change, 1)}` : "—"}</td>)}</tr>)}</tbody></table>}
        {ct?.bundles && <div className="mini">cutoff bundles fitted before the repair: {ct.bundles.length}; median quarantined share of their training games {pct([...ct.bundles].map((b: any) => b.quarantined_share).sort((a: number, b: number) => a - b)[Math.floor(ct.bundles.length / 2)], 1)}; max {pct(Math.max(...ct.bundles.map((b: any) => b.quarantined_share || 0)), 1)}</div>}
      </Section>
      <Section title="Final-game win-probability preparation (dataset, not a model)" note={wp ? `${wp.dataset.states} states over ${wp.dataset.games} games · labels in a separate table` : "run the wp job"}>
        {wp?.diagnostic && <div className="mini">{wp.diagnostic.label}: train {wp.diagnostic.train.join(", ")} → test {wp.diagnostic.test.join(", ")}; Brier {ci(wp.diagnostic.overall.brier, 4)} vs constant home rate {ci(wp.diagnostic.overall.brier_constant_home_rate, 4)}; at quarter ends: {Object.entries(wp.diagnostic.by_period_end).map(([t, v]: any) => `${Math.round(Number(t) / 60)}′ ${f3(v.brier, 3)}`).join(" · ")}</div>}
        {wp && <div className="mini">contract: states {wp.contract.state_fields.join(", ")} · labels {wp.contract.label_fields.join(", ")} · {wp.contract.rule}</div>}
      </Section>
    </>
  );
}

export function ExtraLive() {
  const pr = useEvidence<any>("/api/readiness/enrichment-probe");
  return (
    <Section title="Optional NBA Stats enrichment (tracking / hustle aggregates)" note={pr ? `probed ${pr.probed_at} · ${pr.verdict}` : "run the enrichment probe"}>
      {pr && <table className="t"><thead><tr><th className="l">endpoint</th><th>status</th><th>seconds</th><th className="l">error / fields</th></tr></thead>
        <tbody>{Object.entries(pr.endpoints).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>{v.status ?? "—"}</td><td>{f3(v.seconds, 1)}</td><td className="l mini">{v.error || (v.fields || []).slice(0, 10).join(", ")}</td></tr>)}</tbody></table>}
      {pr && <div className="mini">{pr.client} · cutoff semantics: {pr.historical_cutoff_semantics} · incremental value: {pr.incremental_value}</div>}
    </Section>
  );
}
