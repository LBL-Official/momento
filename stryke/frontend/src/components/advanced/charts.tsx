// Lightweight SVG chart primitives for the Advanced Stats research interface (no chart library; theme tokens only).
import { useState } from "react";

export const SERIES = ["#e8e8e8", "#8ab4f8", "#f28b82", "#fdd663", "#81c995", "#c58af9", "#78d9ec", "#ff8bcb"];
export const fmt3 = (v: number | null | undefined, d = 3) => (v == null || Number.isNaN(v) ? "—" : v.toFixed(d));
export const pct = (v: number | null | undefined, d = 1) => (v == null || Number.isNaN(v) ? "—" : (v * 100).toFixed(d) + "%");

export type Pt = { x: number; y: number | null; lo?: number | null; hi?: number | null };
export type Series = { name: string; pts: Pt[]; color?: string; dashed?: boolean; band?: boolean; dots?: boolean };

function scale(dom: [number, number], range: [number, number]) {
  const [d0, d1] = dom; const [r0, r1] = range; const span = d1 - d0 || 1;
  return (v: number) => r0 + ((v - d0) / span) * (r1 - r0);
}

export function LineChart({ series, height = 180, width = 560, yLabel, xLabel, yDomain, xFormat, yFormat, refY, markers }: {
  series: Series[]; height?: number; width?: number; yLabel?: string; xLabel?: string; yDomain?: [number, number]; xFormat?: (x: number) => string; yFormat?: (y: number) => string; refY?: { y: number; label: string } | null;
  markers?: { x: number; label: string }[];
}) {
  const [hover, setHover] = useState<{ x: number; y: number; text: string } | null>(null);
  const pad = { l: 46, r: 12, t: 10, b: 26 };
  const all = series.flatMap((s) => s.pts.filter((p) => p.y != null));
  if (!all.length) return <div className="mini dim">no data</div>;
  const xs = all.map((p) => p.x); const ys = all.flatMap((p) => [p.y as number, p.lo ?? (p.y as number), p.hi ?? (p.y as number)]).concat(refY ? [refY.y] : []);
  const xd: [number, number] = [Math.min(...xs), Math.max(...xs)]; const yd: [number, number] = yDomain || [Math.min(...ys), Math.max(...ys)];
  if (yd[0] === yd[1]) { yd[0] -= 0.5; yd[1] += 0.5; }
  const sx = scale(xd, [pad.l, width - pad.r]); const sy = scale(yd, [height - pad.b, pad.t]);
  const ticksY = 4; const ticksX = 5;
  return (
    <div className="chart" style={{ position: "relative" }}>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" style={{ display: "block" }} onMouseLeave={() => setHover(null)}>
        {Array.from({ length: ticksY + 1 }, (_, i) => { const v = yd[0] + ((yd[1] - yd[0]) * i) / ticksY; return <g key={i}><line x1={pad.l} x2={width - pad.r} y1={sy(v)} y2={sy(v)} stroke="var(--line)" /><text x={pad.l - 6} y={sy(v) + 3} fontSize="9" textAnchor="end" fill="var(--fg-3)">{yFormat ? yFormat(v) : v.toFixed(2)}</text></g>; })}
        {Array.from({ length: ticksX + 1 }, (_, i) => { const v = xd[0] + ((xd[1] - xd[0]) * i) / ticksX; return <text key={i} x={sx(v)} y={height - 8} fontSize="9" textAnchor="middle" fill="var(--fg-3)">{xFormat ? xFormat(v) : v.toFixed(1)}</text>; })}
        {refY && <g><line x1={pad.l} x2={width - pad.r} y1={sy(refY.y)} y2={sy(refY.y)} stroke="var(--fg-3)" strokeDasharray="3 3" /><text x={width - pad.r} y={sy(refY.y) - 3} fontSize="9" textAnchor="end" fill="var(--fg-3)">{refY.label}</text></g>}
        {markers?.map((m, i) => <g key={i}><line x1={sx(m.x)} x2={sx(m.x)} y1={pad.t} y2={height - pad.b} stroke="#f28b82" strokeDasharray="2 3" /><text x={sx(m.x) + 3} y={pad.t + 9} fontSize="9" fill="#f28b82">{m.label}</text></g>)}
        {series.map((s, si) => {
          const color = s.color || SERIES[si % SERIES.length];
          const pts = s.pts.filter((p) => p.y != null);
          const d = pts.map((p, i) => `${i ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.y as number).toFixed(1)}`).join(" ");
          const band = s.band && pts.every((p) => p.lo != null && p.hi != null) ? pts.map((p, i) => `${i ? "L" : "M"}${sx(p.x).toFixed(1)},${sy(p.hi as number).toFixed(1)}`).join(" ") + " " + [...pts].reverse().map((p) => `L${sx(p.x).toFixed(1)},${sy(p.lo as number).toFixed(1)}`).join(" ") + " Z" : null;
          return (
            <g key={s.name}>
              {band && <path d={band} fill={color} opacity={0.12} />}
              {!s.dots && <path d={d} fill="none" stroke={color} strokeWidth={1.5} strokeDasharray={s.dashed ? "4 3" : undefined} />}
              {(s.dots || pts.length <= 60) && pts.map((p, i) => <circle key={i} cx={sx(p.x)} cy={sy(p.y as number)} r={2.2} fill={color} onMouseEnter={() => setHover({ x: sx(p.x), y: sy(p.y as number), text: `${s.name}: ${yFormat ? yFormat(p.y as number) : (p.y as number).toFixed(3)} @ ${xFormat ? xFormat(p.x) : p.x}${p.lo != null ? ` [${fmt3(p.lo)}, ${fmt3(p.hi)}]` : ""}` })} />)}
            </g>
          );
        })}
        {yLabel && <text x={10} y={pad.t + 8} fontSize="9" fill="var(--fg-3)">{yLabel}</text>}
        {xLabel && <text x={width - pad.r} y={height - 16} fontSize="9" textAnchor="end" fill="var(--fg-3)">{xLabel}</text>}
      </svg>
      {hover && <div className="tooltip" style={{ left: Math.min(hover.x + 10, width - 200), top: hover.y - 30, position: "absolute" }}>{hover.text}</div>}
      <div className="legend">{series.map((s, i) => <span key={s.name}><i style={{ background: s.color || SERIES[i % SERIES.length] }} />{s.name}</span>)}</div>
    </div>
  );
}

