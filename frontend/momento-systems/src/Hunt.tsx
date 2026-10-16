import { useEffect, useMemo, useState } from "react";
import { fetchHuntCatalog, postHuntQuery } from "./api";
import { Desk } from "./Desk";
import type { HuntCatalog, HuntField, HuntFilter, HuntQuery, HuntResult, HuntStats } from "./types";

/**
 * 80 Hunt: slice the FIRST80 bot-rule wick replay (research/first80_day_records).
 * State lives in the hash (#/hunt?pop=..&model=..&by=..&f=field=a|b) so a hunt can be bookmarked.
 * #/hunt?box=<system_id> opens that bracket box's preset.
 */

const DEFAULT: HuntQuery = { populations: ["NBA 2025-26"], model: "TOUCH", filters: [], group_by: "lane" };
const SHOWN_TRADES = 200;

const cell: React.CSSProperties = { borderBottom: "1px solid var(--line)", padding: "5px 8px", textAlign: "right", whiteSpace: "nowrap" };
const left: React.CSSProperties = { ...cell, textAlign: "left" };

function fmt(value: number | null | undefined, digits = 1, suffix = ""): string {
  return value === null || value === undefined ? "UNAVAILABLE" : `${value.toFixed(digits)}${suffix}`;
}

function signed(value: number | null | undefined, suffix = ""): string {
  if (value === null || value === undefined) return "UNAVAILABLE";
  return `${value > 0 ? "+" : ""}${value.toFixed(1)}${suffix}`;
}

function aboveBreakeven(s: HuntStats | undefined): boolean | null {
  if (!s || s.win_pct === null || s.breakeven_pct === null || s.n === 0) return null;
  return s.win_pct > s.breakeven_pct;
}

export function bucketLabels(edges: number[]): string[] {
  const out: string[] = [];
  for (let i = 0; i + 1 < edges.length; i += 1) {
    const lo = edges[i];
    const hi = edges[i + 1];
    out.push(hi - lo === 1 && Number.isInteger(lo) ? String(lo) : `${lo} to <${hi}`);
  }
  return out;
}

function choices(field: HuntField): string[] {
  return field.kind === "num" ? bucketLabels(field.edges) : field.values ?? [];
}

function readHash(catalog: HuntCatalog): HuntQuery {
  const raw = window.location.hash.split("?")[1] ?? "";
  const params = new URLSearchParams(raw);
  const box = params.get("box");
  if (box && catalog.presets[box]) {
    const preset = catalog.presets[box];
    return {
      ...DEFAULT,
      group_by: preset.group_by,
      populations: preset.populations === "all" ? catalog.populations.map((p) => p.population) : DEFAULT.populations,
    };
  }
  if (!raw) return DEFAULT;
  const filters: HuntFilter[] = params.getAll("f").flatMap((item) => {
    const [field, values] = item.split("=");
    return field && values ? [{ field, in: values.split("|") }] : [];
  });
  return {
    populations: (params.get("pop") ?? DEFAULT.populations.join(",")).split(",").filter(Boolean),
    model: params.get("model") ?? DEFAULT.model,
    group_by: params.get("by") || null,
    filters,
  };
}

function writeHash(query: HuntQuery) {
  const params = new URLSearchParams();
  params.set("pop", query.populations.join(","));
  params.set("model", query.model);
  if (query.group_by) params.set("by", query.group_by);
  for (const f of query.filters) params.append("f", `${f.field}=${f.in.join("|")}`);
  window.history.replaceState(null, "", `#/hunt?${params.toString()}`);
}

