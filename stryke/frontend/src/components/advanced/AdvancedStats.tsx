// Player Advanced Stats: the research interface over the feature engine (/api/features/player/{pid}).
import { useEffect, useMemo, useState } from "react";
import { getJson, Meta, Scope, scopeParams } from "../../api";
import { Info, Q } from "./FeatureInfo";
import { Bars, Dots, LineChart, Network, Spark, fmt3, pct } from "./charts";
import { EfficiencyLab, LineupLab, TemporalLab, DistributionsTab, DiagnosticsTab, ProvenanceTab } from "./AdvancedTabs2";
import { ShotLab } from "./ShotLab";

export type Payload = any;
export const ATABS = ["Advanced Overview", "Usage Lab", "Shot Lab", "Efficiency Lab", "Lineup & Teammates", "Temporal & Stints", "Distributions & Archetypes", "Research & Diagnostics", "Data Provenance"] as const;
export type Ctx = { teammate_on?: number | null; teammate_off?: number | null; opp_player_on?: number | null; period?: string | null; margin_band?: string | null; origin?: string | null; is_home?: string | null; opp?: string | null; stint_age_min?: number | null; stint_age_max?: number | null; last_n_games?: number | null; lineup?: string | null; def_lineup?: string | null };
export type View = { estimate: "shrunk" | "raw"; adjusted: boolean; quality: "all" | "moderate" | "high" };

export function Section({ title, note, children, right }: { title: React.ReactNode; note?: React.ReactNode; children: React.ReactNode; right?: React.ReactNode }) {
  return <section className="asec"><div className="asec-h"><h3>{title}</h3>{note && <span className="mini">{note}</span>}<span className="grow" />{right}</div>{children}</section>;
}

export function Insufficient({ reason }: { reason?: string }) {
  return <div className="insufficient"><b>Insufficient data for this combination.</b><div className="mini">{reason || "The selected context leaves too few eligible opportunities; estimates would carry unjustified precision. Widen the window or remove a filter."}</div></div>;
}

export function download(name: string, text: string, type = "application/json") {
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click(); URL.revokeObjectURL(a.href);
}
export function toCsv(rows: Record<string, any>[]): string {
  if (!rows.length) return "";
  const cols = Array.from(new Set(rows.flatMap((r) => Object.keys(r))));
  const esc = (v: any) => v == null ? "" : typeof v === "object" ? JSON.stringify(v).replace(/"/g, '""') : String(v).replace(/"/g, '""');
  return [cols.join(","), ...rows.map((r) => cols.map((c) => `"${esc(r[c])}"`).join(","))].join("\n");
}