export function Bars({ items, height = 150, width = 560, format, color, refs, horizontal }: { items: { label: string; value: number | null; lo?: number | null; hi?: number | null; sub?: string; color?: string }[]; height?: number; width?: number; format?: (v: number) => string; color?: string; refs?: { value: number; label: string }[]; horizontal?: boolean }) {
  const vals = items.flatMap((i) => [i.value ?? 0, i.lo ?? i.value ?? 0, i.hi ?? i.value ?? 0]).concat((refs || []).map((r) => r.value));
  const lo = Math.min(0, ...vals); const hi = Math.max(0, ...vals) || 1;
  if (horizontal) {
    const rowH = 18; const h = items.length * rowH + 10; const lw = 150;
    const s = scale([lo, hi], [lw, width - 60]);
    return (
      <svg viewBox={`0 0 ${width} ${h}`} width="100%" style={{ display: "block" }}>
        {items.map((it, i) => { const y = 4 + i * rowH; const v = it.value ?? 0; return (
          <g key={i}>
            <text x={lw - 6} y={y + 12} fontSize="10" textAnchor="end" fill="var(--fg-2)">{it.label}</text>
            <rect x={Math.min(s(0), s(v))} y={y + 3} width={Math.abs(s(v) - s(0))} height={rowH - 7} fill={it.color || color || "var(--fg-2)"} opacity={0.85} />
            {it.lo != null && it.hi != null && <line x1={s(it.lo)} x2={s(it.hi)} y1={y + rowH / 2 - 0.5} y2={y + rowH / 2 - 0.5} stroke="var(--fg)" strokeWidth={1.2} />}
            <text x={width - 56} y={y + 12} fontSize="10" fill="var(--fg)" className="num">{it.value == null ? "—" : format ? format(it.value) : it.value.toFixed(3)}</text>
          </g>); })}
        {refs?.map((r, i) => <g key={i}><line x1={s(r.value)} x2={s(r.value)} y1={0} y2={h} stroke="var(--fg-3)" strokeDasharray="3 3" /><text x={s(r.value) + 3} y={h - 2} fontSize="9" fill="var(--fg-3)">{r.label}</text></g>)}
        <line x1={s(0)} x2={s(0)} y1={0} y2={h} stroke="var(--line-strong)" />
      </svg>
    );
  }
  const pad = { l: 36, r: 8, t: 8, b: 30 }; const bw = (width - pad.l - pad.r) / Math.max(1, items.length);
  const sy = scale([lo, hi], [height - pad.b, pad.t]);
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" style={{ display: "block" }}>
      <line x1={pad.l} x2={width - pad.r} y1={sy(0)} y2={sy(0)} stroke="var(--line-strong)" />
      {items.map((it, i) => { const x = pad.l + i * bw; const v = it.value ?? 0; return (
        <g key={i}>
          <rect x={x + bw * 0.15} y={Math.min(sy(0), sy(v))} width={bw * 0.7} height={Math.abs(sy(v) - sy(0))} fill={it.color || color || "var(--fg-2)"} opacity={0.85} />
          {it.lo != null && it.hi != null && <line x1={x + bw / 2} x2={x + bw / 2} y1={sy(it.lo)} y2={sy(it.hi)} stroke="var(--fg)" strokeWidth={1.2} />}
          <text x={x + bw / 2} y={height - 18} fontSize="9" textAnchor="middle" fill="var(--fg-3)">{it.label.length > 10 ? it.label.slice(0, 10) + "…" : it.label}</text>
          <text x={x + bw / 2} y={height - 7} fontSize="9" textAnchor="middle" fill="var(--fg-2)" className="num">{it.value == null ? "—" : format ? format(it.value) : it.value.toFixed(2)}</text>
        </g>); })}
      {refs?.map((r, i) => <g key={i}><line x1={pad.l} x2={width - pad.r} y1={sy(r.value)} y2={sy(r.value)} stroke="var(--fg-3)" strokeDasharray="3 3" /><text x={width - pad.r} y={sy(r.value) - 3} fontSize="9" textAnchor="end" fill="var(--fg-3)">{r.label}</text></g>)}
    </svg>
  );
}

