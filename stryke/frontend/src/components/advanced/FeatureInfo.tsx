// Info icon + popover driven by the central feature registry (/api/features/definitions) — the same source used by
// the backend and the documentation. Nothing here hard-codes a definition.
import { useEffect, useState } from "react";
import { getJson } from "../../api";

export type FeatureDef = { id: string; n?: number; family: string; name: string; abbr: string; provenance: string; definition: string; equation: string; numerator: string; denominator: string; unit: string;
  contexts?: string[]; representations?: string[]; limitations: string; impl: string; version: string; status?: string; sources?: string[]; historical_from?: string };
let defs: Record<string, FeatureDef> | null = null; let loading: Promise<void> | null = null; const subs = new Set<() => void>();
export function loadDefs(): Promise<void> {
  if (defs) return Promise.resolve();
  if (!loading) loading = getJson<{ features: FeatureDef[]; families: Record<string, string> }>("/api/features/definitions").then((d) => { defs = Object.fromEntries(d.features.map((f) => [f.id, f])); (window as any).__featFamilies = d.families; subs.forEach((f) => f()); });
  return loading;
}
export function useDefs() {
  const [, force] = useState(0);
  useEffect(() => { const f = () => force((x) => x + 1); subs.add(f); loadDefs(); return () => { subs.delete(f); }; }, []);
  return defs;
}

export function Info({ id, n, unc, model, hist, children }: { id: string; n?: number | string | null; unc?: string | null; model?: string | null; hist?: string | null; children?: React.ReactNode }) {
  const d = useDefs(); const [open, setOpen] = useState(false);
  const f = d?.[id];
  return (
    <span className="finfo">
      {children}
      <button className="info-btn" aria-label={`definition of ${f?.name || id}`} onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}>i</button>
      {open && f && (
        <div className="info-pop" onClick={(e) => e.stopPropagation()}>
          <div className="info-h"><b>{f.name}</b> <span className="dim">({f.abbr})</span><span className="grow" /><span className={"tag " + (f.provenance === "observed" ? "official" : f.provenance === "reconstructed" ? "expected" : "projected")}>{f.provenance}</span><button className="btn sm" onClick={() => setOpen(false)}>×</button></div>
          <p>{f.definition}</p>
          <dl>
            <dt>Equation</dt><dd className="mono">{f.equation}</dd>
            <dt>Numerator</dt><dd>{f.numerator}</dd>
            <dt>Denominator</dt><dd>{f.denominator}</dd>
            <dt>Unit</dt><dd>{f.unit}</dd>
            {f.contexts && <><dt>Contexts</dt><dd>{f.contexts.join(" · ")}</dd></>}
            <dt>Sources</dt><dd>{(f.sources || []).join(", ")}</dd>
            {n != null && <><dt>Sample</dt><dd>{String(n)}</dd></>}
            {unc && <><dt>Uncertainty</dt><dd>{unc}</dd></>}
            <dt>Limitations</dt><dd>{f.limitations}</dd>
            {model && <><dt>Model</dt><dd className="mono">{model}</dd></>}
            <dt>Historical availability</dt><dd>{hist || f.historical_from}</dd>
            <dt>Implementation</dt><dd className="mono">{f.impl} · {f.version}</dd>
          </dl>
          <a href={`#/settings/methodology/${id}`} className="small">full methodology entry →</a>
        </div>
      )}
    </span>
  );
}

export function Q({ q }: { q?: string | null }) {
  if (!q) return null;
  return <span className={"sample " + (q === "high" ? "high" : q === "moderate" ? "mid" : "low")}><i />{q}</span>;
}