function downloadCsv(result: HuntResult) {
  const esc = (v: unknown) => {
    const text = v === null || v === undefined ? "" : String(v);
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const lines = [result.columns.join(","), ...result.trades.map((row) => result.columns.map((c) => esc(row[c])).join(","))];
  const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `first80_hunt_${result.model.toLowerCase()}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

function StatLine({ label, s }: { label: string; s: HuntStats }) {
  const above = aboveBreakeven(s);
  return (
    <tr>
      <td style={left}>{label}</td>
      <td style={cell}>{s.n}</td>
      <td style={cell}>
        {s.wins}-{s.losses}
      </td>
      <td style={cell}>{fmt(s.win_pct, 1, "%")}</td>
      <td style={{ ...cell, color: "var(--muted)" }}>
        {s.wilson_lo === null ? "" : `${s.wilson_lo.toFixed(1)}–${s.wilson_hi?.toFixed(1)}`}
      </td>
      <td style={cell}>{fmt(s.avg_price, 2)}</td>
      <td style={cell}>{fmt(s.breakeven_pct, 1, "%")}</td>
      <td style={{ ...cell, color: above === null ? undefined : above ? "var(--ok)" : "var(--bad)" }}>{signed(s.pnl_per_trade_c, "¢")}</td>
      <td style={cell}>{signed(s.pnl_total_c, "¢")}</td>
    </tr>
  );
}

const STAT_HEAD = ["", "Trades", "W-L", "Win %", "95% CI", "Avg price", "Breakeven", "P&L / trade", "Total P&L"];

export default function Hunt() {
  const [catalog, setCatalog] = useState<HuntCatalog | null>(null);
  const [query, setQuery] = useState<HuntQuery>(DEFAULT);
  const [result, setResult] = useState<HuntResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState("");

  useEffect(() => {
    fetchHuntCatalog()
      .then((body) => {
        setCatalog(body);
        setQuery(readHash(body));
      })
      .catch((exc: Error) => setError(exc.message));
  }, []);

  useEffect(() => {
    if (!catalog) return;
    const onHash = () => setQuery(readHash(catalog));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [catalog]);

  useEffect(() => {
    if (!catalog) return;
    writeHash(query);
    let cancelled = false;
    postHuntQuery(query)
      .then((body) => {
        if (!cancelled) {
          setResult(body);
          setError(null);
        }
      })
      .catch((exc: Error) => {
        if (!cancelled) setError(exc.message);
      });
    return () => {
      cancelled = true;
    };
  }, [catalog, query]);

  const fields = useMemo(() => new Map((catalog?.fields ?? []).map((f) => [f.field, f])), [catalog]);
  const modelsFor = useMemo(() => {
    const set = new Set<string>();
    for (const p of catalog?.populations ?? []) if (query.populations.includes(p.population)) p.models.forEach((m) => set.add(m));
    return set;
  }, [catalog, query.populations]);

  if (!catalog) {
    return (
      <Desk kicker="FIRST80" title="80 Hunt" active="hunt" scroll>
        <p className="muted">{error ?? "Loading the bot-rule replay."}</p>
      </Desk>
    );
  }

  function togglePopulation(pop: string) {
    const has = query.populations.includes(pop);
    const next = has ? query.populations.filter((p) => p !== pop) : [...query.populations, pop];
    if (next.length) setQuery({ ...query, populations: next });
  }

  function toggleFilterValue(field: string, value: string) {
    const filters = query.filters.map((f) => {
      if (f.field !== field) return f;
      const has = f.in.includes(value);
      return { ...f, in: has ? f.in.filter((v) => v !== value) : [...f.in, value] };
    });
    setQuery({ ...query, filters });
  }

  function addFilter(field: string) {
    if (!field || query.filters.some((f) => f.field === field)) return;
    setQuery({ ...query, filters: [...query.filters, { field, in: choices(fields.get(field)!) }] });
    setAdding("");
  }

  const r = result;
  return (
    <Desk kicker="FIRST80 · bot-rule wick replay" title="80 Hunt" active="hunt" scroll>
      <p className="muted">
        {catalog.population_note} Source <code>{catalog.source}</code>. Buckets are fixed in advance. A slice only counts if
        both season halves clear breakeven; anything else is noise until a shadow test says otherwise.
      </p>

      <section style={{ display: "flex", flexWrap: "wrap", gap: 16, margin: "12px 0" }}>
        <div>
          <strong>Population</strong>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
            {catalog.populations.map((p) => (
              <button key={p.population} type="button" aria-pressed={query.populations.includes(p.population)} onClick={() => togglePopulation(p.population)} title={`${p.signals} signals · ${p.first} → ${p.last}`}>
                {p.population}
              </button>
            ))}
          </div>
        </div>
        <div>
          <strong>Fill model</strong>
          <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
            {catalog.models.map((m) => (
              <button key={m.model} type="button" aria-pressed={query.model === m.model} disabled={!modelsFor.has(m.model)} title={m.note} onClick={() => setQuery({ ...query, model: m.model })}>
                {m.model}
              </button>
            ))}
          </div>
        </div>
        <div>
          <strong>Group by</strong>
          <div style={{ marginTop: 6 }}>
            <select value={query.group_by ?? ""} onChange={(e) => setQuery({ ...query, group_by: e.target.value || null })}>
              <option value="">(none)</option>
              {catalog.fields.map((f) => (
                <option key={f.field} value={f.field}>
                  {f.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </section>

      <section style={{ margin: "12px 0" }}>
        <strong>Filters</strong>
        {query.filters.map((f) => {
          const field = fields.get(f.field);
          if (!field) return null;
          return (
            <div key={f.field} style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6, margin: "6px 0" }}>
              <span style={{ minWidth: 220 }}>{field.label}</span>
              {choices(field).map((value) => (
                <button key={value} type="button" aria-pressed={f.in.includes(value)} onClick={() => toggleFilterValue(f.field, value)}>
                  {value}
                </button>
              ))}
              <button type="button" onClick={() => setQuery({ ...query, filters: query.filters.filter((x) => x.field !== f.field) })}>
                remove
              </button>
            </div>
          );
        })}
        <div style={{ marginTop: 6 }}>
          <select value={adding} onChange={(e) => addFilter(e.target.value)}>
            <option value="">+ add filter</option>
            {catalog.fields
              .filter((f) => !query.filters.some((x) => x.field === f.field))
              .map((f) => (
                <option key={f.field} value={f.field}>
                  {f.label}
                </option>
              ))}
          </select>
        </div>
      </section>

      {error ? <p style={{ color: "var(--bad)" }}>{error}</p> : null}

      {r ? (
        <>
          <table style={{ borderCollapse: "collapse", margin: "12px 0" }}>
            <thead>
              <tr>
                {STAT_HEAD.map((h) => (
                  <th key={h} style={h ? cell : left}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <StatLine label={`Selection (${r.model})`} s={r.result} />
              <StatLine label="  first half" s={r.halves.H1} />
              <StatLine label="  second half" s={r.halves.H2} />
              <StatLine label="Population, no filters" s={r.baseline} />
              {Object.entries(r.models)
                .filter(([m]) => m !== r.model)
                .map(([m, s]) => (
                  <StatLine key={m} label={`Same filters, ${m}`} s={s} />
                ))}
            </tbody>
          </table>
          <p>
            Δ win % vs population: <strong>{signed(r.delta_win_pct, " pp")}</strong>
          </p>

          {r.groups.length ? (
            <>
              <h2>By {fields.get(query.group_by ?? "")?.label ?? query.group_by}</h2>
              <table style={{ borderCollapse: "collapse", margin: "8px 0 16px" }}>
                <thead>
                  <tr>
                    <th style={left}>Bucket</th>
                    <th style={cell}>Trades</th>
                    <th style={cell}>W-L</th>
                    <th style={cell}>Win %</th>
                    <th style={cell}>95% CI</th>
                    <th style={cell}>Breakeven</th>
                    <th style={cell}>P&L / trade</th>
                    <th style={cell}>H1 win %</th>
                    <th style={cell}>H2 win %</th>
                    <th style={left}>Both halves &gt; BE</th>
                    <th style={cell} />
                  </tr>
                </thead>
                <tbody>
                  {r.groups.map((g) => {
                    const h1 = aboveBreakeven(g.halves.H1);
                    const h2 = aboveBreakeven(g.halves.H2);
                    const stable = h1 && h2;
                    const canFilter = g.bucket !== "UNAVAILABLE" && query.group_by;
                    return (
                      <tr key={g.bucket}>
                        <td style={left}>{g.bucket}</td>
                        <td style={cell}>{g.n}</td>
                        <td style={cell}>
                          {g.wins}-{g.losses}
                        </td>
                        <td style={cell}>{fmt(g.win_pct, 1, "%")}</td>
                        <td style={{ ...cell, color: "var(--muted)" }}>{g.wilson_lo === null ? "" : `${g.wilson_lo.toFixed(1)}–${g.wilson_hi?.toFixed(1)}`}</td>
                        <td style={cell}>{fmt(g.breakeven_pct, 1, "%")}</td>
                        <td style={{ ...cell, color: aboveBreakeven(g) ? "var(--ok)" : "var(--bad)" }}>{signed(g.pnl_per_trade_c, "¢")}</td>
                        <td style={cell}>{fmt(g.halves.H1.win_pct, 1, "%")} <span className="muted">({g.halves.H1.n})</span></td>
                        <td style={cell}>{fmt(g.halves.H2.win_pct, 1, "%")} <span className="muted">({g.halves.H2.n})</span></td>
                        <td style={{ ...left, color: stable ? "var(--ok)" : "var(--muted)" }}>{stable ? "yes" : "no"}</td>
                        <td style={cell}>
                          {canFilter ? (
                            <button
                              type="button"
                              onClick={() =>
                                setQuery({
                                  ...query,
                                  filters: [...query.filters.filter((f) => f.field !== query.group_by), { field: query.group_by!, in: [g.bucket] }],
                                  group_by: null,
                                })
                              }
                            >
                              drill in
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </>
          ) : null}

          <h2>
            Trades{" "}
            <button type="button" onClick={() => downloadCsv(r)}>
              Download CSV ({r.trades.length}
              {r.trades_truncated ? ", truncated" : ""})
            </button>
          </h2>
          <div style={{ overflowX: "auto" }}>
            <table style={{ borderCollapse: "collapse" }}>
              <thead>
                <tr>
                  {r.columns.map((c) => (
                    <th key={c} style={left}>
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {r.trades.slice(0, SHOWN_TRADES).map((t, i) => (
                  <tr key={`${t.event}-${i}`} style={{ color: t.won === 1 ? undefined : "var(--bad)" }}>
                    {r.columns.map((c) => (
                      <td key={c} style={left}>
                        {t[c] === null || t[c] === undefined ? "" : typeof t[c] === "number" ? Number((t[c] as number).toFixed(2)) : String(t[c])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {r.trades.length > SHOWN_TRADES ? <p className="muted">Showing {SHOWN_TRADES} of {r.trades.length}. The CSV has all of them.</p> : null}
        </>
      ) : null}
    </Desk>
  );
}
