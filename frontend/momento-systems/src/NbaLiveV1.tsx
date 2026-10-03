import type { CSSProperties } from "react";

type Json = Record<string, unknown>;

const cell: CSSProperties = { border: "1px solid #333", padding: "3px 8px", verticalAlign: "top" };
const box: CSSProperties = { border: "1px solid #333", padding: 8, margin: "8px 0", maxHeight: 280, overflow: "auto", fontSize: 11, whiteSpace: "pre-wrap" };

function obj(v: unknown): Json {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Json) : {};
}
function arr(v: unknown): Json[] {
  return Array.isArray(v) ? (v as Json[]) : [];
}
function show(v: unknown): string {
  if (v === null || v === undefined) return "UNAVAILABLE";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}
function secs(ms: unknown): string {
  return typeof ms === "number" ? `${(ms / 1000).toFixed(1)}s` : "—";
}
function usd(centi: unknown): string {
  return typeof centi === "number" ? `$${(centi / 10000).toFixed(2)}` : "UNAVAILABLE";
}
function chip(label: string, on: boolean, goodWhenOn = true): React.ReactElement {
  const good = on === goodWhenOn;
  return (
    <span style={{ display: "inline-block", padding: "2px 10px", marginRight: 8, borderRadius: 3, background: good ? "#14532d" : "#7f1d1d", color: "#fff" }}>
      {label}: {on ? "TRUE" : "FALSE"}
    </span>
  );
}
function Table({ rows }: { rows: Array<[string, unknown]> }) {
  return (
    <table style={{ borderCollapse: "collapse", fontSize: 12 }}>
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k}>
            <td style={cell}>{k}</td>
            <td style={cell}>{show(v)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
function Log({ title, lines }: { title: string; lines: unknown }) {
  const rows = Array.isArray(lines) ? (lines as string[]) : [];
  return (
    <div>
      <h3>
        {title} ({rows.length})
      </h3>
      <div style={box}>{rows.length ? rows.join("\n") : "no entries"}</div>
    </div>
  );
}

export function NbaLiveV1({ body }: { body: Json }) {
  const v1 = obj(body.v1);
  const room = obj(v1.room);
  const logs = obj(v1.logs);
  const authFile = obj(v1.authorization_file);
  const auth = obj(room.authorization);
  const gates = arr(auth.gates);
  const polling = obj(room.polling);
  const feed = obj(polling.kalshi_feed);
  const execution = obj(room.execution);
  const wal = obj(execution.wal);
  const outbox = obj(execution.outbox);
  const account = obj(room.account);
  const risk = obj(room.risk);
  const queue = obj(room.queue);
  const latency = obj(room.latency);
  const settlement = obj(room.settlement);
  const games = arr(room.games);
  const failing = gates.filter((g) => g.pass !== true);
  if (body.runtime !== "DEPLOYED" || !v1.room) {
    return <p>Worker not observable: {show(body.reason ?? body.runtime)}</p>;
  }
  return (
    <div>
      <p>
        {chip("ARMED", body.armed === true)}
        {chip("EXECUTING", body.executing === true)}
        {chip("HEALTHY", body.healthy === true)}
        {chip("KILL SWITCH", v1.kill_switch === true, false)}
        mode <b>{show(room.mode)}</b> · heartbeat {show(body.heartbeat)} ({show(body.heartbeat_age_s)}s) · observed {show(body.observed_at)}
      </p>
      <p>
        Observe-only view: refreshes every 10 s over read-only SSM. Arm / disarm is done on the host with <code>nba001-authorize.sh</code>, never from this page.
      </p>

      <h2>Authorization and gates {failing.length === 0 ? "— all pass" : `— ${failing.length} failing`}</h2>
      <Table
        rows={[
          ["authorization file", authFile],
          ["live boundary connected", auth.live_boundary_connected],
          ["live trades / real orders sent", `${show(auth.live_trades)} / ${show(auth.mutations_sent)}`],
          ["binary sha256", obj(room.identity).binary_sha256],
          ["git / build", `${show(obj(room.identity).git_sha)} / ${show(obj(room.identity).build_id)}`],
          ["policy / config hash", `${show(room.policy_hash)} / ${show(room.config_hash)}`],
        ]}
      />
      <table style={{ borderCollapse: "collapse", fontSize: 12, marginTop: 8 }}>
        <tbody>
          {gates.map((g) => (
            <tr key={show(g.name)} style={{ color: g.pass === true ? "#86efac" : "#fca5a5" }}>
              <td style={cell}>{g.pass === true ? "PASS" : "FAIL"}</td>
              <td style={cell}>{show(g.name)}</td>
              <td style={cell}>{show(g.detail)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Polling</h2>
      <Table
        rows={[
          ["transport / urgent mode", `${show(feed.transport)} / ${show(feed.urgent_mode)}`],
          ["cycle ms (last / max of 50)", `${show(feed.cycle_ms_last)} / ${show(feed.cycle_ms_max_last_50)}`],
          ["tick seconds", feed.tick_seconds],
          ["games mapped / ESPN polled / quotes polled this cycle", `${show(polling.mapped_games)} / ${show(polling.games_polled_per_cycle_espn)} / ${show(polling.games_polled_per_cycle_quotes)}`],
          ["max poll age (all / live / exposed)", `${secs(polling.max_poll_age_ms_all)} / ${secs(polling.live_game_poll_age_ms)} / ${secs(polling.exposed_game_poll_age_ms)}`],
          ["never polled (ESPN / quotes)", `${show(polling.never_polled_espn)} / ${show(polling.never_polled_quotes)}`],
          ["failing ESPN / quotes", `${arr(polling.failing_espn).length} / ${arr(polling.failing_quotes).length}`],
          ["decision latency", latency],
          ["ingest queue", queue],
        ]}
      />

      <h2>Games ({games.length})</h2>
      <table style={{ borderCollapse: "collapse", fontSize: 11 }}>
        <thead>
          <tr>
            {["event", "ESPN", "A bid/ask", "B bid/ask", "ESPN age", "Kalshi age", "history", "FIRST78", "trade", "errors"].map((h) => (
              <th key={h} style={cell}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {games.map((g) => {
            const e = obj(g.espn);
            const a = obj(g.a);
            const b = obj(g.b);
            const touch = obj(g.touch);
            return (
              <tr key={show(g.event_id)}>
                <td style={cell}>{show(g.event_id).replace("KXNBAGAME-", "")}</td>
                <td style={cell}>{e.status ? `${show(e.status)} Q${show(e.period)} ${show(e.clock_seconds)}s ${show(e.score)}` : "—"}</td>
                <td style={cell}>{a.bid !== undefined ? `${show(a.bid)}/${show(a.ask)}` : "—"}</td>
                <td style={cell}>{b.bid !== undefined ? `${show(b.bid)}/${show(b.ask)}` : "—"}</td>
                <td style={cell}>{secs(g.espn_age)}</td>
                <td style={cell}>{secs(g.kalshi_age)}</td>
                <td style={cell}>{show(g.history)}</td>
                <td style={cell}>{g.touch && g.touch !== "NONE_YET" ? `touch mid2=${show(touch.mid2)} ${show(touch.reason)}` : g.eligible ? "ELIGIBLE" : show(g.reason ?? "waiting")}</td>
                <td style={cell}>{g.trade === true ? "OPEN" : "—"}</td>
                <td style={cell}>{[g.espn_err, g.kalshi_err].filter(Boolean).map(show).join(" | ") || "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h2>Execution, account, risk</h2>
      <Table
        rows={[
          ["WAL seq / healthy / tail rows", `${show(wal.seq)} / ${show(wal.healthy)} / ${show(wal.tail_rows)}`],
          ["last snapshot seq / age", `${show(wal.last_snapshot_seq)} / ${secs(wal.last_snapshot_age_ms)}`],
          ["outbox rows / unknown", `${show(outbox.rows)} / ${show(outbox.unknown_in_outbox)}`],
          ["unknown orders (engine)", execution.unknown_orders_engine],
          ["shadow refusals", execution.shadow_refusals],
          ["account clean / cash", `${show(account.clean)} / ${usd(account.cash_centicents)}`],
          ["reserved / available collateral", `${usd(account.reserved_trade_budgets_centicents)} / ${usd(account.available_collateral_centicents)}`],
          ["last reconciliation age", secs(account.last_reconciliation_age_ms)],
          ["positions / resting orders on account", `${show(obj(account.last_reconciliation).positions)} / ${show(obj(account.last_reconciliation).resting_orders)}`],
          ["portfolio state / incidents", `${show(risk.portfolio_state)} / ${show(risk.active_incidents)}`],
          ["storage faults", risk.storage_faults],
          ["rejected inputs", risk.rejected_inputs],
          ["settlement ingestion", settlement],
          ["alerts pending", room.alerts_pending],
          ["WAL quarantine", obj(room.durability).wal_quarantine ?? "none"],
        ]}
      />

      <h2>Logs</h2>
      <Log title="Service journal (systemd)" lines={logs.journal} />
      <Log title="Engine actions (execution ledger)" lines={logs.actions} />
      <Log title="Development ledger" lines={logs.development} />
      <Log title="Game transitions" lines={logs.transitions} />
      <Log title="Account reconciliations" lines={logs.recon} />
    </div>
  );
}
