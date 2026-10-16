// Half court in feet: basket at (0,0) drawn at the TOP (as on the NBA 2K hot-zone map), y increases toward half court (down the
// screen), x < 0 = shooter's left (the feed's "left").
// The 11 regions are the documented STRYKE geometry (same rules as backend zone11()).
import { useMemo, useState } from "react";

export const ZONES = ["ra", "paint_l", "paint_r", "mid_short", "mid_l", "mid_r", "mid_long", "corner3_l", "corner3_r", "wing3_l", "wing3_r", "atb3_c"] as const;
export type ZoneId = (typeof ZONES)[number];
const BASE = -5.25, HALF = 41.75, ARC = 23.75, CORNER_X = 22, PAINT_X = 8, PAINT_Y = 13.75, RA = 4, MID = 16, WING = 27, SIDE = 30;
const CORNER_Y = Math.sqrt(ARC * ARC - CORNER_X * CORNER_X); // 8.95
const rad = (d: number) => (d * Math.PI) / 180;
const pt = (r: number, th: number) => [r * Math.sin(th), r * Math.cos(th)] as [number, number];
const rBase = (th: number) => (Math.cos(th) < -1e-9 ? BASE / Math.cos(th) : Infinity);
const rPaint = (th: number) => { const c = Math.cos(th), s = Math.abs(Math.sin(th)); const rx = s > 1e-9 ? PAINT_X / s : Infinity; const ry = c > 1e-9 ? PAINT_Y / c : Infinity; return Math.min(rx, ry); };
const rThree = (th: number) => { const s = Math.abs(Math.sin(th)); return s * ARC <= CORNER_X ? ARC : CORNER_X / s; };

function ring(rIn: (t: number) => number, rOut: (t: number) => number, a: number, b: number, n = 48): string {
  const inner: [number, number][] = [], outer: [number, number][] = [];
  for (let i = 0; i <= n; i++) {
    const th = a + ((b - a) * i) / n;
    const ri = rIn(th), ro = Math.min(rOut(th), rBase(th));
    if (ri < ro) { inner.push(pt(ri, th)); outer.push(pt(ro, th)); }
  }
  const pts = [...inner, ...outer.reverse()];
  return pts.length ? "M" + pts.map((p) => p.map((v) => v.toFixed(2)).join(",")).join("L") + "Z" : "";
}
function poly(pts: [number, number][]) { return "M" + pts.map((p) => p.map((v) => v.toFixed(2)).join(",")).join("L") + "Z"; }

export const ZONE_PATHS: Record<ZoneId, string> = {
  ra: ring(() => 0, () => RA, rad(-180), rad(180), 72),
  paint_l: ring(() => RA, rPaint, rad(-180), 0, 90),
  paint_r: ring(() => RA, rPaint, 0, rad(180), 90),
  mid_short: ring(rPaint, () => MID, rad(-124), rad(124), 120),
  mid_l: ring(() => MID, rThree, rad(-110), rad(-SIDE), 60),
  mid_long: ring(() => MID, rThree, rad(-SIDE), rad(SIDE), 40),
  mid_r: ring(() => MID, rThree, rad(SIDE), rad(110), 60),
  corner3_l: poly([[-25, BASE], [-CORNER_X, BASE], [-CORNER_X, CORNER_Y], [-25, CORNER_Y]]),
  corner3_r: poly([[25, BASE], [CORNER_X, BASE], [CORNER_X, CORNER_Y], [25, CORNER_Y]]),
  wing3_l: (() => { const arc: [number, number][] = []; const a0 = -Math.asin(CORNER_X / ARC), a1 = rad(-WING); for (let i = 0; i <= 30; i++) arc.push(pt(ARC, a0 + ((a1 - a0) * i) / 30)); return poly([[-25, CORNER_Y], ...arc, [-Math.tan(rad(WING)) * HALF, HALF], [-25, HALF]]); })(),
  wing3_r: (() => { const arc: [number, number][] = []; const a0 = rad(WING), a1 = Math.asin(CORNER_X / ARC); for (let i = 0; i <= 30; i++) arc.push(pt(ARC, a0 + ((a1 - a0) * i) / 30)); return poly([[Math.tan(rad(WING)) * HALF, HALF], ...arc, [25, CORNER_Y], [25, HALF]]); })(),
  atb3_c: (() => { const arc: [number, number][] = []; for (let i = 0; i <= 40; i++) arc.push(pt(ARC, rad(-WING) + (rad(2 * WING) * i) / 40)); return poly([[-Math.tan(rad(WING)) * HALF, HALF], ...arc, [Math.tan(rad(WING)) * HALF, HALF]]); })(),
};
export const ZONE_LABELS: Record<ZoneId, [number, number]> = {
  ra: [0, 1.4], paint_l: [-5.2, 8.5], paint_r: [5.2, 8.5], mid_short: [0, 15.6], mid_l: [-13.5, 14], mid_r: [13.5, 14], mid_long: [0, 20.5],
  corner3_l: [-23.5, 1.8], corner3_r: [23.5, 1.8], wing3_l: [-17, 27], wing3_r: [17, 27], atb3_c: [0, 30],
};
export const ZONE_NAME: Record<ZoneId, string> = { ra: "Restricted area", paint_l: "Left paint", paint_r: "Right paint", mid_short: "Short midrange", mid_l: "Left midrange", mid_r: "Right midrange", mid_long: "Long midrange", corner3_l: "Left corner 3", corner3_r: "Right corner 3", wing3_l: "Left wing 3", wing3_r: "Right wing 3", atb3_c: "Above the break 3" };