export function AdvancedStats({ meta, pid, scope, team }: { meta: Meta; pid: number; scope: Scope; team: string | null }) {
  const [tab, setTab] = useState<string>(() => { try { return localStorage.getItem("stryke.atab") || ATABS[0]; } catch { return ATABS[0]; } });
  const [ctx, setCtx] = useState<Ctx>({});
  const [view, setView] = useState<View>({ estimate: "shrunk", adjusted: true, quality: "all" });
  const [data, setData] = useState<Payload | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [comparePid, setComparePid] = useState<number | null>(null);
  const [compare, setCompare] = useState<Payload | null>(null);
  useEffect(() => { try { localStorage.setItem("stryke.atab", tab); } catch { /* ignore */ } }, [tab]);
  const params = useMemo(() => ({ ...scopeParams(scope), ...Object.fromEntries(Object.entries(ctx).filter(([, v]) => v != null && v !== "")) }), [scope.season, scope.stype, scope.as_of, scope.mode, scope.last_n, JSON.stringify(ctx)]);
  useEffect(() => {
    let alive = true; setLoading(true); setErr(null);
    getJson<Payload>(`/api/features/player/${pid}`, params as any).then((d) => { if (alive) { setData(d); setLoading(false); } }).catch((e) => { if (alive) { setErr(e.message); setLoading(false); } });
    return () => { alive = false; };
  }, [pid, JSON.stringify(params)]);
  useEffect(() => {
    if (!comparePid) { setCompare(null); return; }
    getJson<Payload>(`/api/features/player/${comparePid}`, params as any).then(setCompare).catch(() => setCompare(null));
  }, [comparePid, JSON.stringify(params)]);
  const teammates: { pid: number; name: string }[] = useMemo(() => (data?.ure?.teammates || []).map((m: any) => ({ pid: m.teammate, name: m.name })), [data]);
  const games: { gid: string; date: string }[] = useMemo(() => (data?.multi_horizon?.per_game || []).map((g: any) => ({ gid: g.gid, date: g.date })), [data]);
  const set = (k: keyof Ctx, v: any) => setCtx((c) => ({ ...c, [k]: v === "" ? null : v }));
  const active = Object.entries(ctx).filter(([, v]) => v != null && v !== "");
  return (
    <div className="advanced">
      <div className="ctx acontrols">
        <label>Opponent <select value={ctx.opp || ""} onChange={(e) => set("opp", e.target.value)}><option value="">all</option>{meta.teams.filter((t) => t.tri !== team).map((t) => <option key={t.tri} value={t.tri}>{t.tri}</option>)}</select></label>
        <label>Home/away <select value={ctx.is_home ?? ""} onChange={(e) => set("is_home", e.target.value)}><option value="">both</option><option value="true">home</option><option value="false">away</option></select></label>
        <label>Period <select value={ctx.period || ""} onChange={(e) => set("period", e.target.value)}><option value="">all</option><option value="1">Q1</option><option value="2">Q2</option><option value="3">Q3</option><option value="4">Q4</option><option value="1,2">1st half</option><option value="3,4">2nd half</option><option value="5,6,7">OT</option></select></label>
        <label>Margin <select value={ctx.margin_band || ""} onChange={(e) => set("margin_band", e.target.value)}><option value="">all</option><option value="down_16+">down 16+</option><option value="down_6_15">down 6–15</option><option value="close">close (±5)</option><option value="up_6_15">up 6–15</option><option value="up_16+">up 16+</option></select></label>
        <label>Origin <select value={ctx.origin || ""} onChange={(e) => set("origin", e.target.value)}><option value="">all</option><option value="after_made_fg">after made FG</option><option value="def_rebound">defensive rebound</option><option value="live_tov">live-ball turnover</option><option value="dead_tov">dead-ball turnover</option><option value="after_ft">after free throws</option><option value="period_start">period start</option></select></label>
        <label>Teammate on <select value={ctx.teammate_on ?? ""} onChange={(e) => set("teammate_on", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{teammates.map((t) => <option key={t.pid} value={t.pid}>{t.name}</option>)}</select></label>
        <label>Teammate off <select value={ctx.teammate_off ?? ""} onChange={(e) => set("teammate_off", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{teammates.map((t) => <option key={t.pid} value={t.pid}>{t.name}</option>)}</select></label>
        <label>Stint age <select value={ctx.stint_age_max != null ? `max${ctx.stint_age_max}` : ctx.stint_age_min != null ? `min${ctx.stint_age_min}` : ""} onChange={(e) => { const v = e.target.value; setCtx((c) => ({ ...c, stint_age_max: v.startsWith("max") ? Number(v.slice(3)) : null, stint_age_min: v.startsWith("min") ? Number(v.slice(3)) : null })); }}><option value="">any</option><option value="max4">first 4 min</option><option value="max8">first 8 min</option><option value="min6">after 6 min</option><option value="min8">after 8 min</option></select></label>
        <label>Games <select value={ctx.last_n_games ?? ""} onChange={(e) => set("last_n_games", e.target.value ? Number(e.target.value) : null)}><option value="">all in scope</option><option value="3">last 3</option><option value="10">last 10</option><option value="25">last 25</option></select></label>
        <label>Estimate <div className="seg"><button className={view.estimate === "shrunk" ? "on" : ""} onClick={() => setView({ ...view, estimate: "shrunk" })}>shrunk</button><button className={view.estimate === "raw" ? "on" : ""} onClick={() => setView({ ...view, estimate: "raw" })}>raw</button></div></label>
        <label>Context <div className="seg"><button className={view.adjusted ? "on" : ""} onClick={() => setView({ ...view, adjusted: true })}>adjusted</button><button className={!view.adjusted ? "on" : ""} onClick={() => setView({ ...view, adjusted: false })}>unadjusted</button></div></label>
        <label>Min sample <select value={view.quality} onChange={(e) => setView({ ...view, quality: e.target.value as any })}><option value="all">show all</option><option value="moderate">moderate+</option><option value="high">high only</option></select></label>
        <label>Compare <select value={comparePid ?? ""} onChange={(e) => setComparePid(e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{teammates.map((t) => <option key={t.pid} value={t.pid}>{t.name}</option>)}</select></label>
        {active.length > 0 && <button className="btn sm" onClick={() => setCtx({})}>clear {active.length} filter{active.length > 1 ? "s" : ""}</button>}
        <span className="grow" />
        {data && <><button className="btn sm" onClick={() => download(`stryke_${pid}_${scope.season}_${scope.stype}.json`, JSON.stringify(data, null, 1))}>export JSON</button>
          <button className="btn sm" onClick={() => download(`stryke_${pid}_shots.csv`, toCsv(data.shots || []), "text/csv")}>export shots CSV</button></>}
      </div>
      <div className="tabs sub">{ATABS.map((t) => <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}</div>
      {err && <div className="err">{err}</div>}
      {loading && !data && <div className="spin">Computing features… first load for a player takes several seconds (24 features, bootstrap intervals); later loads are cached.</div>}
      {data?.unsupported && <Insufficient reason={data.reason} />}
      {data && !data.unsupported && (
        <>
          <div className="mini abar">{data.exposure.games} games · {Math.round(data.exposure.off_minutes)} offensive min · {data.exposure.team_poss} team possessions on court · {data.exposure.team_fga_on} team FGA on court · {data.n_shots} attempts{active.length ? ` · context: ${active.map(([k, v]) => `${k}=${v}`).join(", ")}` : ""} · {data.bundle ? `model ${data.bundle.bundle_id} (trained through ${data.bundle.train_through})` : "no eligible model before the cutoff"} · {data.cache === "hit" ? "cached" : `computed in ${data.seconds?.toFixed(1)} s`}{loading ? " · refreshing…" : ""}</div>
          {tab === "Advanced Overview" && <Overview d={data} view={view} compare={compare} comparePid={comparePid} />}
          {tab === "Usage Lab" && <UsageLab d={data} view={view} pid={pid} scope={scope} ctx={ctx} setCtx={setCtx} />}
          {tab === "Shot Lab" && <ShotLab d={data} pid={pid} scope={scope} ctx={ctx} view={view} />}
          {tab === "Efficiency Lab" && <EfficiencyLab d={data} view={view} compare={compare} />}
          {tab === "Lineup & Teammates" && <LineupLab d={data} view={view} pid={pid} scope={scope} setCtx={setCtx} />}
          {tab === "Temporal & Stints" && <TemporalLab d={data} pid={pid} scope={scope} games={games} />}
          {tab === "Distributions & Archetypes" && <DistributionsTab d={data} pid={pid} scope={scope} />}
          {tab === "Research & Diagnostics" && <DiagnosticsTab d={data} scope={scope} />}
          {tab === "Data Provenance" && <ProvenanceTab d={data} scope={scope} pid={pid} />}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Tab 1 — Advanced Overview
function Overview({ d, view, compare, comparePid }: { d: Payload; view: View; compare: Payload | null; comparePid: number | null }) {
  const css = d.css; const est = (o: any, s = "shrunk", r = "raw") => (view.estimate === "raw" ? o?.[r] : o?.[s]);
  const rsi10 = d.rsi?.windows?.find((w: any) => w.window === 10) || d.rsi?.windows?.[0];
  const drift = d.sdd_drift?.windows?.find((w: any) => w.window === 10) || d.sdd_drift?.windows?.[0];
  const cards: { id: string; label: string; value: string; sub: string; n?: any; unc?: string; q?: string; cmp?: string }[] = [
    { id: "oei", label: "Shot attempt intensity", value: fmt3(est(d.oei.rate_per_off_min, "fga") ?? d.oei.rate_raw?.fga, 3), sub: `FGA per offensive minute · ${fmt3(d.oei.per_100_poss?.fga, 1)} per 100 poss`, n: `${d.oei.exposure.team_poss} poss`, unc: `90% [${fmt3(d.oei.rate_lo?.fga)}, ${fmt3(d.oei.rate_hi?.fga)}]`, q: d.oei.quality, cmp: compare ? fmt3(compare.oei?.rate_per_off_min?.fga) : undefined },
    { id: "css", label: "Conditional shot share", value: pct(est(css)), sub: `${css.fga} of ${css.team_fga_on} team FGA on court`, n: css.team_fga_on, unc: `90% [${pct(css.shrink_lo)}, ${pct(css.shrink_hi)}]`, q: css.quality, cmp: compare ? pct(compare.css?.shrunk) : undefined },
    { id: "oei", label: "Credited possession endings", value: pct(d.oei.per_possession_distribution?.fga + d.oei.per_possession_distribution?.ft_trip + d.oei.per_possession_distribution?.turnover, 1), sub: `of team possessions on court end with this player's FGA / trip / TOV`, n: `${d.oei.exposure.team_poss} poss`, q: d.oei.quality },
    { id: "xsv", label: "Expected shot value", value: d.xsv.unsupported ? "—" : fmt3(d.xsv.xpts_per_fga_quality), sub: d.xsv.unsupported ? d.xsv.reason : `quality spec · conversion ${fmt3(d.xsv.xpts_per_fga_conversion)} · actual ${fmt3(d.xsv.actual_pts_per_fga)}`, n: d.xsv.n, q: d.xsv.quality, cmp: compare && !compare.xsv?.unsupported ? fmt3(compare.xsv.xpts_per_fga_quality) : undefined },
    { id: "csmr", label: "Shot-making residual", value: d.csmr.unsupported ? "—" : (view.estimate === "raw" ? fmt3(d.csmr.per_fga) : fmt3(d.csmr.per_fga_shrunk)), sub: d.csmr.unsupported ? "" : `pts above expected per FGA · total ${fmt3(d.csmr.total_points_above_expected, 1)}`, n: d.csmr.n, unc: d.csmr.boot_lo != null ? `90% [${fmt3(d.csmr.boot_lo)}, ${fmt3(d.csmr.boot_hi)}]` : undefined, q: d.csmr.quality },
    { id: "sss", label: "Shot selection surplus", value: d.sss.unsupported ? "—" : fmt3(d.sss.surplus_per_fga), sub: d.sss.unsupported ? "" : `vs league in the same context strata · ref ${fmt3(d.sss.reference_xpts)}`, n: d.sss.n, unc: d.sss.boot_lo != null ? `90% [${fmt3(d.sss.boot_lo)}, ${fmt3(d.sss.boot_hi)}]` : undefined, q: d.sss.quality },
    { id: "rsi", label: "Role stability", value: fmt3(rsi10?.rsi, 3), sub: rsi10 ? `last ${rsi10.window} vs earlier · event mix ${fmt3(rsi10.components.event_mix?.stability)} · zones ${fmt3(rsi10.components.zone_mix?.stability)}` : d.rsi.reason || "", q: d.rsi.unsupported ? "insufficient" : "moderate" },
    { id: "uss", label: "Usage surprise", value: d.uss.unsupported ? "—" : (d.uss.z >= 0 ? "+" : "") + fmt3(d.uss.z, 2) + " z", sub: d.uss.unsupported ? d.uss.reason : `last ${d.uss.window_games}: ${d.uss.actual_fga} vs ${fmt3(d.uss.expected_fga, 1)} expected FGA · p ${fmt3(d.uss.p_two_sided, 3)}`, n: d.uss.eligible_team_fga, q: d.uss.evidence },
    { id: "sdd_drift", label: "Shot-diet drift", value: drift ? fmt3(drift.components.zone?.jsd_norm, 3) : "—", sub: drift ? `zones (JSD/ln2, last ${drift.window}) · families ${fmt3(drift.components.family?.jsd_norm, 3)} · p ${fmt3(drift.components.zone?.p_perm, 2)}` : d.sdd_drift.reason || "", n: drift?.n_recent, q: drift ? (drift.n_recent >= 40 ? "moderate" : "low") : "insufficient" },
    { id: "fgi", label: "Foul generation", value: fmt3(view.estimate === "raw" ? d.fgi.trips_per_off_min_raw : d.fgi.trips_per_off_min, 3), sub: `trips per offensive min · ${fmt3(d.fgi.trips_per_100_poss, 1)} per 100 · ${fmt3(d.fgi.fta_per_trip, 2)} FTA/trip`, n: d.fgi.trips, unc: `90% [${fmt3(d.fgi.trips_lo)}, ${fmt3(d.fgi.trips_hi)}]`, q: d.fgi.quality },
    { id: "orrp", label: "Offensive rebound recovery", value: pct(d.orrp.player_oreb_per_reboundable_miss_on, 1), sub: `credited OREB per reboundable team miss on court · team live ORRP ${pct(d.orrp.orrp_live)}`, n: d.orrp.reboundable_misses, q: d.orrp.quality },
    { id: "ure", label: "Teammate interaction", value: d.ure.teammates?.[0] ? ((d.ure.teammates[0].delta_pp >= 0 ? "+" : "") + fmt3(d.ure.teammates[0].delta_pp, 1) + " pp") : "—", sub: d.ure.teammates?.[0] ? `shot share with ${d.ure.teammates[0].name} off vs on (largest-exposure teammate)` : "no teammate with enough on/off exposure", q: d.ure.teammates?.[0]?.quality },
  ];
  return (
    <>
      <Section title="Research summary" note="current estimates with uncertainty · percentiles are shown only against an explicit comparison population (Distributions tab)">
        <div className="acards">
          {cards.filter((c) => view.quality === "all" || (view.quality === "moderate" ? c.q !== "low" && c.q !== "insufficient" : c.q === "high")).map((c, i) => (
            <div key={i} className="acard">
              <div className="acard-l"><Info id={c.id} n={c.n} unc={c.unc} model={d.bundle?.bundle_id}>{c.label}</Info><Q q={c.q} /></div>
              <div className="acard-v num">{c.value}{c.cmp && <span className="cmp"> vs {c.cmp}</span>}</div>
              <div className="mini">{c.sub}</div>
            </div>
          ))}
        </div>
      </Section>
      <div className="cols c2">
        <Section title="Shot share by context" note="shrunk toward the season share; bars with 90% intervals">
          <Bars horizontal items={(d.css_by.origin || []).filter((x: any) => x.team_fga_on >= 20).map((x: any) => ({ label: `${String(x.value).replace(/_/g, " ")} (${x.team_fga_on})`, value: view.estimate === "raw" ? x.raw : x.shrunk, lo: x.shrink_lo, hi: x.shrink_hi }))} format={(v) => (v * 100).toFixed(1) + "%"} refs={[{ value: css.shrunk, label: "overall" }]} />
        </Section>
        <Section title="Multi-horizon shot intensity" note="FGA per offensive minute · last 3 / 10 / 25 vs season, gamma–Poisson shrunk">
          <Dots items={[...(d.multi_horizon.horizons || []).map((h: any) => ({ label: h.window.replace("_", " "), value: view.estimate === "raw" ? h.events.fga.raw : h.events.fga.shrunk, lo: h.events.fga.lo, hi: h.events.fga.hi, n: h.events.fga.count })), ...(d.multi_horizon.decayed || []).map((x: any) => ({ label: `decayed h=${x.half_life_games}g (ESS ${x.ess_games.toFixed(1)})`, value: x.events.fga.shrunk }))]} refValue={d.multi_horizon.season.fga} refLabel="season" />
        </Section>
      </div>
      <Section title="Per-game shot share" note="share of team FGA while on court, with across-game change-points">
        <LineChart series={[{ name: "shot share", pts: (d.changepoints.across_games.series || []).map((g: any, i: number) => ({ x: i + 1, y: g.share })) }]} refY={{ y: css.shrunk, label: "season" }} yFormat={(v) => (v * 100).toFixed(0) + "%"} xFormat={(x) => `g${Math.round(x)}`} markers={(d.changepoints.across_games.changepoints || []).map((c: any) => ({ x: c.index + 1, label: `${(c.before * 100).toFixed(0)}→${(c.after * 100).toFixed(0)}% (${c.reliability})` }))} height={150} />
      </Section>
      {comparePid && !compare && <div className="mini dim">loading comparison…</div>}
    </>
  );
}

// ------------------------------------------------------------------ Tab 2 — Usage Lab
function UsageLab({ d, view, pid, scope, ctx, setCtx }: { d: Payload; view: View; pid: number; scope: Scope; ctx: Ctx; setCtx: (f: (c: Ctx) => Ctx) => void }) {
  const [sel, setSel] = useState<number | null>(null);
  const [ureSel, setUreSel] = useState<any>(null);
  useEffect(() => { setUreSel(sel ? d.ure.teammates.find((m: any) => m.teammate === sel) : null); }, [sel, d]);
  const perGame = d.multi_horizon.per_game || [];
  const tl = d.last_game_timeline;
  const hl = 3;
  const s = tl?.series?.[hl];
  const uef = d.uef;
  return (
    <>
      <div className="cols c2">
        <Section title={<Info id="css">Usage & shot-share timeline</Info>} note="per game: FGA per offensive minute (left) and shot share (right)">
          <LineChart series={[{ name: "FGA / off min", pts: perGame.map((g: any, i: number) => ({ x: i + 1, y: g.fga_per_min })) }]} refY={{ y: d.multi_horizon.season.fga, label: "season" }} xFormat={(x) => `g${Math.round(x)}`} height={140} />
          <LineChart series={[{ name: "shot share", pts: (d.changepoints.across_games.series || []).map((g: any, i: number) => ({ x: i + 1, y: g.share })) }, { name: "team FGA on (÷100)", pts: (d.changepoints.across_games.series || []).map((g: any, i: number) => ({ x: i + 1, y: g.team_fga / 100 })), dashed: true }]} xFormat={(x) => `g${Math.round(x)}`} height={140} />
        </Section>
        <Section title={<Info id="decayed_rate">Recency-weighted vs baseline (last game)</Info>} note={tl && !tl.unsupported ? `game ${tl.gid} · half-life ${hl} min · exposure = offensive possession time on court` : ""}>
          {s ? <LineChart series={[{ name: `decayed FGA rate (h=${hl}m, raw)`, pts: s.t.map((t: number, i: number) => ({ x: t / 60, y: s.fga_raw[i] })) }, { name: `shrunk (prior ${tl.within_game_prior_exposure_min ?? 8} min)`, pts: s.t.map((t: number, i: number) => ({ x: t / 60, y: s.fga_shrunk[i] })), dashed: true, color: "#fdd663" }]} refY={{ y: tl.baseline.rates.fga, label: "season baseline" }} xFormat={(x) => `${x.toFixed(0)}'`} height={160} xLabel="game clock (min)" /> : <Insufficient reason="no on-court exposure" />}
          {s && <div className="mini">z vs baseline at end: {fmt3(s.fga_z[s.fga_z.length - 1], 2)} · ESS {fmt3(s.ess[s.ess.length - 1], 1)} events · see Temporal tab for all half-lives</div>}
        </Section>
      </div>
      <Section title={<Info id="uef" n={uef.n_games} model={d.bundle?.bundle_id}>Usage–efficiency response curve</Info>} note={uef.unsupported ? uef.reason : `game-level (shot share, xPTS/FGA) · P-spline with bootstrap band · slope at mean usage ${fmt3(uef["slope_at_mean_per_0.10"], 3)} xPTS per +0.10 share · unsupported regions dashed`}>
        {uef.unsupported ? <Insufficient reason={uef.reason} /> : (
          <LineChart series={[{ name: "f(u) = E[xPTS/FGA | usage]", pts: uef.curve.map((c: any) => ({ x: c.u, y: c.xpts_per_fga, lo: c.lo, hi: c.hi })), band: true },
                              { name: "games", pts: uef.points.map((p: any) => ({ x: p.u, y: p.xpts_per_fga })), color: "#8ab4f8", dots: true }]} xFormat={(x) => (x * 100).toFixed(0) + "%"} yFormat={(y) => y.toFixed(2)} xLabel="shot share in game" yLabel="xPTS per FGA" height={200}
            markers={[{ x: uef.usage_mean, label: "mean usage" }]} />
        )}
      </Section>
      <div className="cols c2">
        <Section title={<Info id="ure">Teammate redistribution matrix</Info>} note="click a teammate: shot share with them off vs on · raw and adjusted deltas · 90% game-bootstrap interval">
          <table className="t"><thead><tr><th className="l">Teammate</th><th>poss on / off</th><th>CSS on</th><th>CSS off</th><th>Δ pp</th><th>adjusted Δ</th><th>90% CI</th><th>URE</th><th /></tr></thead>
            <tbody>{d.ure.teammates.filter((m: any) => view.quality === "all" || (view.quality === "moderate" ? m.quality !== "low" : m.quality === "high")).map((m: any) => (
              <tr key={m.teammate} className={sel === m.teammate ? "sel" : ""} onClick={() => setSel(m.teammate)} style={{ cursor: "pointer" }}>
                <td className="l">{m.name}</td><td>{m.poss_on} / {m.poss_off}</td><td>{pct(view.estimate === "raw" ? m.css_on_raw : m.css_on)}</td><td>{pct(view.estimate === "raw" ? m.css_off_raw : m.css_off)}</td>
                <td className={m.delta_pp > 0 ? "pos" : "neg"}>{(m.delta_pp >= 0 ? "+" : "") + fmt3(view.estimate === "raw" ? m.delta_pp_raw : m.delta_pp, 1)}</td><td>{m.adjusted_delta_pp == null ? <span className="dim">—</span> : (m.adjusted_delta_pp >= 0 ? "+" : "") + fmt3(m.adjusted_delta_pp, 1)}</td>
                <td className="dim">{m.boot_lo_pp == null ? "—" : `[${fmt3(m.boot_lo_pp, 1)}, ${fmt3(m.boot_hi_pp, 1)}]`}</td><td>{(m.ure >= 0 ? "+" : "") + pct(m.ure, 0)}</td><td><Q q={m.quality} /></td>
              </tr>))}</tbody></table>
          {ureSel && <div className="mini sel-note">With <b>{ureSel.name}</b> off the floor, this player's shot share is {pct(ureSel.css_off)} vs {pct(ureSel.css_on)} with him on ({ureSel.poss_off} / {ureSel.poss_on} possessions). Raw Δ {fmt3(ureSel.delta_pp_raw, 1)} pp; adjusted (usage model, teammate swapped in the observed fives) {ureSel.adjusted_delta_pp == null ? "unavailable" : fmt3(ureSel.adjusted_delta_pp, 1) + " pp"}. Observational, not causal. <button className="btn sm" onClick={() => setCtx((c) => ({ ...c, teammate_off: ureSel.teammate }))}>filter whole page to {ureSel.name} off</button></div>}
          {d.ure.pairs?.length > 0 && <div className="mini" style={{ marginTop: 6 }}>Pairs (both vs neither): {d.ure.pairs.slice(0, 4).map((p: any) => `${p.names.join(" + ")}: ${pct(p.css_both)} → ${pct(p.css_neither)} (${p.poss_both}/${p.poss_neither})`).join(" · ")}</div>}
        </Section>
        <Section title={<Info id="ure">Teammate interaction network</Info>} note="edge width = shared exposure · colour = Δ shot share (red up when teammate off)">
          <Network center="this player" nodes={d.ure.teammates.slice(0, 9).map((m: any) => ({ label: (m.name || "").split(" ").slice(-1)[0], value: m.delta_pp, weight: m.poss_on, lo: m.boot_lo_pp, hi: m.boot_hi_pp }))} />
        </Section>
      </div>
      <div className="cols c2">
        <Section title={<Info id="oei">Ending-event distribution</Info>} note="per team possession on court · a shooting foul on an attempt counts once as a trip">
          <Bars items={Object.entries(d.oei.per_possession_distribution).map(([k, v]: any) => ({ label: k.replace(/_/g, " "), value: v }))} format={(v) => (v * 100).toFixed(1) + "%"} height={130} />
          <div className="mini">rates per offensive minute (shrunk): FGA {fmt3(d.oei.rate_per_off_min.fga)} · trips {fmt3(d.oei.rate_per_off_min.ft_trip)} · TOV {fmt3(d.oei.rate_per_off_min.turnover)} · OREB continuations {d.oei.counts.oreb_continuations} (not new possessions)</div>
        </Section>
        <Section title={<Info id="uss">Usage surprise & role stability</Info>} note="surprise = standardized residual vs the pre-window expectation; stability = 1 − JSD/ln2">
          {d.uss.unsupported ? <Insufficient reason={d.uss.reason} /> : <div className="kv"><div><span className="dim">expected FGA</span><b>{fmt3(d.uss.expected_fga, 1)}</b></div><div><span className="dim">actual</span><b>{d.uss.actual_fga}</b></div><div><span className="dim">eligible team FGA</span><b>{d.uss.eligible_team_fga}</b></div><div><span className="dim">predictive sd</span><b>{fmt3(d.uss.predictive_sd, 2)}</b></div><div><span className="dim">z</span><b>{fmt3(d.uss.z, 2)}</b></div><div><span className="dim">p</span><b>{fmt3(d.uss.p_two_sided, 3)}</b></div><div><span className="dim">evidence</span><b>{d.uss.evidence}</b></div><div><span className="dim">source</span><b className="small">{d.uss.expectation_source}</b></div></div>}
          <table className="t" style={{ marginTop: 8 }}><thead><tr><th className="l">window</th><th>RSI</th><th>event mix</th><th>zone mix</th><th>usage</th></tr></thead><tbody>{(d.rsi.windows || []).map((w: any) => <tr key={w.window}><td className="l">last {w.window}</td><td>{fmt3(w.rsi)}</td>{["event_mix", "zone_mix", "usage"].map((k) => <td key={k}>{w.components[k] ? `${fmt3(w.components[k].stability)} [${fmt3(w.components[k].stability_lo)}, ${fmt3(w.components[k].stability_hi)}]` : "—"}</td>)}</tr>)}</tbody></table>
          <div className="mini">change-points (across games): {(d.changepoints.across_games.changepoints || []).length ? d.changepoints.across_games.changepoints.map((c: any) => `${c.date}: ${(c.before * 100).toFixed(0)}% → ${(c.after * 100).toFixed(0)}% (${c.reliability}, n ${c.n_before}/${c.n_after})`).join("; ") : "none detected"}</div>
        </Section>
      </div>
      <Section title={<Info id="ore">Five-man offensive concentration</Info>} note="normalized entropy of shot attempts across the five (1 = balanced) for this player's most-used lineups">
        <Bars horizontal items={(d.ore.lineups || []).slice(0, 8).map((l: any) => ({ label: `${l.names.map((n: string) => (n || "").split(" ").slice(-1)[0]).join("/")} (${l.poss})`, value: l.entropy_fga }))} format={(v) => v.toFixed(3)} refs={[{ value: d.ore.team_weighted_entropy_fga, label: "weighted" }]} />
      </Section>
    </>
  );
}