export function Heatmap({ grid, cell = 10, width = 320, height = 224, makes, onCell, colorScale = "warm" }: { grid: number[][]; cell?: number; width?: number; height?: number; makes?: number[][]; onCell?: (ix: number, iy: number) => void; colorScale?: "warm" | "diverging" }) {
  const ny = grid.length; const nx = grid[0]?.length || 0;
  if (!nx) return <div className="mini dim">no data</div>;
  const flat = grid.flat(); const mx = Math.max(...flat.map(Math.abs)) || 1;
  const cw = width / nx; const ch = height / ny;
  const col = (v: number) => {
    if (colorScale === "diverging") { const t = Math.max(-1, Math.min(1, v / mx)); return t >= 0 ? `rgba(242,139,130,${0.15 + 0.85 * t})` : `rgba(138,180,248,${0.15 - 0.85 * t})`; }
    const t = Math.pow(v / mx, 0.5); return `rgba(253,214,99,${t})`;
  };
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" style={{ display: "block", background: "var(--bg-1)" }}>
      {grid.map((row, iy) => row.map((v, ix) => (v !== 0 || colorScale === "diverging") && v != null ? <rect key={`${ix}-${iy}`} x={ix * cw} y={height - (iy + 1) * ch} width={cw} height={ch} fill={col(v)} onClick={() => onCell?.(ix, iy)} /> : null))}
      {/* court landmarks: basket at (25 ft, 0) => x = nx/2 cells, y row 0 at bottom */}
      <circle cx={width / 2} cy={height - 0.52 * ch} r={cw * 0.75} fill="none" stroke="var(--fg-3)" strokeWidth={1} />
      <path d={`M ${width / 2 - 22 * cw} ${height} L ${width / 2 - 22 * cw} ${height - 14 * ch} A ${23.75 * cw} ${23.75 * ch} 0 0 1 ${width / 2 + 22 * cw} ${height - 14 * ch} L ${width / 2 + 22 * cw} ${height}`} fill="none" stroke="var(--fg-3)" strokeWidth={1} />
      <rect x={width / 2 - 8 * cw} y={height - 19 * ch} width={16 * cw} height={19 * ch} fill="none" stroke="var(--fg-3)" strokeWidth={0.8} />
    </svg>
  );
}

export function Matrix({ rows, cols, values, format, colorScale = "diverging", onCell, rowLabel }: { rows: string[]; cols: string[]; values: (number | null)[][]; format?: (v: number) => string; colorScale?: "diverging" | "warm"; onCell?: (r: number, c: number) => void; rowLabel?: string }) {
  const flat = values.flat().filter((v): v is number => v != null); const mx = Math.max(...flat.map(Math.abs)) || 1;
  const col = (v: number | null) => v == null ? "transparent" : colorScale === "diverging" ? (v >= 0 ? `rgba(242,139,130,${0.1 + 0.8 * Math.min(1, v / mx)})` : `rgba(138,180,248,${0.1 - 0.8 * Math.max(-1, v / mx)})`) : `rgba(253,214,99,${0.1 + 0.8 * Math.min(1, v / mx)})`;
  return (
    <table className="t matrix"><thead><tr><th className="l">{rowLabel || ""}</th>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={r}><td className="l">{r}</td>{cols.map((c, j) => <td key={c} style={{ background: col(values[i]?.[j] ?? null), cursor: onCell ? "pointer" : undefined }} onClick={() => onCell?.(i, j)}>{values[i]?.[j] == null ? "—" : format ? format(values[i][j] as number) : (values[i][j] as number).toFixed(2)}</td>)}</tr>)}</tbody></table>
  );
}