export const RATING_COLOR: Record<string, string> = { COLD: "#3b6fd6", NEUTRAL: "#4a4a4a", HOT: "#d63b3b", LETHAL: "#8b4fd6", INSUFFICIENT: "#2a2a2a" };

export type ZoneValue = { fill: string; label: string; sub?: string; pattern?: boolean };

export function Court({ values, selected, onSelect, shots, onShotHover, onShotClick, showShots, children }: {
  values: Partial<Record<ZoneId, ZoneValue>>; selected: ZoneId | null; onSelect: (z: ZoneId | null) => void;
  shots?: { x: number | null; y: number | null; made: boolean; i: number }[]; showShots?: boolean;
  onShotHover?: (i: number | null, e?: React.MouseEvent) => void; onShotClick?: (i: number) => void; children?: React.ReactNode;
}) {
  const courtLines = useMemo(() => {
    const arcPts: string[] = [];
    const a0 = -Math.asin(CORNER_X / ARC), a1 = -a0;
    for (let i = 0; i <= 60; i++) { const [x, y] = pt(ARC, a0 + ((a1 - a0) * i) / 60); arcPts.push(`${x.toFixed(2)},${y.toFixed(2)}`); }
    const ftArc: string[] = [];
    for (let i = 0; i <= 30; i++) { const th = rad(-90) + (rad(180) * i) / 30; ftArc.push(`${(6 * Math.sin(th)).toFixed(2)},${(PAINT_Y + 6 * Math.cos(th)).toFixed(2)}`); }
    const raArc: string[] = [];
    for (let i = 0; i <= 30; i++) { const th = rad(-90) + (rad(180) * i) / 30; raArc.push(`${(RA * Math.sin(th)).toFixed(2)},${(RA * Math.cos(th)).toFixed(2)}`); }
    return { three: `M-${CORNER_X},${BASE}L-${CORNER_X},${CORNER_Y.toFixed(2)}L${arcPts.join("L")}L${CORNER_X},${BASE}`, ft: "M" + ftArc.join("L"), ra: "M" + raArc.join("L") };
  }, []);
  return (
    <svg className="court" viewBox={`-25 ${BASE} 50 ${HALF - BASE}`} preserveAspectRatio="xMidYMid meet">
      <g>
        <defs>
          <pattern id="insuf" width="1" height="1" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="0.5" height="1" fill="#2c2c2c" /><rect x="0.5" width="0.5" height="1" fill="#1e1e1e" /></pattern>
        </defs>
        {ZONES.map((z) => {
          const v = values[z];
          return <path key={z} d={ZONE_PATHS[z]} className={"zone" + (selected === z ? " on" : "")} fill={v?.pattern ? "url(#insuf)" : v?.fill || "#262626"}
            onClick={() => onSelect(selected === z ? null : z)}><title>{ZONE_NAME[z]}{v ? `: ${v.label}` : ""}</title></path>;
        })}
        <g className="lines">
          <rect x="-25" y={BASE} width="50" height={HALF - BASE} />
          <path d={courtLines.three} />
          <rect x={-PAINT_X} y={BASE} width={PAINT_X * 2} height={PAINT_Y - BASE} />
          <rect x="-6" y={BASE} width="12" height={PAINT_Y - BASE} />
          <path d={courtLines.ft} />
          <path d={courtLines.ra} />
          <line x1="-3" y1="-4" x2="3" y2="-4" />
          <circle cx="0" cy="0" r="0.75" />
          <circle cx="0" cy={HALF} r="6" />
        </g>
        {showShots && shots?.map((s) => s.x != null && s.y != null ? (
          <circle key={s.i} cx={s.x} cy={s.y} r={0.55} className={"shot " + (s.made ? "make" : "miss")} onMouseEnter={(e) => onShotHover?.(s.i, e)} onMouseLeave={() => onShotHover?.(null)} onClick={(e) => { e.stopPropagation(); onShotClick?.(s.i); }} />
        ) : null)}
        {ZONES.map((z) => {
          const v = values[z];
          const [x, y] = ZONE_LABELS[z];
          return (
            <g key={"l" + z} transform={`translate(${x},${y})`}>
              <text className="zlab" y="0">{v?.label ?? ""}</text>
              {v?.sub && <text className="zlab sub" y="1.5">{v.sub}</text>}
            </g>
          );
        })}
        {children}
      </g>
    </svg>
  );
}

export function sequential(v: number | null | undefined, lo: number, hi: number, warm = true): string {
  if (v == null || Number.isNaN(v)) return "#262626";
  const t = Math.max(0, Math.min(1, (v - lo) / (hi - lo)));
  // charcoal -> team-neutral warm (amber/red) or cool
  const a = warm ? [60, 60, 60] : [60, 60, 60];
  const b = warm ? [214, 90, 59] : [59, 111, 214];
  const c = a.map((x, i) => Math.round(x + (b[i] - x) * t));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
export function diverging(v: number | null | undefined, span: number): string {
  if (v == null || Number.isNaN(v)) return "#262626";
  const t = Math.max(-1, Math.min(1, v / span));
  const base = [60, 60, 60];
  const target = t >= 0 ? [214, 59, 59] : [59, 111, 214];
  const k = Math.abs(t);
  const c = base.map((x, i) => Math.round(x + (target[i] - x) * k));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
