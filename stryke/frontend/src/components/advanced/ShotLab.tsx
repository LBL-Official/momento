// Tab 3 — Shot Lab: interactive shot analytics driven by the per-shot payload (coordinates, xSV, families, context).
import { useMemo, useState } from "react";
import { Scope } from "../../api";
import { Court, ZoneValue, ZONES, sequential, diverging, ZONE_NAME } from "../Court";
import { Info, Q } from "./FeatureInfo";
import { Bars, Heatmap, LineChart, fmt3, pct } from "./charts";
import { Insufficient, Section, Ctx, View } from "./AdvancedStats";

const ZONE6 = ["ra", "paint", "mid_short", "mid_long", "corner3", "atb3"];
const Z6_NAME: Record<string, string> = { ra: "Restricted area", paint: "Paint (non-RA)", mid_short: "Short mid", mid_long: "Long mid", corner3: "Corner 3", atb3: "Above-break 3" };

export function ShotLab({ d, pid, scope, ctx, view }: { d: any; pid: number; scope: Scope; ctx: Ctx; view: View }) {
  const [layer, setLayer] = useState<"shots" | "density" | "xsv" | "residual">("shots");
  const [sel, setSel] = useState<any>(null);
  const [zoneSel, setZoneSel] = useState<string | null>(null);
  const [fam, setFam] = useState<string>("");
  const shots: any[] = useMemo(() => (d.shots || []).filter((s: any) => s.x != null && (!fam || s.family === fam)), [d, fam]);
  const sdd = d.sdd; const sgp = d.sgp; const xs = d.xsv;
  const zoneAgg = useMemo(() => {
    const m: Record<string, { n: number; made: number; pts: number; x: number }> = {};
    for (const s of shots) { const z = s.zone; if (!z) continue; m[z] = m[z] || { n: 0, made: 0, pts: 0, x: 0 }; m[z].n++; m[z].made += s.made ? 1 : 0; m[z].pts += s.pts; m[z].x += s.xpts_quality ?? 0; }
    return m;
  }, [shots]);
  const zone11Agg = useMemo(() => {
    const m: Record<string, { n: number; made: number; pts: number; x: number }> = {};
    for (const s of shots) { const z = s.zone11; if (!z) continue; m[z] = m[z] || { n: 0, made: 0, pts: 0, x: 0 }; m[z].n++; m[z].made += s.made ? 1 : 0; m[z].pts += s.pts; m[z].x += s.xpts_quality ?? 0; }
    return m;
  }, [shots]);
  const total = shots.length || 1;
  const values: Partial<Record<string, ZoneValue>> = {};
  for (const z of ZONES) {
    const a = zone11Agg[z];
    if (!a) { values[z] = { fill: "var(--bg-2)", label: "—" }; continue; }
    if (layer === "xsv") values[z] = { fill: sequential(a.x / a.n, 0.85, 1.35), label: fmt3(a.x / a.n, 2), sub: `${a.n}` };
    else if (layer === "residual") values[z] = { fill: diverging((a.pts - a.x) / a.n, 0.3), label: ((a.pts - a.x) / a.n >= 0 ? "+" : "") + fmt3((a.pts - a.x) / a.n, 2), sub: `${a.n}` };
    else values[z] = { fill: sequential(a.n / total, 0, 0.25), label: pct(a.n / total, 0), sub: `${a.made}/${a.n}` };
  }
  const drift = d.sdd_drift;
  const famCounts = Object.entries(sdd.family_counts || {}).sort((a: any, b: any) => b[1] - a[1]);
  return (
    <>
      <div className="cols c2">
        <Section title={<Info id="sgp" n={sgp.n}>Shot chart</Info>} note={`${shots.length} located attempts${fam ? ` · family ${fam}` : ""} · click a shot or zone for its evidence`}
          right={<div className="seg">{(["shots", "density", "xsv", "residual"] as const).map((l) => <button key={l} className={layer === l ? "on" : ""} onClick={() => setLayer(l)}>{l === "xsv" ? "expected value" : l === "residual" ? "making residual" : l}</button>)}</div>}>
          {layer === "density" ? (sgp.unsupported ? <Insufficient reason={sgp.reason} /> : <Heatmap grid={sgp.grid.density} makes={sgp.grid.makes} />) : (
            <Court values={values} selected={zoneSel as any} onSelect={(z: any) => setZoneSel(z === zoneSel ? null : z)} showShots={layer === "shots"} shots={layer === "shots" ? shots.map((s) => ({ x: s.x, y: s.y, made: s.made, is3: s.is3, ref: s })) as any : undefined} onShotClick={(s: any) => setSel(s.ref || s)} />
          )}
          {sel && <div className="mini sel-note">Shot {sel.action_number} · {sel.date} · Q{sel.period} {Math.floor((sel.clock_s || 0) / 60)}:{String(Math.floor((sel.clock_s || 0) % 60)).padStart(2, "0")} · {sel.family} · {sel.is3 ? "3PA" : "2PA"} from {fmt3(sel.dist, 1)} ft ({ZONE_NAME[sel.zone11 as keyof typeof ZONE_NAME] || sel.zone}) · {sel.made ? `made (${sel.pts})` : "missed"} · P(make) quality {sel.xpts_quality != null ? pct(sel.xpts_quality / (sel.is3 ? 3 : 2)) : "—"} · conversion {pct(sel.p_conversion)} · origin {sel.origin?.replace(/_/g, " ")} · {sel.assisted ? "assisted (made-only label)" : ""} {sel.after_oreb ? "· after OREB" : ""} {sel.transition_proxy ? "· transition proxy" : ""} · stint age {sel.stint_age_s != null ? (sel.stint_age_s / 60).toFixed(1) + " min" : "—"} · margin {sel.margin_band} <span className="dim">provenance: game {sel.gid}, liveData/ESPN event {sel.action_number}; coordinates from the feed, zone from geometry</span></div>}
          {zoneSel && zone11Agg[zoneSel] && <div className="mini sel-note">{ZONE_NAME[zoneSel as keyof typeof ZONE_NAME]}: {zone11Agg[zoneSel].n} attempts ({pct(zone11Agg[zoneSel].n / total, 1)}) · FG {pct(zone11Agg[zoneSel].made / zone11Agg[zoneSel].n)} · actual {fmt3(zone11Agg[zoneSel].pts / zone11Agg[zoneSel].n, 2)} vs expected {fmt3(zone11Agg[zoneSel].x / zone11Agg[zoneSel].n, 2)} pts/FGA</div>}
          <div className="ctx"><label>Family <select value={fam} onChange={(e) => setFam(e.target.value)}><option value="">all</option>{famCounts.map(([f, n]: any) => <option key={f} value={f}>{f} ({n})</option>)}</select></label>
            <span className="mini">quality model: {xs.unsupported ? xs.reason : `n=${xs.quality_model?.n_train} · train log loss ${fmt3(xs.quality_model?.train_logloss, 4)} vs league surface ${fmt3(xs.quality_model?.league_surface_logloss, 4)} · bundle ${xs.bundle_id}`}</span></div>
        </Section>
        <div>
          <Section title={<Info id="sdd" n={sdd.n}>Shot-diet distribution</Info>} note="Dirichlet-smoothed (α = 0.5) zone and family shares">
            <Bars items={ZONE6.map((z) => ({ label: Z6_NAME[z], value: sdd.zone[z] }))} format={(v) => (v * 100).toFixed(1) + "%"} height={120} />
            <Bars items={Object.entries(sdd.family).filter(([, v]: any) => v > 0.005).map(([k, v]: any) => ({ label: k, value: v }))} format={(v) => (v * 100).toFixed(1) + "%"} height={120} />
            <div className="mini">2PA {pct(sdd.two_three.two)} · 3PA {pct(sdd.two_three.three)} · assisted share of makes {pct(sdd.assisted_share_of_makes)} <span className="dim">({sdd.assisted_label})</span> · putbacks {pct(sdd.putback_share)} · after OREB {pct(sdd.post_oreb_share)} · transition proxy {pct(sdd.transition_proxy_share)}</div>
          </Section>
          <Section title={<Info id="xsv" n={xs.n} model={xs.bundle_id}>Shot quality vs conversion</Info>} note={xs.unsupported ? xs.reason : "expected points per attempt by zone: quality spec (no shooter identity) · conversion spec · actual"}>
            {xs.unsupported ? <Insufficient reason={xs.reason} /> : (
              <table className="t"><thead><tr><th className="l">zone</th><th>n</th><th>xPTS quality</th><th>xPTS conversion</th><th>actual</th><th>FG%</th><th>residual</th></tr></thead>
                <tbody>{ZONE6.filter((z) => xs.by_zone[z]).map((z) => { const a = xs.by_zone[z]; return <tr key={z}><td className="l">{Z6_NAME[z]}</td><td>{a.n}</td><td>{fmt3(a.xpts_quality, 2)}</td><td>{fmt3(a.xpts_conversion, 2)}</td><td>{fmt3(a.actual, 2)}</td><td>{pct(a.fg_pct)}</td><td className={a.actual - a.xpts_quality >= 0 ? "pos" : "neg"}>{(a.actual - a.xpts_quality >= 0 ? "+" : "") + fmt3(a.actual - a.xpts_quality, 2)}</td></tr>; })}
                  <tr className="tot"><td className="l">all</td><td>{xs.n}</td><td>{fmt3(xs.xpts_per_fga_quality, 3)}</td><td>{fmt3(xs.xpts_per_fga_conversion, 3)}</td><td>{fmt3(xs.actual_pts_per_fga, 3)}</td><td>{pct(xs.fg_pct)}</td><td>{fmt3(d.csmr.per_fga, 3)} <span className="dim">(shrunk {fmt3(d.csmr.per_fga_shrunk, 3)})</span></td></tr></tbody></table>
            )}
          </Section>
        </div>
      </div>
      <div className="cols c2">
        <Section title={<Info id="sgp">Distance & angle preference</Info>} note={sgp.unsupported ? sgp.reason : `mean distance ${fmt3(sgp.mean_distance, 1)} ft · left/right index ${fmt3(sgp.left_right_index, 2)} (+ = left) · corner share of threes ${pct(sgp.corner_vs_wing)}`}>
          {sgp.unsupported ? <Insufficient reason={sgp.reason} /> : <>
            <LineChart series={[{ name: "attempt density by distance (ft)", pts: sgp.distance_density.map((p: any) => ({ x: p.d, y: p.f })) }]} xFormat={(x) => x.toFixed(0)} yFormat={(y) => y.toFixed(3)} height={130} />
            <LineChart series={[{ name: "attempt density by angle (°, 0 = straight on)", pts: sgp.angle_density.map((p: any) => ({ x: p.a, y: p.f })) }]} xFormat={(x) => x.toFixed(0)} yFormat={(y) => y.toFixed(3)} height={130} />
          </>}
        </Section>
        <Section title={<Info id="sdd_drift">Shot-diet drift</Info>} note="JSD / ln 2 between recent and earlier games · permutation p-value (game labels shuffled)">
          {drift.unsupported ? <Insufficient reason={drift.reason} /> : (
            <table className="t"><thead><tr><th className="l">window</th><th>n recent / base</th><th>zones</th><th>families</th><th>2 vs 3</th><th>distance</th><th>largest shift</th></tr></thead>
              <tbody>{drift.windows.map((w: any) => <tr key={w.window}><td className="l">last {w.window}</td><td>{w.n_recent} / {w.n_base}</td>{["zone", "family", "two_three", "distance_band"].map((k) => <td key={k}>{fmt3(w.components[k].jsd_norm, 3)} <span className="dim">p {fmt3(w.components[k].p_perm, 2)}</span></td>)}<td className="l">{w.components.zone.largest_shift}: {pct(w.components.zone.recent[w.components.zone.largest_shift])} vs {pct(w.components.zone.base[w.components.zone.largest_shift])}</td></tr>)}</tbody></table>
          )}
          {drift.lineup_conditioned && <div className="mini">lineup-conditioned (teammate {drift.lineup_conditioned.teammate}): JSD/ln2 {fmt3(drift.lineup_conditioned.jsd_norm, 3)} on {drift.lineup_conditioned.n_on} vs {drift.lineup_conditioned.n_off} attempts</div>}
        </Section>
      </div>
      <Section title={<Info id="sss" n={d.sss.n}>Shot selection surplus</Info>} note={d.sss.unsupported ? d.sss.reason : `${fmt3(d.sss.surplus_per_fga, 3)} xPTS per attempt vs league attempts in the same context strata (origin × half × margin); 90% [${fmt3(d.sss.boot_lo)}, ${fmt3(d.sss.boot_hi)}] · ${d.sss.note}`}>
        {d.sss.unsupported ? <Insufficient reason={d.sss.reason} /> : <Bars items={ZONE6.map((z) => ({ label: Z6_NAME[z], value: d.sss.by_zone[z]?.delta_pp / 100 }))} format={(v) => (v >= 0 ? "+" : "") + (v * 100).toFixed(1) + " pp"} height={120} />}
      </Section>
    </>
  );
}
