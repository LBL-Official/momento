import { useEffect, useMemo, useState } from "react";
import { getJson, Meta, Scope, scopeParams } from "../api";
import { fmt, STYPE_LABEL } from "../format";
import { Abbr } from "./Stat";
import { Headshot } from "./PlayerCard";
import { ShotMix, ZONE_LABEL, ZONE_ORDER } from "./ShotMix";
import { Court, diverging, RATING_COLOR, sequential, ZoneId, ZONE_NAME, ZoneValue, ZONES } from "./Court";
import { DependencyTab, EfficiencyTab, PossessionTab } from "./Intel";
import { AdvancedStats } from "./advanced/AdvancedStats";
import { AvailabilityTab } from "./advanced/Rotation";
import { PlayerQ2Tab } from "./Readiness";

type Overview = any;
const TABS = ["Overview", "Advanced Stats", "Availability & Rotation", "Q2 12:00", "Shot Profile", "Efficiency", "Possessions", "Dependency", "Usage & Creation", "Lineups & Matchups", "Consistency & Trends", "Game Log"] as const;

export function PlayerDetail({ meta, pid, scope, tab, setTab }: { meta: Meta; pid: number; scope: Scope; tab: string; setTab: (t: string) => void }) {
  const [ov, setOv] = useState<Overview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setOv(null); setErr(null); getJson<Overview>(`/api/players/${pid}/overview`, scopeParams(scope)).then(setOv).catch((e) => setErr(e.message)); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  if (err) return <div className="err">{err}</div>;
  if (!ov) return <div className="spin">Loading player…</div>;
  const id = ov.identity;
  const team = id.team_meta || meta.teams.find((t) => t.tri === id.team);
  const r = ov.summary?.rates;
  const lg = ov.league;
  const names = (id.first_name && id.last_name) ? [id.first_name, id.last_name] : [id.name.split(" ")[0], id.name.split(" ").slice(1).join(" ")];
  return (
    <div style={{ ["--team" as any]: team?.accent || "#888" }}>
      <div className="player-h">
        <div className="hero"><Headshot pid={pid} name={id.name} /></div>
        <div>
          <h1><span className="first">{names[0]}</span>{names[1]}</h1>
          <div className="meta">
            {team && <a href={`#/team/${team.tri}`}><img src={`/img/logo/${team.tri}`} alt="" /> {team.city} {team.name}</a>}
            <span>{id.pos || "—"}{id.jersey ? ` · #${id.jersey}` : ""}</span>
            <span>{scope.season} {STYPE_LABEL[scope.stype] || scope.stype}{scope.last_n ? ` · last ${scope.last_n}` : ""}{scope.as_of ? ` · before ${fmt.date(scope.as_of.slice(0, 10))}` : ""}</span>
            {ov.sample ? <span className={"sample " + ov.sample.quality}><i />{ov.sample.gp} GP · {fmt.i(ov.sample.min)} min · {fmt.i(ov.sample.on_poss)} poss on court · {ov.sample.quality} sample</span> : <span className="sample low"><i />no games in scope</span>}
          </div>
          {r ? (
            <div className="keystats">
              <K lab={<Abbr id="pts_min" />} val={fmt.n(r.pts_min, 2)} sub={`lg ${fmt.n(lg.pts_min, 2)}`} />
              <K lab={<Abbr id="pts_75" />} val={fmt.n(r.pts_75, 1)} sub={`${fmt.n(r.pts_100, 1)} /100`} />
              <K lab={<Abbr id="usg" />} val={fmt.pct(r.usg)} sub={ov.poss_usage ? `poss ${fmt.pct(ov.poss_usage.poss_usg)}` : ""} />
              <K lab={<Abbr id="ts" />} val={fmt.pct(r.ts)} sub={`lg ${fmt.pct(lg.ts)} · ${fmt.signed((r.ts ?? 0) * 100 - (lg.ts ?? 0) * 100, 1)}`} />
              <K lab={<Abbr id="efg" />} val={fmt.pct(r.efg)} sub={`${fmt.pct(r.fg3_pct)} 3P · ${fmt.pct(r.ft_pct)} FT`} />
              <K lab={<Abbr id="tov_pct" />} val={fmt.pct(r.tov_pct)} sub={`AST% ${fmt.pct(r.ast_pct)}`} />
              <K lab={<Abbr id="on_net" />} val={fmt.signed(r.on_net)} sub={`ORtg ${fmt.n(r.on_ortg)} · DRtg ${fmt.n(r.on_drtg)}`} />
              <K lab={<Abbr id="onoff_net" />} val={fmt.signed(r.onoff_net)} sub={r.off_net != null ? `off ${fmt.signed(r.off_net)}` : "—"} />
            </div>
          ) : null}
        </div>
      </div>
      <div className="tabs">{TABS.map((t) => <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t}</button>)}</div>
      {tab === "Overview" && <OverviewTab ov={ov} pid={pid} scope={scope} />}
      {tab === "Advanced Stats" && <AdvancedStats meta={meta} pid={pid} scope={scope} team={team?.tri || id.team || null} />}
      {tab === "Availability & Rotation" && <AvailabilityTab pid={pid} scope={scope} team={team?.tri || id.team || null} />}
      {tab === "Q2 12:00" && <PlayerQ2Tab pid={pid} scope={scope} team={team?.tri || id.team || null} />}
      {tab === "Shot Profile" && <ShotTab pid={pid} scope={scope} team={team} ov={ov} />}
      {tab === "Efficiency" && <EfficiencyTab pid={pid} scope={scope} />}
      {tab === "Possessions" && <PossessionTab pid={pid} scope={scope} />}
      {tab === "Dependency" && <DependencyTab pid={pid} scope={scope} team={team?.tri || null} />}
      {tab === "Usage & Creation" && <UsageTab pid={pid} scope={scope} ov={ov} />}
      {tab === "Lineups & Matchups" && <LineupsTab pid={pid} scope={scope} ov={ov} />}
      {tab === "Consistency & Trends" && <ConsistencyTab pid={pid} scope={scope} />}
      {tab === "Game Log" && <GameLogTab pid={pid} scope={scope} />}
    </div>
  );
}

function K({ lab, val, sub }: { lab: React.ReactNode; val: string; sub?: string }) {
  return <div><div className="lab">{lab}</div><div className="val">{val}</div>{sub && <div className="sub">{sub}</div>}</div>;
}

function Section({ title, note, children }: { title: string; note?: React.ReactNode; children: React.ReactNode }) {
  return <div className="section"><div className="section-h"><h2>{title}</h2>{note && <span className="muted">{note}</span>}</div>{children}</div>;
}

function RateRow({ id, label, v, lg, kind = "pct" }: { id: string; label?: string; v: number | null; lg?: number | null; kind?: "pct" | "n2" | "n1" | "signed" }) {
  const f = (x: number | null | undefined) => (kind === "pct" ? fmt.pct(x) : kind === "n2" ? fmt.n(x, 2) : kind === "signed" ? fmt.signed(x) : fmt.n(x, 1));
  return <tr><td className="l"><Abbr id={id} label={label} /></td><td>{f(v)}</td><td className="muted">{lg != null ? f(lg) : "—"}</td><td className={v != null && lg != null ? (v >= lg ? "good" : "bad") : ""}>{v != null && lg != null ? (kind === "pct" ? fmt.signed((v - lg) * 100) : fmt.signed(v - lg, 2)) : "—"}</td></tr>;
}

