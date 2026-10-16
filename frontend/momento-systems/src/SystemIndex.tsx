import { useEffect, useState } from "react";
import { fetchHuntCatalog } from "./api";
import { Desk } from "./Desk";
import type { HuntPreset, SystemRow } from "./types";

/** Ownership index: all 19 registry systems as a table. Replaces the bracket as the map of who owns what. */

type Props = {
  systems: SystemRow[];
  onBackend: (id: string) => void;
  onFrontend: (row: SystemRow) => void;
};

const cell: React.CSSProperties = { borderBottom: "1px solid #2a2e36", padding: "6px 10px", verticalAlign: "top", textAlign: "left" };

const BASIS_NOTE: Record<string, string> = {
  BID_CLOSE_LEGACY: "1-min bid close; intra-minute high/low ignored",
  NO_EVIDENCE: "no population yet",
  NOT_APPLICABLE: "infrastructure / store",
};

export default function SystemIndex({ systems, onBackend, onFrontend }: Props) {
  const [presets, setPresets] = useState<Record<string, HuntPreset>>({});
  useEffect(() => {
    fetchHuntCatalog()
      .then((body) => setPresets(body.presets))
      .catch(() => setPresets({}));
  }, []);
  const live = systems.filter((row) => row.nav_tier === "LIVE_PATH");
  const rest = systems.filter((row) => row.nav_tier !== "LIVE_PATH");
  const legacy = systems.filter((row) => row.evidence_basis === "BID_CLOSE_LEGACY").length;

  function table(rows: SystemRow[]) {
    return (
      <table style={{ borderCollapse: "collapse", width: "100%", marginBottom: 24 }}>
        <thead>
          <tr>
            <th style={cell}>System</th>
            <th style={cell}>Product</th>
            <th style={cell}>Status</th>
            <th style={cell}>Evidence basis</th>
            <th style={cell}>80 Hunt</th>
            <th style={cell}>Owns</th>
            <th style={cell} />
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td style={cell}>{row.display_name}</td>
              <td style={cell}>{row.frontend_target.product || "—"}</td>
              <td style={cell}>{row.status}</td>
              <td style={cell} title={BASIS_NOTE[row.evidence_basis ?? ""] ?? ""}>
                {row.evidence_basis === "BID_CLOSE_LEGACY" ? <span className="pill">BID_CLOSE_LEGACY</span> : row.evidence_basis ?? "—"}
              </td>
              <td style={cell}>
                {presets[row.id] ? <a href={`#/hunt?box=${row.id}`}>{presets[row.id].title}</a> : <span className="muted">—</span>}
              </td>
              <td style={{ ...cell, color: "var(--muted)" }}>{row.purpose}</td>
              <td style={{ ...cell, whiteSpace: "nowrap" }}>
                <button type="button" onClick={() => onBackend(row.id)}>Backend</button>{" "}
                <button type="button" onClick={() => onFrontend(row)}>Frontend</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    );
  }

  return (
    <Desk kicker="Momento systems" title="Ownership index" active="index" scroll>
      <p className="muted">
        One owner per problem. This is a map, not a pipeline: no box here feeds the live bot. {legacy} systems carry
        BID_CLOSE_LEGACY evidence (trigger and stop on the 1-minute bid close), which overstates the deployed ask-touch
        rule. Treat their numbers as legacy benchmarks. For the 80 trade, use the 80 Hunt links: they slice the bot-rule
        wick replay instead.
      </p>
      <h2>Live path</h2>
      {table(live)}
      <h2>Index</h2>
      {table(rest)}
      <p className="muted">
        The old quadrant bracket stays at <a href="#/bracket">#/bracket</a> for this review.
      </p>
    </Desk>
  );
}
