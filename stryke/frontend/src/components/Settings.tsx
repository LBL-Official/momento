import { useEffect, useState } from "react";
import { getJson, Meta, MetricDoc, postJson } from "../api";
import { fmt, STYPE_LABEL } from "../format";
import { useSettings } from "../settings";
import { useDocs } from "./Stat";

export function SettingsPage({ meta, reloadMeta }: { meta: Meta; reloadMeta: () => void }) {
  const [s, set] = useSettings();
  const [status, setStatus] = useState<any>(null);
  const [models, setModels] = useState<any>(null);
  const refresh = () => { getJson<any>("/api/status").then(setStatus).catch(() => {}); getJson<any>("/api/models/status").then(setModels).catch(() => setModels(null)); };
  useEffect(() => { refresh(); const h = setInterval(refresh, 5000); return () => clearInterval(h); }, []);
  const cur = s.season && s.stype ? `${s.season}|${s.stype}` : "";
  return (
    <div className="settings">
      <div className="page-h"><h1>Settings</h1><span className="muted">stored in this browser</span></div>
      <div className="section-h"><h2>Season & competition</h2><span className="muted">default follows the NBA calendar: {meta.default.season} {STYPE_LABEL[meta.default.stype]} today ({meta.today_et})</span></div>
      <div className="row"><span>Statistics season · competition</span>
        <select value={cur} onChange={(e) => { const [season, stype] = e.target.value.split("|"); set({ season: season || null, stype: stype || null }); }}>
          <option value="">Automatic ({meta.default.season} {STYPE_LABEL[meta.default.stype]})</option>
          {meta.options.map((o) => <option key={o.season + o.stype} value={`${o.season}|${o.stype}`}>{o.label} — {o.n} stored{o.scheduled ? ` / ${o.scheduled} scheduled` : ""}</option>)}
        </select></div>
      <div className="row"><span>Preferred team</span><select value={s.team || ""} onChange={(e) => set({ team: e.target.value || null })}><option value="">League picker</option>{meta.teams.map((t) => <option key={t.tri} value={t.tri}>{t.city} {t.name}</option>)}</select></div>
      <div className="row"><span>Production normalization on cards</span><div className="seg">{(["min", "75", "100"] as const).map((n) => <button key={n} className={s.norm === n ? "on" : ""} onClick={() => set({ norm: n })}>{n === "min" ? "per minute" : `per ${n} poss`}</button>)}</div></div>
      <div className="row"><span>Live refresh interval</span><div className="seg">{[5, 10, 20, 30].map((n) => <button key={n} className={s.liveRefreshS === n ? "on" : ""} onClick={() => set({ liveRefreshS: n })}>{n}s</button>)}</div></div>
      <div className="row"><span>Abbreviation tooltips</span><div className="seg"><button className={s.showAbbrTooltips ? "on" : ""} onClick={() => set({ showAbbrTooltips: true })}>on</button><button className={!s.showAbbrTooltips ? "on" : ""} onClick={() => set({ showAbbrTooltips: false })}>off</button></div></div>
      <div className="row"><span>Methodology</span><a href="#/settings/methodology" className="btn sm">Statistical Methodology →</a></div>

      <div className="section-h"><h2>Data sources</h2><span className="muted">probed {status ? fmt.time(status.sources.checked_at) : "…"}</span></div>
      {status?.sources.sources.map((x: any) => <div key={x.id} className="src"><i className={x.ok ? "ok" : "bad"} /><span>{x.name}</span><span className="muted">{x.used_for}</span><span className="dim num">{x.detail} · {x.ms} ms</span></div>)}
      <p className="mini">stats.nba.com (the endpoints behind nba_api's PlayByPlayV3, GameRotation, BoxScore*V3, ShotChartDetail, LeagueDash*) is unreachable from this machine; STRYKE reconstructs all of those products from the liveData play-by-play, which carries shot coordinates, shot types, substitutions and the team in possession. Nothing is substituted with fictional data.</p>

      <div className="section-h"><h2>Store & synchronization</h2><span className="muted">{status ? `${status.db_mb} MB · ${status.db_path}` : ""}</span></div>
      <table className="t"><thead><tr><th className="l">Season</th><th className="l">Competition</th><th>Games</th><th className="l">First</th><th className="l">Last</th><th>Inferred period starts</th><th>Max min diff</th><th>Non-5v5 games</th></tr></thead><tbody>
        {(status?.coverage || meta.coverage).map((c: any) => <tr key={c.season + c.stype}><td className="l">{c.season}</td><td className="l">{STYPE_LABEL[c.stype] || c.stype}</td><td>{c.games}</td><td className="l">{c.first}</td><td className="l">{c.last}</td><td>{c.inferred_gaps}</td><td>{c.max_min_diff}</td><td>{c.games_with_non_5v5}</td></tr>)}
      </tbody></table>
      <div className="row" style={{ marginTop: 8 }}>
        <span>Sync</span>
        <button className="btn sm" disabled={status?.ingest_running} onClick={() => postJson("/api/ingest/run").then(refresh)}>{status?.ingest_running ? "running…" : "Fetch & reconstruct new final games"}</button>
        {status?.ingest_running && status.ingest && <span className="num muted">{status.ingest.done}/{status.ingest.total} · {status.ingest.fetched} fetched · {status.ingest.failed} failed · {status.ingest.current}</span>}
        {!status?.ingest_running && Array.isArray(status?.ingest) && status.ingest[0] && <span className="muted">last run {fmt.time(status.ingest[0].finished_at)}: {status.ingest[0].done} games, {status.ingest[0].failed} failed</span>}
        <button className="btn sm" onClick={() => { refresh(); reloadMeta(); }}>refresh</button>
      </div>
      {status && Object.keys(status.failed_games || {}).length > 0 && <div className="err">Failed games (never written as empty): {Object.entries(status.failed_games).slice(0, 8).map(([g, e]: any) => `${g} (${e.error})`).join("; ")}</div>}

      <div className="section-h"><h2>Conditional models</h2><span className="muted">usage · shot selection · shot make · calibration</span></div>
      {models ? (
        <>
          <table className="t"><thead><tr><th className="l">Scope</th><th className="l">Fitted</th><th>Shots</th><th>Possessions</th><th>Make log loss (model / player-only / league)</th><th>Brier</th><th>Zone log loss (model / player)</th><th>Usage log loss (model / baseline)</th></tr></thead><tbody>
            {models.fitted.map((m: any) => <tr key={m.key}><td className="l">{m.season} {STYPE_LABEL[m.stype]}</td><td className="l">{fmt.time(m.fitted_at)} ({m.train_through})</td><td>{m.n_shots}</td><td>{m.n_poss}</td><td>{fmt.n(m.cal?.make?.model_logloss, 4)} / {fmt.n(m.cal?.make?.player_logloss, 4)} / {fmt.n(m.cal?.make?.league_logloss, 4)}</td><td>{fmt.n(m.cal?.make?.model_brier, 4)}</td><td>{fmt.n(m.cal?.zone?.model_logloss, 4)} / {fmt.n(m.cal?.zone?.player_logloss, 4)}</td><td>{fmt.n(m.cal?.usage?.model_logloss, 4)} / {fmt.n(m.cal?.usage?.baseline_logloss, 4)}</td></tr>)}
            {models.fitted.length === 0 && <tr><td colSpan={8} className="l dim">no fitted models yet</td></tr>}
          </tbody></table>
          <div className="row" style={{ marginTop: 8 }}><span>Fit</span>
            <button className="btn sm" disabled={models.running} onClick={() => postJson("/api/models/fit", { season: s.season || meta.default.season, stype: s.stype || meta.default.stype }).then(refresh)}>{models.running ? `fitting… ${models.status?.phase || ""}` : `Fit models for ${s.season || meta.default.season} ${STYPE_LABEL[s.stype || meta.default.stype]}`}</button>
            <span className="mini">Chronological holdout: last 20% of games by date are scored out of sample.</span></div>
        </>
      ) : <div className="mini">model service unavailable</div>}
    </div>
  );
}

export function MethodologyPage({ focus }: { focus?: string }) {
  const docs = useDocs();
  const [q, setQ] = useState("");
  useEffect(() => { if (focus && docs) setTimeout(() => document.getElementById("m-" + focus)?.scrollIntoView({ block: "start" }), 50); }, [focus, docs]);
  if (!docs) return <div className="spin">Loading methodology…</div>;
  const all = Object.values(docs);
  const ql = q.trim().toLowerCase();
  const list = ql ? all.filter((m) => [m.id, m.name, m.abbr, m.formula, m.short, m.category, m.limitations].join(" ").toLowerCase().includes(ql)) : all;
  const cats = Array.from(new Set(all.map((m) => m.category)));
  return (
    <div>
      <div className="page-h"><h1>Statistical Methodology</h1><span className="muted">{all.length} definitions · versions {all[0]?.version} · every entry names its implementing function</span></div>
      <div className="method">
        <nav>
          <input className="search-box" placeholder="Search metrics, formulas…" value={q} onChange={(e) => setQ(e.target.value)} />
          {cats.map((c) => <div key={c} className="cat"><div className="caps">{c}</div>{all.filter((m) => m.category === c).map((m) => <a key={m.id} href={`#/settings/methodology/${m.id}`} className={focus === m.id ? "on" : ""}>{m.abbr} <span className="dim">{m.name}</span></a>)}</div>)}
        </nav>
        <div>
          {cats.map((c) => {
            const ms = list.filter((m) => m.category === c);
            if (!ms.length) return null;
            return (
              <div key={c}><h3 style={{ marginTop: 18 }}>{c}</h3>{ms.map((m) => <Entry key={m.id} m={m} on={focus === m.id} />)}</div>
            );
          })}
          {list.length === 0 && <div className="empty">No metric matches “{q}”.</div>}
        </div>
      </div>
    </div>
  );
}

function Entry({ m, on }: { m: MetricDoc; on: boolean }) {
  return (
    <div id={"m-" + m.id} className={"mentry" + (on ? " on" : "")}>
      <h2>{m.name}<span className="abbr-l">{m.abbr}</span><span className="tag kind">{m.kind}</span></h2>
      <div className="mini">{m.short}</div>
      <div className="formula">{m.formula}</div>
      <dl className="kv">
        <dt>Numerator</dt><dd>{m.numerator}</dd><dt>Denominator</dt><dd>{m.denominator}</dd><dt>Source</dt><dd>{m.source}</dd><dt>Inclusion / exclusion</dt><dd>{m.inclusion}</dd>
        <dt>Normalization</dt><dd>{m.normalization}</dd><dt>Weighting</dt><dd>{m.weighting}</dd><dt>Minimum useful sample</dt><dd>{m.min_sample}</dd><dt>Known limitations</dt><dd>{m.limitations}</dd>
        <dt>Missing data</dt><dd>{m.missing}</dd><dt>Calculation version</dt><dd>{m.version}</dd><dt>Implementation</dt><dd className="mono">{m.impl}</dd>
      </dl>
    </div>
  );
}