export function Dots({ items, width = 560, format, refValue, refLabel }: { items: { label: string; value: number | null; lo?: number | null; hi?: number | null; n?: number }[]; width?: number; format?: (v: number) => string; refValue?: number | null; refLabel?: string }) {
  const vals = items.flatMap((i) => [i.value ?? 0, i.lo ?? i.value ?? 0, i.hi ?? i.value ?? 0]).concat(refValue != null ? [refValue] : []);
  const lo = Math.min(...vals); const hi = Math.max(...vals); const s = scale([lo === hi ? lo - 1 : lo, lo === hi ? hi + 1 : hi], [170, width - 70]);
  const rowH = 20; const h = items.length * rowH + 14;
  return (
    <svg viewBox={`0 0 ${width} ${h}`} width="100%" style={{ display: "block" }}>
      {refValue != null && <g><line x1={s(refValue)} x2={s(refValue)} y1={0} y2={h - 10} stroke="var(--fg-3)" strokeDasharray="3 3" /><text x={s(refValue) + 3} y={h - 2} fontSize="9" fill="var(--fg-3)">{refLabel || "reference"}</text></g>}
      {items.map((it, i) => { const y = 6 + i * rowH + rowH / 2; return (
        <g key={i}>
          <text x={164} y={y + 3} fontSize="10" textAnchor="end" fill="var(--fg-2)">{it.label}</text>
          {it.lo != null && it.hi != null && <line x1={s(it.lo)} x2={s(it.hi)} y1={y} y2={y} stroke="var(--fg-3)" strokeWidth={2} />}
          {it.value != null && <circle cx={s(it.value)} cy={y} r={3.5} fill="var(--fg)" />}
          <text x={width - 64} y={y + 3} fontSize="10" fill="var(--fg)" className="num">{it.value == null ? "—" : format ? format(it.value) : it.value.toFixed(3)}{it.n != null ? <tspan fill="var(--fg-3)"> n={it.n}</tspan> : null}</text>
        </g>); })}
    </svg>
  );
}

export function Network({ center, nodes, width = 520, height = 300 }: { center: string; nodes: { label: string; value: number; weight: number; lo?: number | null; hi?: number | null }[]; width?: number; height?: number }) {
  if (!nodes.length) return <div className="mini dim">no teammates with enough on/off exposure</div>;
  const cx = width / 2; const cy = height / 2; const R = Math.min(width, height) / 2 - 40;
  const mw = Math.max(...nodes.map((n) => n.weight)); const mv = Math.max(...nodes.map((n) => Math.abs(n.value))) || 1;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" style={{ display: "block" }}>
      {nodes.map((n, i) => { const a = (2 * Math.PI * i) / nodes.length - Math.PI / 2; const x = cx + R * Math.cos(a); const y = cy + R * Math.sin(a); const t = n.value / mv;
        const color = t >= 0 ? `rgba(242,139,130,${0.3 + 0.7 * Math.abs(t)})` : `rgba(138,180,248,${0.3 + 0.7 * Math.abs(t)})`;
        return (<g key={n.label}>
          <line x1={cx} y1={cy} x2={x} y2={y} stroke={color} strokeWidth={1 + 5 * (n.weight / mw)} />
          <circle cx={x} cy={y} r={14} fill="var(--bg-2)" stroke={color} strokeWidth={2} />
          <text x={x} y={y - 18} fontSize="9.5" textAnchor="middle" fill="var(--fg)">{n.label}</text>
          <text x={x} y={y + 3.5} fontSize="9" textAnchor="middle" fill="var(--fg)" className="num">{(n.value >= 0 ? "+" : "") + n.value.toFixed(1)}</text>
          {n.lo != null && n.hi != null && <text x={x} y={y + 30} fontSize="8" textAnchor="middle" fill="var(--fg-3)">[{n.lo.toFixed(1)}, {n.hi.toFixed(1)}]</text>}
        </g>); })}
      <circle cx={cx} cy={cy} r={22} fill="var(--bg-3)" stroke="var(--fg)" />
      <text x={cx} y={cy + 3.5} fontSize="10" textAnchor="middle" fill="var(--fg)">{center}</text>
    </svg>
  );
}

export function Spark({ values, width = 90, height = 22, color = "var(--fg-2)" }: { values: (number | null)[]; width?: number; height?: number; color?: string }) {
  const v = values.filter((x): x is number => x != null);
  if (v.length < 2) return <span className="dim">—</span>;
  const lo = Math.min(...v); const hi = Math.max(...v) || lo + 1;
  const pts = values.map((y, i) => y == null ? null : `${(i / (values.length - 1)) * width},${height - ((y - lo) / (hi - lo || 1)) * (height - 2) - 1}`).filter(Boolean);
  return <svg width={width} height={height} style={{ verticalAlign: "middle" }}><polyline points={pts.join(" ")} fill="none" stroke={color} strokeWidth={1.2} /></svg>;
}
