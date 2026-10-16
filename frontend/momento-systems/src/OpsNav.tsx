import type { SystemRow } from "./types";

/** Ops nav: the four live-path boxes (registry nav_tier LIVE_PATH), the 80 Hunt and the ownership index. */

type Item = { id: string; label: string; href: string; external?: boolean };

const SYSTIMO_FALLBACK = "http://127.0.0.1:5193/";

function items(systems: SystemRow[]): Item[] {
  const maintenance = systems.find((row) => row.id === "system_maintenance")?.frontend_target.url || SYSTIMO_FALLBACK;
  return [
    { id: "data_ingestion", label: "Ingest", href: "#/ingest" },
    { id: "algorithmic_execution", label: "Execution", href: "#/" },
    { id: "trade_reconciliation", label: "Reconciliation", href: "#/reconciliation" },
    { id: "system_maintenance", label: "Maintenance", href: maintenance, external: true },
    { id: "hunt", label: "80 Hunt", href: "#/hunt" },
    { id: "index", label: "Index", href: "#/index" },
  ];
}

type Props = {
  systems: SystemRow[];
  active: string;
};

export default function OpsNav({ systems, active }: Props) {
  return (
    <nav
      aria-label="Ops"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        gap: 8,
        padding: "10px 16px",
        background: "#0b0e14",
        borderBottom: "1px solid #2a2e36",
        fontFamily: "Arial, Helvetica, sans-serif",
        fontSize: 13,
      }}
    >
      <strong style={{ color: "#e5e7eb", marginRight: 8, letterSpacing: "0.08em" }}>MOMENTO OPS</strong>
      {items(systems).map((item) => (
        <a
          key={item.id}
          href={item.href}
          target={item.external ? "_blank" : undefined}
          rel={item.external ? "noopener noreferrer" : undefined}
          aria-current={active === item.id ? "page" : undefined}
          style={{
            color: active === item.id ? "#0b0e14" : "#e5e7eb",
            background: active === item.id ? "#e5e7eb" : "transparent",
            border: "1px solid #2a2e36",
            borderRadius: 4,
            padding: "4px 10px",
            textDecoration: "none",
          }}
        >
          {item.label}
        </a>
      ))}
    </nav>
  );
}
