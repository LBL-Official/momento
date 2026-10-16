// A statistic abbreviation with a hover definition pulled from the methodology registry, linking to its entry.
import { useEffect, useState } from "react";
import { getJson, MetricDoc } from "../api";

let docs: Record<string, MetricDoc> | null = null;
let loading: Promise<void> | null = null;
const subs = new Set<() => void>();
export function loadDocs(): Promise<void> {
  if (docs) return Promise.resolve();
  if (!loading) loading = getJson<{ metrics: MetricDoc[] }>("/api/methodology").then((m) => { docs = Object.fromEntries(m.metrics.map((x) => [x.id, x])); subs.forEach((f) => f()); });
  return loading;
}
export function useDocs() {
  const [, force] = useState(0);
  useEffect(() => { const f = () => force((x) => x + 1); subs.add(f); loadDocs(); return () => { subs.delete(f); }; }, []);
  return docs;
}

export function Abbr({ id, label, className }: { id: string; label?: string; className?: string }) {
  const d = useDocs();
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const doc = d?.[id];
  const text = label ?? doc?.abbr ?? id.toUpperCase();
  return (
    <>
      <a href={`#/settings/methodology/${id}`} className={"abbr " + (className || "")} onMouseEnter={(e) => setPos({ x: e.clientX, y: e.clientY })}
        onMouseMove={(e) => setPos({ x: e.clientX, y: e.clientY })} onMouseLeave={() => setPos(null)} onClick={(e) => e.stopPropagation()}>{text}</a>
      {pos && doc && (
        <div className="tooltip" style={{ left: Math.min(pos.x + 12, window.innerWidth - 340), top: pos.y + 14 }}>
          <b>{doc.name}</b> <span className="dim">({doc.abbr})</span><br />{doc.short}<br /><span className="mono dim">{doc.formula.length > 110 ? doc.formula.slice(0, 110) + "…" : doc.formula}</span>
          <br /><span className="dim">click for the full definition</span>
        </div>
      )}
    </>
  );
}