function OverviewTab({ ov, pid, scope }: { ov: any; pid: number; scope: Scope }) {
  const r = ov.summary?.rates;
  const lg = ov.league;
  if (!r) return <div className="empty">No minutes in this scope. Change the season or competition in Settings or the toolbar.</div>;
  return (
    <div className="cols c3">
      <Section title="Production" note="per minute · per 75 possessions">
        <table className="t"><thead><tr><th className="l">Stat</th><th>Player</th><th>League</th><th>Δ</th></tr></thead><tbody>
          <RateRow id="pts_min" v={r.pts_min} lg={lg.pts_min} kind="n2" /><RateRow id="fga_min" v={r.fga_min} lg={lg.fga_min} kind="n2" /><RateRow id="fgm_min" v={r.fgm_min} kind="n2" />
          <RateRow id="fg3a_min" v={r.fg3a_min} kind="n2" /><RateRow id="ast_min" v={r.ast_min} lg={lg.ast_min} kind="n2" /><RateRow id="tov_min" v={r.tov_min} lg={lg.tov_min} kind="n2" />
          <RateRow id="oreb_min" v={r.oreb_min} kind="n2" /><RateRow id="dreb_min" v={r.dreb_min} kind="n2" /><RateRow id="stl_min" v={r.stl_min} kind="n2" /><RateRow id="blk_min" v={r.blk_min} kind="n2" /><RateRow id="fta_min" v={r.fta_min} kind="n2" />
          <tr><td className="l"><Abbr id="pts_75" /></td><td>{fmt.n(r.pts_75)}</td><td className="muted">—</td><td /></tr>
          <tr><td className="l">AST/75 · TOV/75</td><td>{fmt.n(r.ast_75)} · {fmt.n(r.tov_75)}</td><td className="muted">—</td><td /></tr>
          <tr><td className="l">REB/75</td><td>{fmt.n(r.reb_75)}</td><td className="muted">—</td><td /></tr>
        </tbody></table>
      </Section>
      <Section title="Usage & efficiency">
        <table className="t"><thead><tr><th className="l">Stat</th><th>Player</th><th>League</th><th>Δ</th></tr></thead><tbody>
          <RateRow id="usg" v={r.usg} lg={lg.usg} /><tr><td className="l"><Abbr id="poss_usg" /></td><td>{fmt.pct(ov.poss_usage?.poss_usg)}</td><td className="muted">—</td><td /></tr>
          <RateRow id="fga_share" v={r.fga_share} /><RateRow id="ast_pct" v={r.ast_pct} /><RateRow id="tov_pct" v={r.tov_pct} lg={lg.tov_pct} /><tr><td className="l"><Abbr id="ast_tov" /></td><td>{fmt.n(r.ast_tov, 2)}</td><td className="muted">—</td><td /></tr>
          <RateRow id="ts" v={r.ts} lg={lg.ts} /><RateRow id="efg" v={r.efg} lg={lg.efg} /><tr><td className="l"><Abbr id="pts_fga" /></td><td>{fmt.n(r.pts_fga, 2)}</td><td className="muted">—</td><td /></tr>
          <RateRow id="fg2_pct" v={r.fg2_pct} /><RateRow id="fg3_pct" v={r.fg3_pct} lg={lg.fg3_pct} /><RateRow id="ft_pct" v={r.ft_pct} lg={lg.ft_pct} /><RateRow id="ftr" v={r.ftr} lg={lg.ftr} kind="n2" /><RateRow id="fg3ar" v={r.fg3ar} lg={lg.fg3ar} />
          <RateRow id="oreb_pct" v={r.oreb_pct} /><RateRow id="dreb_pct" v={r.dreb_pct} />
        </tbody></table>
      </Section>
      <div>
        <Section title="Sample & context">
          <dl className="kv">
            <dt>Games / starts</dt><dd>{r.gp} / {r.gs}</dd><dt>Minutes</dt><dd>{fmt.i(r.min)} ({fmt.n(r.mpg)} per game)</dd>
            <dt>True-shooting attempts</dt><dd>{fmt.i(ov.sample?.tsa)}</dd><dt>On-court possessions</dt><dd>{fmt.i(r.on_poss)} off · {fmt.i(r.on_poss_o)} def</dd>
            <dt>Plus / minus</dt><dd>{fmt.signed(r.pm, 0)}</dd><dt>First / last game</dt><dd>{fmt.date(ov.summary.first_date)} – {fmt.date(ov.summary.last_date)}</dd>
            <dt>League ORtg</dt><dd>{fmt.n(lg.ortg)} · pace {fmt.n(lg.pace)}</dd>
          </dl>
          <p className="mini" style={{ marginTop: 10 }}>Observed values only. Shrunk estimates appear on the shot profile (per zone) and in the conditional models. Preseason, regular season and prior seasons are never pooled into one number.</p>
        </Section>
        <Section title="Seasons" note="observed · each competition separate">
          <table className="t"><thead><tr><th className="l">Season</th><th>GP</th><th>MIN</th><th>PTS/MIN</th><th>USG%</th><th>TS%</th></tr></thead><tbody>
            {ov.seasons.map((s: any) => <tr key={s.season + s.stype} className={s.season === scope.season && s.stype === scope.stype ? "" : "faint"}><td className="l">{s.season} {STYPE_LABEL[s.stype] || s.stype} <span className="dim">{s.team}</span></td><td>{s.gp}</td><td>{fmt.i(s.min)}</td><td>{fmt.n(s.pts_min, 2)}</td><td>{fmt.pct(s.usg)}</td><td>{fmt.pct(s.ts)}</td></tr>)}
          </tbody></table>
        </Section>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- shot profile
type Mode = "rating" | "volume" | "accuracy" | "value" | "residual" | "freq";
const MODES: [Mode, string][] = [["rating", "Hot / cold rating"], ["volume", "Shot volume"], ["accuracy", "Accuracy"], ["value", "Expected value"], ["residual", "Actual − expected"], ["freq", "Frequency per minute"]];

function ShotTab({ pid, scope, team, ov }: { pid: number; scope: Scope; team: any; ov: any }) {
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("rating");
  const [sel, setSel] = useState<ZoneId | null>(null);
  const [showShots, setShowShots] = useState(false);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const [pick, setPick] = useState<number | null>(null);
  const [fl, setFl] = useState<Record<string, string>>({});
  const [cond, setCond] = useState<any>(null);
  const [mates, setMates] = useState<any[]>([]);
  useEffect(() => { getJson<any>(`/api/players/${pid}/usage`, scopeParams(scope)).then((u) => setMates(u.teammates || [])).catch(() => setMates([])); }, [pid, scope.season, scope.stype]);
  useEffect(() => {
    setErr(null);
    getJson<any>(`/api/players/${pid}/shots`, { ...scopeParams(scope), ...fl }).then(setData).catch((e) => setErr(e.message));
  }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n, JSON.stringify(fl)]);
  useEffect(() => {
    getJson<any>(`/api/players/${pid}/conditional`, { ...scopeParams(scope), ...fl }).then(setCond).catch(() => setCond(null));
  }, [pid, scope.season, scope.stype, scope.as_of, JSON.stringify(fl)]);
  const prof = data?.profile;
  const values = useMemo<Partial<Record<ZoneId, ZoneValue>>>(() => {
    if (!prof) return {};
    const out: Partial<Record<ZoneId, ZoneValue>> = {};
    const maxFga = Math.max(1, ...ZONES.map((z) => prof.zone11[z]?.fga || 0));
    const maxFreq = Math.max(0.001, ...ZONES.map((z) => prof.zone11[z]?.fga_min || 0));
    for (const z of ZONES) {
      const v = prof.zone11[z];
      if (!v) continue;
      const xz = cond?.zones?.[z];
      if (mode === "rating") out[z] = { fill: RATING_COLOR[v.rating.rating], label: v.fga ? `${fmt.pct0(v.fg)}%` : "", sub: v.fga ? `${v.fgm}/${v.fga}` : "", pattern: v.rating.rating === "INSUFFICIENT" && v.fga > 0 };
      else if (mode === "volume") out[z] = { fill: sequential(v.fga, 0, maxFga), label: `${v.fga}`, sub: v.fga ? `${fmt.pct0(v.fga_share)}%` : "" };
      else if (mode === "accuracy") out[z] = { fill: v.fga >= 8 ? diverging((v.adj_fg ?? 0) - (v.league_fg ?? 0), 0.12) : "#262626", label: v.fga ? `${fmt.pct0(v.adj_fg)}%` : "", sub: v.fga ? `obs ${fmt.pct0(v.fg)}` : "", pattern: v.fga > 0 && v.fga < 8 };
      else if (mode === "value") out[z] = { fill: xz ? sequential(xz.xppa, 0.75, 1.35) : sequential(v.adj_ppa, 0.75, 1.35), label: xz ? fmt.n(xz.xppa, 2) : v.adj_ppa != null ? fmt.n(v.adj_ppa, 2) : "", sub: xz ? "xPPA" : "EB ppa" };
      else if (mode === "residual") out[z] = { fill: xz && v.fga >= 8 ? diverging(xz.resid, 0.12) : "#262626", label: xz && v.fga ? fmt.signed(xz.resid * 100, 0) : "", sub: xz ? `n ${v.fga}` : "model not fitted", pattern: !!xz && v.fga > 0 && v.fga < 8 };
      else out[z] = { fill: sequential(v.fga_min, 0, maxFreq), label: v.fga ? fmt.n(v.fga_min, 3) : "", sub: v.fga ? "/min" : "" };
    }
    return out;
  }, [prof, mode, cond]);
  const shots = useMemo(() => (data?.shots || []).map((s: any, i: number) => ({ x: s.x, y: s.y, made: s.made, i })), [data]);
  if (err) return <div className="err">{err}</div>;
  if (!data) return <div className="spin">Loading shots…</div>;
  const z = sel ? prof.zone11[sel] : null;
  const czone = sel && cond?.zones?.[sel];
  const hs = hover ? data.shots[hover.i] : null;
  const ps = pick != null ? data.shots[pick] : null;
  const setF = (k: string, v: string) => setFl((f) => { const n = { ...f }; if (v === "" || v == null) delete n[k]; else n[k] = v; return n; });
  const listAdd = (k: string, v: string) => setF(k, [...(fl[k] ? fl[k].split(",") : []), v].filter((x, i, a) => a.indexOf(x) === i).join(","));
  const listDel = (k: string, v: string) => setF(k, (fl[k] || "").split(",").filter((x) => x !== v).join(","));
  const nameOf = (id: string) => mates.find((m) => String(m.pid) === id)?.name || data.shots?.find?.((s: any) => false) || id;
  return (
    <div>
      <div className="ctx">
        <label>Period <select value={fl.period || ""} onChange={(e) => setF("period", e.target.value)}><option value="">all</option>{[1, 2, 3, 4, 5].map((p) => <option key={p} value={p}>{p <= 4 ? "Q" + p : "OT"}</option>)}</select></label>
        <label>Score <select value={fl.diff_abs_max ?? fl.diff_min ?? ""} onChange={(e) => { const v = e.target.value; setFl((f) => { const n = { ...f }; delete n.diff_abs_max; delete n.diff_min; delete n.diff_max; if (v === "close") n.diff_abs_max = "5"; if (v === "lead") n.diff_min = "1"; if (v === "trail") n.diff_max = "-1"; if (v === "blow") n.diff_min = "16"; return n; }); }}>
          <option value="">any</option><option value="close">within 5</option><option value="lead">leading</option><option value="trail">trailing</option><option value="blow">up 16+</option></select></label>
        <label>Clock <select value={fl.clock_max || ""} onChange={(e) => setF("clock_max", e.target.value)}><option value="">any</option><option value="120">last 2:00</option><option value="300">last 5:00</option><option value="24">last 0:24</option></select></label>
        <label>Home <select value={fl.home || ""} onChange={(e) => setF("home", e.target.value)}><option value="">any</option><option value="true">home</option><option value="false">away</option></select></label>
        <label>Mechanics <select value={fl.mech || ""} onChange={(e) => setF("mech", e.target.value)}><option value="">any</option>{(prof.mechanics || []).map((m: any) => <option key={m.mech} value={m.mech}>{m.mech} ({m.n})</option>)}</select></label>
        <label>Distance <input style={{ width: 44 }} placeholder="min" value={fl.dist_min || ""} onChange={(e) => setF("dist_min", e.target.value)} /> – <input style={{ width: 44 }} placeholder="max" value={fl.dist_max || ""} onChange={(e) => setF("dist_max", e.target.value)} /></label>
        <label>Teammate on <select value="" onChange={(e) => e.target.value && listAdd("with", e.target.value)}><option value="">add…</option>{mates.map((m) => <option key={m.pid} value={m.pid}>{m.name || m.pid}</option>)}</select></label>
        <label>Teammate off <select value="" onChange={(e) => e.target.value && listAdd("without", e.target.value)}><option value="">add…</option>{mates.map((m) => <option key={m.pid} value={m.pid}>{m.name || m.pid}</option>)}</select></label>
        {(["with", "without", "vs", "vs_without"] as const).map((k) => (fl[k] || "").split(",").filter(Boolean).map((v) => <span key={k + v} className="chip">{k === "with" ? "on" : k === "without" ? "off" : k === "vs" ? "vs" : "vs w/o"} {nameOf(v)} <button onClick={() => listDel(k, v)}>×</button></span>))}
        {Object.keys(fl).length > 0 && <button className="btn sm" onClick={() => setFl({})}>clear</button>}
      </div>
      <div className="court-wrap">
        <div>
          <div className="court-modes">
            {MODES.map(([m, l]) => <button key={m} className={"btn sm" + (mode === m ? " on" : "")} onClick={() => setMode(m)}>{l}</button>)}
            <button className={"btn sm" + (showShots ? " on" : "")} onClick={() => setShowShots((x) => !x)}>Shots ({data.shots.length})</button>
          </div>
          <Court values={values} selected={sel} onSelect={setSel} shots={shots} showShots={showShots} onShotHover={(i, e) => setHover(i == null ? null : { i, x: e!.clientX, y: e!.clientY })} onShotClick={(i) => setPick(i)} />
          {mode === "rating" ? (
            <div className="legend"><span><i style={{ background: RATING_COLOR.COLD }} />Cold</span><span><i style={{ background: RATING_COLOR.NEUTRAL }} />Neutral</span><span><i style={{ background: RATING_COLOR.HOT }} />Hot</span><span><i style={{ background: RATING_COLOR.LETHAL }} />Lethal</span><span className="insuf"><i />Insufficient (&lt; 8)</span><span className="grow" /><Abbr id="hot_zone" label="how zones are rated" /></div>
          ) : mode === "accuracy" ? <div className="legend"><span><i style={{ background: diverging(-0.1, 0.12) }} />below league</span><span><i style={{ background: diverging(0, 0.12) }} />league</span><span><i style={{ background: diverging(0.1, 0.12) }} />above league</span><span className="grow" /><Abbr id="zone_fg_adj" label="adjusted FG% (shrunk)" /></div>
            : mode === "residual" ? <div className="legend"><span>observed − model expected FG%, pts</span><span className="grow" /><Abbr id="actual_minus_expected" label="definition" />{!cond && <span className="stale"> · model not fitted for this scope</span>}</div>
            : mode === "value" ? <div className="legend"><span>points per attempt {cond ? "(conditional model xFG% × value)" : "(empirical-Bayes adjusted FG% × value)"}</span><span className="grow" /><Abbr id={cond ? "xpts" : "zone_ppa"} /></div>
            : <div className="legend"><span>{mode === "volume" ? "attempts and share of FGA" : "attempts per minute on court"}</span></div>}
          {hs && hover && <div className="shot-pop" style={{ left: hover.x + 12, top: hover.y + 12 }}><b>{hs.made ? "Made" : "Missed"} {hs.pts || (hs.zone.includes("3") ? 3 : 2)}-pt</b> · {fmt.n(hs.dist, 1)} ft · {hs.mech_class}{hs.descriptor ? ` (${hs.descriptor})` : ""}<br />{fmt.date(hs.date)} vs {hs.opp} · {hs.period <= 4 ? "Q" + hs.period : "OT"} {fmt.clock(hs.clock_s)} · {hs.score_diff >= 0 ? "+" : ""}{hs.score_diff}{hs.and_one ? " · and-one" : ""}</div>}
        </div>
        <div>
          {z ? <ZoneDetail z={z} sel={sel!} prof={prof} cz={czone} pid={pid} scope={scope} cond={cond} /> : (
            <div className="zone-detail">
              <h2>Shot profile</h2>
              <p className="mini">Click a region for volume, accuracy (observed vs adjusted vs expected), scoring, conditional usage and consistency. Hover a shot to see its game, time, score and classification.</p>
              <ShotMix zones={Object.fromEntries(Object.entries(prof.zones).map(([k, v]: any) => [k, { share: v.fga_share || 0 }]))} fga={prof.fga} league={data.league.zone} height={8} legend />
              <h3>Scoring sources</h3>
              <table className="t"><thead><tr><th className="l">Source</th><th>ATT</th><th>share of FGA</th><th>FG% / FT%</th><th>lg</th><th>PTS</th><th>PTS%</th><th>ATT/min</th></tr></thead><tbody>
                {ZONE_ORDER.map((k) => { const v = prof.zones[k]; return <tr key={k} className={v.fga ? "" : "faint"}><td className="l">{ZONE_LABEL[k]}</td><td>{v.fga}</td><td>{fmt.pct0(v.fga_share)}</td><td>{fmt.pct(v.fg)}</td><td className="muted">{fmt.pct(v.league_fg)}</td><td>{v.pts}</td><td>{fmt.pct0(v.pts_share)}</td><td>{fmt.n(v.fga_min, 3)}</td></tr>; })}
                <tr><td className="l">Free throws <span className="dim">(FTA, not FGA)</span></td><td>{prof.fta}</td><td className="dim">n/a</td><td>{fmt.pct(prof.ft_pct)}</td><td className="muted">—</td><td>{prof.ft_pts}</td><td>{fmt.pct0(prof.ft_pts_share)}</td><td>{fmt.n(prof.ft_per_min, 3)}</td></tr>
              </tbody></table>
              <h3>Mechanics <span className="dim">(feed labels, overlapping)</span></h3>
              <table className="t"><thead><tr><th className="l">Class</th><th>n</th><th>share</th><th>FG%</th></tr></thead><tbody>
                {prof.mechanics.map((m: any) => <tr key={m.mech}><td className="l">{m.mech}</td><td>{m.n}</td><td>{fmt.pct0(m.share)}</td><td>{fmt.pct(m.fg)}</td></tr>)}
                <tr><td className="l">assisted (makes only)</td><td>{prof.mech_flags.assisted.n}</td><td className="muted">—</td><td className="muted">proxy</td></tr>
                <tr><td className="l">fastbreak</td><td>{prof.mech_flags.fastbreak.n}</td><td>{fmt.pct0(prof.fga ? prof.mech_flags.fastbreak.n / prof.fga : null)}</td><td>{fmt.pct(prof.mech_flags.fastbreak.fg)}</td></tr>
                <tr><td className="l">second chance</td><td>{prof.mech_flags.second_chance.n}</td><td>{fmt.pct0(prof.fga ? prof.mech_flags.second_chance.n / prof.fga : null)}</td><td>{fmt.pct(prof.mech_flags.second_chance.fg)}</td></tr>
              </tbody></table>
              {cond?.decomposition && <><h3>Observed vs expected (all attempts)</h3><dl className="grid"><dt>Observed FG% · xFG%</dt><dd>{fmt.pct(cond.decomposition.observed)} · {fmt.pct(cond.decomposition.xfg_full)}</dd><dt>Selection · ability · context · residual</dt><dd>{fmt.signed(cond.decomposition.selection * 100)} · {fmt.signed(cond.decomposition.ability * 100)} · {fmt.signed(cond.decomposition.context * 100)} · {fmt.signed(cond.decomposition.residual * 100)}</dd><dt>Mean shot difficulty</dt><dd>{fmt.signed(cond.decomposition.difficulty, 2)} sd</dd></dl></>}
              <p className="mini">{prof.note_unavailable.join(" · ")}</p>
            </div>
          )}
          {ps && (
            <div className="zone-detail" style={{ marginTop: 10 }}>
              <div className="row"><h2 className="grow">Shot</h2><button className="btn sm" onClick={() => setPick(null)}>close</button></div>
              <dl className="grid"><dt>Result</dt><dd>{ps.made ? "Made" : "Missed"} ({ps.sub_type}{ps.descriptor ? `, ${ps.descriptor}` : ""})</dd><dt>Game</dt><dd><a href={`#/game/${ps.gid}`}>{fmt.date(ps.date)} vs {ps.opp}</a></dd><dt>Time</dt><dd>{ps.period <= 4 ? "Q" + ps.period : "OT"} {fmt.clock(ps.clock_s)}</dd><dt>Score (team)</dt><dd>{ps.score_diff >= 0 ? "+" : ""}{ps.score_diff}</dd><dt>Distance</dt><dd>{fmt.n(ps.dist, 1)} ft</dd><dt>Zone</dt><dd>{ZONE_NAME[ps.zone11 as ZoneId]}</dd><dt>Qualifiers</dt><dd>{ps.qualifiers || "—"}</dd><dt>Offensive five</dt><dd className="mono">{ps.off_lineup}</dd><dt>Defensive five</dt><dd className="mono">{ps.def_lineup}</dd><dt>Shot clock</dt><dd className="dim">unavailable</dd></dl>
            </div>
          )}
        </div>
      </div>
      <Section title="Shooting by game" note="observed FG% per game · rolling 5">
        <ByGame rows={data.by_game} />
      </Section>
    </div>
  );
}

function ZoneDetail({ z, sel, prof, cz, pid, scope, cond }: { z: any; sel: ZoneId; prof: any; cz: any; pid: number; scope: Scope; cond: any }) {
  const [roll, setRoll] = useState<any[] | null>(null);
  const [split, setSplit] = useState<any>(null);
  const [hist, setHist] = useState<any>(null);
  useEffect(() => { getJson<any>(`/api/players/${pid}/distributions`, { ...scopeParams(scope), zone11: sel }).then((d) => setHist(d.historical)).catch(() => setHist(null)); }, [pid, sel, scope.season, scope.stype]);
  useEffect(() => { getJson<any>(`/api/players/${pid}/zone/${sel}`, scopeParams(scope)).then((d) => { setRoll(d.by_game); setSplit(d); }).catch(() => { setRoll(null); setSplit(null); }); }, [pid, sel, scope.season, scope.stype]);
  const r = z.rating;
  return (
    <div className="zone-detail">
      <div className="row"><h2 className="grow">{z.label}</h2><span className="rating" style={{ background: RATING_COLOR[r.rating] }}>{r.rating}</span></div>
      <div className="mini">{r.z != null ? `z = ${fmt.signed(r.z, 2)} vs league (adjusted PPA ${fmt.n(r.adj_ppa, 2)} vs ${fmt.n(r.league_ppa, 2)}, posterior sd ${fmt.n(r.sd_ppa, 3)})` : "not enough attempts to rate"}</div>
      <h3>Volume</h3>
      <dl className="grid"><dt>Attempts · makes</dt><dd>{z.fga} · {z.fgm}</dd><dt>Attempts per minute</dt><dd>{fmt.n(z.fga_min, 3)}</dd><dt>Share of FGA</dt><dd>{fmt.pct(z.fga_share)}</dd><dt>And-ones</dt><dd>{z.and_ones}</dd></dl>
      <h3>Accuracy</h3>
      <dl className="grid"><dt>Observed FG%</dt><dd>{fmt.pct(z.fg)}</dd><dt><Abbr id="zone_fg_adj" label="Adjusted FG%" /> (90% CI)</dt><dd>{fmt.pct(z.adj_fg)} <span className="dim">({fmt.pct0(z.adj_lo)}–{fmt.pct0(z.adj_hi)})</span></dd><dt>Data weight · κ</dt><dd>{fmt.pct0(z.shrink_weight)}% · {z.kappa}</dd><dt>League FG%</dt><dd>{fmt.pct(z.league_fg)}</dd><dt>vs league</dt><dd className={(z.fg_vs_league ?? 0) >= 0 ? "good" : "bad"}>{z.fg_vs_league != null ? fmt.signed(z.fg_vs_league * 100) : "—"}</dd>
        {cz ? <><dt><Abbr id="cond_make" label="Matchup-adjusted xFG%" /></dt><dd>{fmt.pct(cz.xfg)} <span className="dim">±{fmt.pct(cz.xfg_sd)}</span></dd><dt>Underlying ability FG% (no context)</dt><dd>{fmt.pct(cz.xfg_nocontext)}</dd><dt>League surface FG% (shot quality)</dt><dd>{fmt.pct(cz.surface)}</dd><dt><Abbr id="shot_difficulty" label="Shot difficulty" /></dt><dd>{fmt.signed(cz.difficulty, 2)} sd</dd><dt>Context effect · ability effect</dt><dd>{fmt.signed(cz.context_effect * 100)} · {fmt.signed(cz.ability_effect * 100)}</dd><dt><Abbr id="actual_minus_expected" label="Actual − expected" /></dt><dd className={cz.resid >= 0 ? "good" : "bad"}>{fmt.signed(cz.resid * 100)}</dd><dt>Effective family sample</dt><dd>{cz.eff_n} attempts · offset {fmt.signed(cz.offset ?? 0, 2)} ± {fmt.n(cz.offset_sd, 2)}</dd>
          <dt><Abbr id="predictive_interval" label={`Predictive 80% (next ${cz.predictive.n_future})`} /></dt><dd>{fmt.pct0(cz.predictive.rate_lo)}–{fmt.pct0(cz.predictive.rate_hi)}% · P(≥50%) {fmt.pct0(cz.predictive.p_rate_ge["0.5"])}%</dd></> : <><dt>Model xFG%</dt><dd className="dim">not fitted</dd></>}</dl>
      {hist && hist.games_used >= 3 && <><h3>Historical per-game distribution <span className="dim">(<Abbr id="hist_quartiles" label="Q1/Q3" />, {hist.games_used} games with 3+ attempts)</span></h3>
        <dl className="grid"><dt>Mean · median</dt><dd>{fmt.pct(hist.mean)} · {fmt.pct(hist.median)}</dd><dt>Q1 – Q3 (IQR)</dt><dd>{fmt.pct(hist.q1)} – {fmt.pct(hist.q3)} ({fmt.pct(hist.iqr)})</dd><dt>SD · P10 – P90</dt><dd>{fmt.pct(hist.sd)} · {fmt.pct(hist.p10)} – {fmt.pct(hist.p90)}</dd></dl>
        <p className="mini">Three different things: the historical quartiles describe past games; the credible interval (ability) and the predictive interval (next attempts) are model quantities shown above.</p></>}
      <h3>Scoring</h3>
      <dl className="grid"><dt>Points</dt><dd>{z.pts}</dd><dt>Points per attempt</dt><dd>{fmt.n(z.ppa, 2)}</dd><dt>Share of player points</dt><dd>{fmt.pct(z.pts_share)}</dd><dt>Adjusted expected PPA</dt><dd>{fmt.n(z.adj_ppa, 2)}</dd>{cz && <><dt>Model xPPA</dt><dd>{fmt.n(cz.xppa, 2)}</dd></>}</dl>
      {split && (
        <>
          <h3>Conditional usage <span className="dim">(share of his FGA from this zone)</span></h3>
          <dl className="grid">
            <dt>By period</dt><dd>{[1, 2, 3, 4].map((p) => `Q${p} ${fmt.pct0(split.by_period?.[p]?.share)}`).join(" · ")}</dd>
            <dt>Close (±5) · else</dt><dd>{fmt.pct0(split.by_score?.close?.share)} · {fmt.pct0(split.by_score?.other?.share)}</dd>
            {(split.by_teammate || []).slice(0, 4).map((m: any) => <><dt key={"t" + m.pid}>{m.name} on · off</dt><dd key={"d" + m.pid}>{fmt.pct0(m.share_with)} · {fmt.pct0(m.share_without)} <span className="dim">({m.n_with}/{m.n_without})</span></dd></>)}
            {cz?.sel_share != null && <><dt>Model share (context)</dt><dd>{fmt.pct0(cz.sel_share)}</dd></>}
          </dl>
        </>
      )}
      <h3>Consistency</h3>
      {roll ? <><ByGame rows={roll} compact /><dl className="grid"><dt>Attempt-share SD across games</dt><dd>{fmt.pct(split?.share_sd)}</dd><dt>Games with an attempt</dt><dd>{roll.filter((x) => x.n > 0).length}</dd></dl></> : <div className="mini">—</div>}
    </div>
  );
}

function ByGame({ rows, compact }: { rows: any[]; compact?: boolean }) {
  if (!rows?.length) return <div className="mini">no attempts</div>;
  const w = 600, h = compact ? 46 : 60, pad = 2;
  const n = rows.length;
  const x = (i: number) => pad + (i * (w - 2 * pad)) / Math.max(1, n - 1);
  const fgs = rows.map((r) => (r.n ? r.made / r.n : null));
  const roll: (number | null)[] = rows.map((_, i) => { const win = rows.slice(Math.max(0, i - 4), i + 1); const a = win.reduce((s, r) => s + r.n, 0); return a ? win.reduce((s, r) => s + r.made, 0) / a : null; });
  const path = (vals: (number | null)[]) => vals.map((v, i) => (v == null ? null : `${x(i).toFixed(1)},${(h - pad - v * (h - 2 * pad)).toFixed(1)}`)).reduce((acc, p, i) => (p == null ? acc : acc + (acc && vals[i - 1] != null ? "L" : "M") + p), "");
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" style={{ height: h }}>
      <line className="base" x1={0} x2={w} y1={h - pad - 0.5 * (h - 2 * pad)} y2={h - pad - 0.5 * (h - 2 * pad)} />
      {fgs.map((v, i) => (v == null ? null : <circle key={i} cx={x(i)} cy={h - pad - v * (h - 2 * pad)} r={1.6} fill="#777" />))}
      <path className="roll" d={path(roll) || ""} />
    </svg>
  );
}

