// Auto Learning page: supervisor status, model registry, performance, drift, history, controls. Same visual system.
import { useEffect, useState } from "react";
import { getJson, Meta, Scope, postJson } from "../api";
import { fmt, STYPE_LABEL } from "../format";
import { Abbr } from "./Stat";

function Section({ title, note, children }: { title: string; note?: React.ReactNode; children: React.ReactNode }) {
  return <div className="section"><div className="section-h"><h2>{title}</h2>{note && <span className="muted">{note}</span>}</div>{children}</div>;
}
const f4 = (v: any) => (v == null ? "—" : Number(v).toFixed(4));
const f3 = (v: any) => (v == null ? "—" : Number(v).toFixed(3));

export function LearningPage({ meta, scope }: { meta: Meta; scope: Scope }) {
  const [st, setSt] = useState<any>(null);
  const [reg, setReg] = useState<any>(null);
  const [hist, setHist] = useState<any>(null);
  const [drift, setDrift] = useState<any>(null);
  const [arch, setArch] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const key = `${scope.season}_${scope.stype}`;
  const refresh = () => {
    getJson<any>("/api/learning/status").then(setSt).catch((e) => setErr(e.message));
    getJson<any>("/api/learning/registry").then(setReg).catch(() => {});
    getJson<any>("/api/learning/history", { limit: 120 }).then(setHist).catch(() => {});
    getJson<any>("/api/learning/drift", { season: scope.season, stype: scope.stype }).then(setDrift).catch(() => setDrift(null));
  };
  useEffect(() => { refresh(); const h = setInterval(refresh, 8000); return () => clearInterval(h); }, [scope.season, scope.stype]);
  useEffect(() => { getJson<any>("/api/learning/archetypes", { season: scope.season, stype: scope.stype }).then(setArch).catch(() => setArch(null)); }, [scope.season, scope.stype]);
  const ctl = (action: string, extra: Record<string, any> = {}) => postJson("/api/learning/control", { action, ...extra }).then(refresh).catch((e) => setErr(e.message));
  if (err && !st) return <div className="err">{err}</div>;
  if (!st) return <div className="spin">Loading learning status…</div>;
  const sup = st.supervisor;
  const champ = st.published?.[key];
  const bundles = (reg?.bundles || []).filter((b: any) => b.key === key);
  const champB = bundles.find((b: any) => b.bundle_id === champ);
  const events = (reg?.events || []).filter((e: any) => e.key === key);
  const rot = hist?.rotation;
  return (
    <div>
      <div className="page-h"><h1>Auto Learning</h1><span className="muted">{scope.season} {STYPE_LABEL[scope.stype]} · automatic learning, validation and deployment are three separate steps</span><span className="grow" />
        <span className={"tag " + (sup.enabled ? "official" : "projected")}>{sup.enabled ? "ENABLED" : "PAUSED"}</span></div>
      <div className="keystats" style={{ gridTemplateColumns: "repeat(7, minmax(0,1fr))", borderTop: 0 }}>
        <K lab="Champion bundle" val={champ ? champ.split("-").slice(1, 3).join(" ") : "none"} sub={champB ? `through ${champB.train_through}` : ""} />
        <K lab="Last run" val={sup.last_run ? fmt.time(sup.last_run) : "—"} sub={sup.last_run ? fmt.date(sup.last_run.slice(0, 10)) : "never"} />
        <K lab="Next window" val={sup.next_run ? fmt.time(sup.next_run) : "—"} sub={`daily at ${sup.window_hour_local}:00 local`} />
        <K lab="Now" val={sup.current.running ? "training" : st.models_running?.running ? "fitting" : "idle"} sub={sup.current.phase || st.models_running?.phase || ""} />
        <K lab="Bundles" val={String(bundles.length)} sub={`${events.filter((e: any) => e.event === "promoted").length} promotions · ${events.filter((e: any) => e.event === "rejected").length} rejections`} />
        <K lab="CPU" val={`${Math.round(sup.resources.cpu_user_s)} s`} sub={`max RSS ${sup.resources.max_rss_mb} MB`} />
        <K lab="Online layer" val={champB?.online ? fmt.time(champB.online.at) : "—"} sub={champB?.online ? `games through ${champB.online.games_through}` : "static bundle"} />
      </div>
      <div className="toolbar" style={{ marginTop: 10 }}>
        {sup.enabled ? <button className="btn sm" onClick={() => ctl("pause")}>Pause autonomous training</button> : <button className="btn sm" onClick={() => ctl("resume")}>Resume</button>}
        <button className="btn sm" onClick={() => ctl("run", { reason: "manual evaluation", force: true, season: scope.season, stype: scope.stype })}>Request retraining evaluation</button>
        <button className="btn sm" onClick={() => ctl("run", { reason: "manual hp search", force: true, hp_search: true, season: scope.season, stype: scope.stype })}>Retrain with hyperparameter search</button>
        <button className="btn sm" onClick={() => { if (confirm("Roll back the champion to the previous bundle?")) ctl("rollback", { key, reason: "manual rollback" }); }}>Roll back champion</button>
        <a className="btn sm" href="/api/learning/report" target="_blank" rel="noreferrer">Export report (JSON)</a>
        {sup.pending?.run && <span className="small stale">run requested: {sup.pending.run.reason}</span>}
        {err && <span className="err">{err}</span>}
      </div>
      <Section title="Model registry" note={<>immutable bundles for {key} · champion = published pointer · promotion needs a non-worse forward test (95% CI upper &lt; {sup.criteria.promote_max_ci_upper}) and ECE ≤ {sup.criteria.promote_max_ece}</>}>
        <table className="t"><thead><tr><th className="l">Bundle</th><th className="l">Fitted</th><th className="l">Through</th><th>Shots · poss</th><th>Make full/player/league</th><th>Zone ctx/player/league</th><th>Usage ctx/player/uniform</th><th>Poss</th><th>80% cov</th><th className="l">Serve</th><th className="l">HP</th><th className="l">Status</th></tr></thead><tbody>
          {bundles.map((b: any) => { const c = b.cal || {}; const ev = events.filter((e: any) => e.bundle_id === b.bundle_id).slice(-1)[0]; return (
            <tr key={b.bundle_id} className={b.champion ? "" : "faint"}><td className="l mono">{b.bundle_id.split("-").slice(1).join("-")}</td><td className="l">{fmt.time(b.fitted_at)} {fmt.date(b.fitted_at?.slice(0, 10))}</td><td className="l">{b.train_through}</td><td>{b.n_shots} · {b.n_poss}</td>
              <td>{f4(c.make?.full_logloss)}/{f4(c.make?.player_logloss)}/{f4(c.make?.league_logloss)}</td><td>{f4(c.zone?.model_logloss)}/{f4(c.zone_nocontext?.model_logloss)}/{f4(c.zone?.league_logloss)}</td><td>{f4(c.usage?.model_logloss)}/{f4(c.usage_nocontext?.model_logloss)}/{f4(c.usage?.baseline_logloss)}</td>
              <td>{f4(c.possession?.model_logloss)}/{f4(c.possession?.league_logloss)}</td><td>{c.make_interval_coverage?.coverage != null ? fmt.pct0(c.make_interval_coverage.coverage) + "%" : "—"}</td><td className="l mono small">{b.serve_levels ? Object.values(b.serve_levels).join("/") : ""}</td><td className="l mono small">{b.hp && Object.keys(b.hp).length ? "tuned" : "default"}</td>
              <td className="l">{b.champion ? <span className="tag official">CHAMPION</span> : <span className="tag projected">{ev?.event || "stored"}</span>}{ev?.reason ? <div className="mini">{ev.reason.slice(0, 160)}</div> : null}</td></tr>); })}
          {bundles.length === 0 && <tr><td colSpan={12} className="l dim">no bundles for this scope yet — fit one in Settings or request a retraining evaluation</td></tr>}
        </tbody></table>
      </Section>
      <div className="cols c2">
        <Section title="Statistical drift" note={drift ? <>since {drift.since} · data drift ≠ predictive degradation</> : "no champion"}>
          {drift ? (
            <>
              <div className="mini">Predictive (rolling {drift.predictive.n} games): make {f4(drift.predictive.make?.model)} vs league {f4(drift.predictive.make?.league)} · usage {f4(drift.predictive.usage?.model)} vs player {f4(drift.predictive.usage?.player)} · zone {f4(drift.predictive.zone?.model)} vs league {f4(drift.predictive.zone?.league)} — <b className={drift.predictive.degraded ? "bad" : "good"}>{drift.predictive.degraded ? "DEGRADED" : drift.predictive.n ? "healthy" : "no forward games yet"}</b></div>
              <table className="t" style={{ marginTop: 8 }}><thead><tr><th className="l">Player</th><th>GP</th><th>USG recent</th><th>baseline</th><th>z</th><th>zone JS</th><th>MPG</th></tr></thead><tbody>
                {(drift.players.players || []).slice(0, 12).map((p: any) => <tr key={p.pid} className={p.flag ? "" : "faint"}><td className="l"><a href={`#/player/${p.pid}`}>{p.name}</a></td><td>{p.gp}</td><td>{fmt.pct(p.usg_recent)}</td><td>{fmt.pct(p.usg_baseline)}</td><td className={Math.abs(p.usg_z) >= 2.5 ? "bad" : ""}>{fmt.signed(p.usg_z, 1)}</td><td>{p.zone_js != null ? f3(p.zone_js) : "—"}</td><td>{fmt.n(p.mpg_recent, 1)}</td></tr>)}
              </tbody></table>
              <div className="mini">{drift.players.n_flagged} of {drift.players.n_players} players flagged (|z| ≥ 2.5 or zone JS &gt; 0.05); {drift.defense.n_flagged} teams with rim-attempt structure drift.</div>
            </>
          ) : <div className="mini">—</div>}
        </Section>
        <Section title="Rotation learning" note={rot ? <>{rot.n_games_evaluated} games evaluated chronologically (as-of tip)</> : ""}>
          {rot?.projected ? <dl className="kv"><dt>Projected lineups</dt><dd>{rot.projected.n}</dd><dt>Exact five rate</dt><dd>{fmt.pct(rot.projected.exact_five_rate)}</dd><dt>Starters matched (of 5)</dt><dd>{fmt.n(rot.projected.starters_matched_mean, 2)}</dd><dt>Mean P(top five) vs hit rate</dt><dd>{fmt.pct(rot.projected.mean_p_top_five)} vs {fmt.pct(rot.projected.exact_five_rate)}</dd><dt>Marginal start log loss</dt><dd>{f3(rot.projected.marginal_logloss)}</dd><dt>Minutes MAE</dt><dd>{fmt.n(rot.projected.minutes_mae, 1)}</dd><dt>Minutes 80% coverage</dt><dd>{fmt.pct(rot.projected.minutes_80_coverage)}</dd><dt>Softmax temperature</dt><dd>{rot.temperature}</dd></dl> : <div className="mini">no evaluations yet</div>}
        </Section>
      </div>
      <div className="cols c2">
        <Section title="Training history" note="runs, challengers, promotions, rejections, rollbacks, errors">
          <div className="feed" style={{ maxHeight: 320 }}>
            {[...(hist?.events || [])].reverse().slice(0, 60).map((e: any, i: number) => <div key={i} style={{ gridTemplateColumns: "120px 90px 1fr" }}><span className="dim">{fmt.date(e.at?.slice(0, 10))} {fmt.time(e.at)}</span><span className={e.event === "promoted" ? "good" : e.event === "rejected" || e.event === "rolled_back" ? "bad" : ""}>{e.event}</span><span>{e.key} · {e.bundle_id?.split("-").slice(1).join("-")}{e.reason ? " — " + e.reason.slice(0, 200) : ""}</span></div>)}
            {[...(hist?.jobs || [])].reverse().slice(0, 30).map((j: any, i: number) => <div key={"j" + i} style={{ gridTemplateColumns: "120px 90px 1fr" }}><span className="dim">{fmt.date(j.at?.slice(0, 10))} {fmt.time(j.at)}</span><span>{j.job}</span><span className={j.ok === false ? "bad" : ""}>{j.key || ""} {j.reason || ""} {j.error || ""} {Array.isArray(j.new_games) ? `· ${j.new_games.length} new games` : ""} {j.promoted != null ? `· promoted: ${j.promoted}` : ""}</span></div>)}
          </div>
        </Section>
        <Section title="Player archetypes (unsupervised)" note={arch?.k ? <>PCA(4) + k-means, k={arch.k} by a penalized inertia criterion · {arch.n_players} players · explained variance {arch.explained_variance.map((v: number) => (v * 100).toFixed(0) + "%").join(", ")}</> : "—"}>
          {arch?.clusters ? <table className="t"><thead><tr><th className="l">Archetype</th><th>n</th><th>USG</th><th>AST/min</th><th>3PAr</th><th>rim</th><th className="l">members</th></tr></thead><tbody>
            {arch.clusters.map((c: any) => <tr key={c.id}><td className="l">{c.label}</td><td>{c.n}</td><td>{fmt.pct(c.feature_means.usg)}</td><td>{fmt.n(c.feature_means.ast_min, 2)}</td><td>{fmt.pct0(c.feature_means.fg3ar)}%</td><td>{fmt.pct0(c.zone_mix.ra)}%</td><td className="l mini">{c.members.slice(0, 6).join(", ")}</td></tr>)}
          </tbody></table> : <div className="mini">not enough players in scope</div>}
          <p className="mini">Descriptive clusters of behaviour; used only as an inspectable prior candidate, never as an outcome prediction (<Abbr id="auto_unsupervised" label="method" />).</p>
        </Section>
      </div>
    </div>
  );
}

function K({ lab, val, sub }: { lab: React.ReactNode; val: string; sub?: string }) {
  return <div><div className="lab">{lab}</div><div className="val" style={{ fontSize: 15 }}>{val}</div>{sub && <div className="sub">{sub}</div>}</div>;
}