// ---------------------------------------------------------------- usage
function UsageTab({ pid, scope, ov }: { pid: number; scope: Scope; ov: any }) {
  const [u, setU] = useState<any>(null);
  const [cond, setCond] = useState<any>(null);
  useEffect(() => { getJson<any>(`/api/players/${pid}/usage`, scopeParams(scope)).then(setU); getJson<any>(`/api/players/${pid}/conditional`, scopeParams(scope)).then(setCond).catch(() => setCond(null)); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  if (!u) return <div className="spin">Loading…</div>;
  if (!u.available) return <div className="empty">No on-court data in scope.</div>;
  const r = u.rates;
  const pu = u.poss_usage;
  return (
    <div className="cols c2">
      <div>
        <Section title="Possession-ending usage" note="two independent estimates">
          <table className="t"><thead><tr><th className="l">Measure</th><th>Value</th><th>Basis</th></tr></thead><tbody>
            <tr><td className="l"><Abbr id="usg" label="USG% (event estimate)" /></td><td>{fmt.pct(r.usg)}</td><td className="muted">{fmt.i(r.usage_events)} usage events / on-court team events</td></tr>
            <tr><td className="l"><Abbr id="poss_usg" label="Possession-ending share" /></td><td>{fmt.pct(pu.poss_usg)}</td><td className="muted">{pu.ended} of {pu.on_poss} on-court possessions</td></tr>
            <tr><td className="l">— ended by FGA</td><td>{fmt.pct(pu.on_poss ? pu.fga_ended / pu.on_poss : null)}</td><td className="muted">{pu.fga_ended}</td></tr>
            <tr><td className="l">— ended by FT trip</td><td>{fmt.pct(pu.on_poss ? pu.ft_ended / pu.on_poss : null)}</td><td className="muted">{pu.ft_ended}</td></tr>
            <tr><td className="l">— ended by turnover</td><td>{fmt.pct(pu.on_poss ? pu.tov_ended / pu.on_poss : null)}</td><td className="muted">{pu.tov_ended}</td></tr>
            <tr><td className="l">Points per possession he ended</td><td>{fmt.n(pu.ppp_when_ended, 3)}</td><td className="muted">vs team on-court {fmt.n(r.on_ortg != null ? r.on_ortg / 100 : null, 3)}</td></tr>
            <tr><td className="l"><Abbr id="fga_share" /></td><td>{fmt.pct(r.fga_share)}</td><td className="muted">of team FGA on court</td></tr>
            <tr><td className="l"><Abbr id="ast_pct" /></td><td>{fmt.pct(r.ast_pct)}</td><td className="muted">{r.ast} AST</td></tr>
            <tr><td className="l"><Abbr id="ast_tov" /></td><td>{fmt.n(r.ast_tov, 2)}</td><td className="muted">{r.ast} / {r.tov}</td></tr>
            <tr><td className="l"><Abbr id="tov_pct" /></td><td>{fmt.pct(r.tov_pct)}</td><td className="muted">{r.tov} TOV</td></tr>
          </tbody></table>
          <p className="mini">The event estimate uses 0.44 × FTA for free-throw possessions; the possession-ending share attributes each reconstructed possession to its last usage event. They are kept separate on purpose.</p>
        </Section>
        {cond?.usage && (
          <Section title="Conditional usage model" note={<Abbr id="cond_usage" label="definition" />}>
            <dl className="kv"><dt>Player baseline (model)</dt><dd>{fmt.pct(cond.usage.baseline)}</dd><dt>With the usual starting five</dt><dd>{fmt.pct(cond.usage.with_starters)}</dd><dt>Observed (same scope)</dt><dd>{fmt.pct(pu.poss_usg)}</dd></dl>
            {cond.usage.scenarios?.length ? <table className="t" style={{ marginTop: 8 }}><thead><tr><th className="l">Scenario</th><th>Model P(use)</th><th>Observed</th><th>n</th></tr></thead><tbody>
              {cond.usage.scenarios.map((s: any) => <tr key={s.label}><td className="l">{s.label}</td><td>{fmt.pct(s.model)}</td><td>{fmt.pct(s.observed)}</td><td className="muted">{s.n}</td></tr>)}
            </tbody></table> : null}
            <p className="mini">Model estimates generalize through teammate-usage features; observed values are the raw split for the same segments. A scenario with few possessions is an estimate, not a measurement.</p>
          </Section>
        )}
      </div>
      <Section title="Usage with and without each teammate" note={<Abbr id="usg_with_without" label="definition" />}>
        <table className="t"><thead><tr><th className="l">Teammate</th><th>Min with</th><th>USG% with</th><th>USG% without</th><th>Δ</th><th>Net with</th><th>Net without</th></tr></thead><tbody>
          {u.teammates.map((m: any) => <tr key={m.pid}><td className="l"><a href={`#/player/${m.pid}`}>{m.name || m.pid}</a></td><td>{fmt.i(m.with.min)}</td><td>{fmt.pct(m.with.usg)}</td><td>{fmt.pct(m.without?.usg)}</td><td className={(m.with.usg ?? 0) - (m.without?.usg ?? 0) >= 0 ? "good" : "bad"}>{m.without?.usg != null && m.with.usg != null ? fmt.signed((m.with.usg - m.without.usg) * 100) : "—"}</td><td>{fmt.signed(m.with.net)}</td><td>{fmt.signed(m.without?.net)}</td></tr>)}
        </tbody></table>
        <p className="mini">Descriptive splits over segments where he was on court. Small "without" samples (few minutes) are noisy; this is not an arithmetic prediction of his usage when a teammate sits.</p>
      </Section>
    </div>
  );
}

// ---------------------------------------------------------------- lineups
function LineupsTab({ pid, scope, ov }: { pid: number; scope: Scope; ov: any }) {
  const [d, setD] = useState<any>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => { getJson<any>(`/api/players/${pid}/lineups`, scopeParams(scope)).then(setD); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  useEffect(() => { if (!d?.team) return; getJson<any>(`/api/teams/${d.team}/board`, scopeParams(scope)).then((b) => setNames(Object.fromEntries(b.players.map((p: any) => [String(p.pid), p.name_i || p.name])))).catch(() => {}); }, [d?.team]);
  if (!d) return <div className="spin">Loading…</div>;
  if (!d.available) return <div className="empty">No lineup data in scope.</div>;
  const r = d.rates;
  const nm = (k: string) => k.split("-").map((p) => names[p] || p).join(" · ");
  return (
    <div>
      <div className="keystats" style={{ gridTemplateColumns: "repeat(6, minmax(0,1fr))", borderTop: 0 }}>
        <K lab={<Abbr id="on_ortg" />} val={fmt.n(r.on_ortg)} /><K lab={<Abbr id="on_drtg" />} val={fmt.n(r.on_drtg)} /><K lab={<Abbr id="on_net" />} val={fmt.signed(r.on_net)} />
        <K lab="Off net" val={fmt.signed(r.off_net)} sub={r.off_poss ? `${fmt.i(r.off_poss)} poss` : ""} /><K lab={<Abbr id="onoff_net" />} val={fmt.signed(r.onoff_net)} /><K lab={<Abbr id="lineup_pace" label="Pace on" />} val={fmt.n(r.on_pace)} />
      </div>
      <Section title="Five-man lineups he played in" note={<><Abbr id="lineup_net" label="net rating" /> · faint below 100 possessions</>}>
        <table className="t"><thead><tr><th className="l">Lineup</th><th>Min</th><th>Games</th><th>Poss</th><th>ORtg</th><th>DRtg</th><th>Net</th><th>Pace</th></tr></thead><tbody>
          {d.lineups.map((l: any) => <tr key={l.lineup} className={(l.poss_f || 0) < 100 ? "faint" : ""}><td className="l">{nm(l.lineup)}</td><td>{fmt.i(l.min)}</td><td>{l.games}</td><td>{l.poss_f}</td><td>{fmt.n(l.ortg)}</td><td>{fmt.n(l.drtg)}</td><td className={(l.net ?? 0) >= 0 ? "good" : "bad"}>{fmt.signed(l.net)}</td><td>{fmt.n(l.pace)}</td></tr>)}
        </tbody></table>
      </Section>
      <Section title="Team's most used lineups" note="context">
        <table className="t"><thead><tr><th className="l">Lineup</th><th>Min</th><th>Poss</th><th>Net</th></tr></thead><tbody>
          {d.team_lineups.map((l: any) => <tr key={l.lineup} className={l.pids.includes(pid) ? "" : "faint"}><td className="l">{nm(l.lineup)}</td><td>{fmt.i(l.min)}</td><td>{l.poss_f}</td><td className={(l.net ?? 0) >= 0 ? "good" : "bad"}>{fmt.signed(l.net)}</td></tr>)}
        </tbody></table>
      </Section>
      <p className="mini">On/off and lineup net ratings describe what happened with those units on the floor; they do not establish individual causal impact. Defender matchup assignments are not in public play-by-play and are not shown (<Abbr id="matchup" label="why" />).</p>
    </div>
  );
}

// ---------------------------------------------------------------- consistency
function ConsistencyTab({ pid, scope }: { pid: number; scope: Scope }) {
  const [c, setC] = useState<any>(null);
  useEffect(() => { getJson<any>(`/api/players/${pid}/consistency`, scopeParams(scope)).then(setC); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  if (!c) return <div className="spin">Loading…</div>;
  if (!c.n) return <div className="empty">No games with 5+ minutes in scope.</div>;
  const keys: [string, string, "pct" | "n2" | "n1" | "int"][] = [["pts", "Points", "int"], ["pts_min", "PTS/MIN", "n2"], ["usg", "USG%", "pct"], ["ts", "TS%", "pct"], ["tov_pct", "TOV%", "pct"], ["fga_min", "FGA/MIN", "n2"], ["ast_min", "AST/MIN", "n2"], ["fg3ar", "3PAr", "pct"], ["ftr", "FTr", "n2"], ["min", "Minutes", "n1"]];
  const f = (v: number | null | undefined, k: string) => (v == null ? "—" : k === "pct" ? fmt.pct(v) : k === "n2" ? fmt.n(v, 2) : k === "int" ? fmt.n(v, 1) : fmt.n(v, 1));
  return (
    <div>
      <Section title="Game-to-game dispersion" note={<>{c.n} games with 5+ min · observed, not predictive · <Abbr id="cv" /> · <Abbr id="mad" /></>}>
        <table className="t"><thead><tr><th className="l">Stat</th><th>Mean</th><th>SD</th><th>Median</th><th>MAD</th><th>CV</th><th>P10</th><th>P90</th><th>SE mean</th><th className="l" style={{ width: 260 }}>Series · rolling 5</th></tr></thead><tbody>
          {keys.map(([k, lab, kind]) => { const s = c.stats[k]; if (!s) return null; return (
            <tr key={k}><td className="l"><Abbr id={k === "pts" ? "cv" : k} label={lab} /></td><td>{f(s.mean, kind)}</td><td>{f(s.sd, kind)}</td><td>{f(s.median, kind)}</td><td>{f(s.mad, kind)}</td><td>{fmt.n(s.cv, 2)}</td><td>{f(s.p10, kind)}</td><td>{f(s.p90, kind)}</td><td>{f(s.se_mean, kind)}</td><td className="l"><Spark series={s.series} roll={s.roll5} /></td></tr>); })}
        </tbody></table>
      </Section>
      <div className="cols c2">
        <Section title="Threshold rates" note={<Abbr id="thresh" label="empirical frequency" />}>
          {Object.entries(c.threshold_rates).map(([k, arr]: any) => (
            <div key={k} className="hbar-group" style={{ marginBottom: 8 }}><div className="caps" style={{ marginBottom: 2 }}>{k === "pts" ? "Points" : k === "pts_min" ? "PTS/MIN" : k.toUpperCase()}</div>
              {arr.map((t: any) => <div key={t.ge} className="hbar"><span className="lab num">≥ {k === "pts" ? t.ge : k === "pts_min" ? t.ge.toFixed(2) : (t.ge * 100).toFixed(0) + "%"}</span><div className="bar"><i style={{ width: `${t.p * 100}%` }} /></div><span className="num">{fmt.pct0(t.p)}%</span><span className="dim num">{t.n}</span></div>)}
            </div>
          ))}
        </Section>
        <Section title="Reading this" >
          <p className="mini">Standard deviation and MAD describe the observed spread of per-game values. The coefficient of variation divides by the (minutes-weighted) mean so a low-usage player is not called "consistent" just because his numbers are small. SE of the mean is the uncertainty of the season average under independence; it is not a forecast interval. Rate stats from short games are noisier, so games under 5 minutes are excluded. Preseason and regular season are never pooled.</p>
        </Section>
      </div>
    </div>
  );
}

function Spark({ series, roll }: { series: (number | null)[]; roll: (number | null)[] }) {
  const w = 260, h = 26, pad = 2;
  const vals = series.filter((v): v is number => v != null);
  if (!vals.length) return null;
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const x = (i: number) => pad + (i * (w - 2 * pad)) / Math.max(1, series.length - 1);
  const y = (v: number) => h - pad - ((v - lo) / Math.max(1e-9, hi - lo)) * (h - 2 * pad);
  const path = (vs: (number | null)[]) => vs.reduce((acc, v, i) => (v == null ? acc : acc + (acc && vs[i - 1] != null ? "L" : "M") + `${x(i).toFixed(1)},${y(v).toFixed(1)}`), "");
  return <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" style={{ height: h, width: w }}>{series.map((v, i) => (v == null ? null : <circle key={i} cx={x(i)} cy={y(v)} r={1.2} fill="#666" />))}<path className="roll" d={path(roll) || ""} /></svg>;
}

// ---------------------------------------------------------------- game log
function GameLogTab({ pid, scope }: { pid: number; scope: Scope }) {
  const [g, setG] = useState<any>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [det, setDet] = useState<any>(null);
  useEffect(() => { getJson<any>(`/api/players/${pid}/gamelog`, scopeParams(scope)).then(setG); }, [pid, scope.season, scope.stype, scope.as_of, scope.last_n]);
  useEffect(() => { if (!open) { setDet(null); return; } getJson<any>(`/api/players/${pid}/game/${open}`).then(setDet); }, [open]);
  if (!g) return <div className="spin">Loading…</div>;
  return (
    <Section title="Game log" note="click a game for its possessions, shots and events">
      <table className="t"><thead><tr><th className="l">Date</th><th className="l">Opp</th><th className="l">Result</th><th>GS</th><th>MIN</th><th>PTS</th><th>FG</th><th>3P</th><th>FT</th><th>REB</th><th>AST</th><th>TOV</th><th>PF</th><th>+/-</th><th>USG%</th><th>TS%</th><th className="l">On court</th></tr></thead><tbody>
        {[...g.games].reverse().map((x: any) => {
          const c = x.counts; const r = x.rates;
          return (
            <>
              <tr key={x.gid} onClick={() => setOpen(open === x.gid ? null : x.gid)} style={{ cursor: "pointer" }} className={x.min ? "" : "faint"}>
                <td className="l">{fmt.date(x.date)}</td><td className="l">{x.home ? "vs" : "@"} {x.opp}</td><td className="l">{x.result}</td><td>{x.starter ? "●" : ""}</td><td>{fmt.n(x.min, 1)}</td>
                {x.min ? <><td>{c.pts}</td><td>{c.fgm}-{c.fga}</td><td>{c.fg3m}-{c.fg3a}</td><td>{c.ftm}-{c.fta}</td><td>{c.oreb + c.dreb}</td><td>{c.ast}</td><td>{c.tov}</td><td>{c.pf}</td><td>{fmt.signed(x.pm, 0)}</td><td>{fmt.pct(r?.usg)}</td><td>{fmt.pct(r?.ts)}</td></> : <td colSpan={11} className="l dim">{x.dnp || x.status || "DNP"}</td>}
                <td className="l"><Strip stints={x.stints} /></td>
              </tr>
              {open === x.gid && (
                <tr key={x.gid + "d"}><td colSpan={17} className="l">
                  {!det ? <div className="spin">Loading…</div> : (
                    <div className="cols c2" style={{ padding: "8px 0" }}>
                      <div><div className="caps">Possessions he ended ({det.possessions.filter((p: any) => p.end_pid === pid).length} of {det.possessions.length} on court)</div>
                        <div className="feed" style={{ maxHeight: 260 }}>{det.possessions.filter((p: any) => p.end_pid === pid).map((p: any) => <div key={p.poss_idx}><span className="dim">{fmt.elapsedQ(p.end_s)}</span><span>{p.outcome}</span><span>{p.pts} pts · {p.fga} FGA · {p.fta} FTA{p.oreb ? ` · ${p.oreb} OREB` : ""}</span><span className="dim">{p.score_diff_start >= 0 ? "+" : ""}{p.score_diff_start}</span></div>)}</div></div>
                      <div><div className="caps">Events ({det.events.length}) · <a href={`#/game/${x.gid}`}>full game →</a></div>
                        <div className="feed" style={{ maxHeight: 260 }}>{det.events.map((e: any) => <div key={e.action_number}><span className="dim">{fmt.elapsedQ(e.elapsed_s)}</span><span>{e.action_type}</span><span>{e.description}</span><span className="dim">{e.score_away}-{e.score_home}</span></div>)}</div></div>
                    </div>
                  )}
                </td></tr>
              )}
            </>
          );
        })}
      </tbody></table>
    </Section>
  );
}

function Strip({ stints }: { stints: string | null }) {
  const segs = (stints || "").split(";").filter(Boolean).map((s) => s.split("-").map(Number));
  const cells = Array.from({ length: 48 }, (_, m) => segs.some(([a, b]) => a < (m + 1) * 60 && b > m * 60));
  return <div className="strip" style={{ width: 150 }}>{cells.map((on, i) => <i key={i} className={(on ? "on" : "") + (i % 12 === 0 && i ? " q" : "")} />)}</div>;
}
