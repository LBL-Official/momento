import { useEffect, useMemo, useRef, useState } from "react";

type Json = Record<string, unknown>;

const CSS = `
.lv1 { font-family: Arial, Helvetica, sans-serif; font-size: 13px; line-height: 1.45; color: #e5e7eb; }
.lv1 h2 { font-size: 15px; font-weight: 700; margin: 28px 0 8px; padding-bottom: 6px; border-bottom: 1px solid #2a2f3a; letter-spacing: .02em; }
.lv1 h3 { font-size: 12px; font-weight: 700; margin: 14px 0 4px; color: #9ca3af; text-transform: uppercase; letter-spacing: .06em; }
.lv1 table { border-collapse: collapse; width: 100%; }
.lv1 th { text-align: left; font-weight: 700; font-size: 11px; color: #9ca3af; text-transform: uppercase; letter-spacing: .05em; padding: 6px 10px; border-bottom: 1px solid #2a2f3a; }
.lv1 td { padding: 5px 10px; border-bottom: 1px solid #1c212b; vertical-align: top; }
.lv1 td.k { color: #9ca3af; width: 34%; }
.lv1 .mono { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 12px; }
.lv1 .chips span { display: inline-block; padding: 3px 12px; margin: 0 8px 6px 0; border-radius: 999px; font-weight: 700; font-size: 12px; color: #fff; }
.lv1 .good { background: #166534; } .lv1 .bad { background: #991b1b; }
.lv1 .muted { color: #9ca3af; }
.lv1 .pass { color: #4ade80; font-weight: 700; } .lv1 .fail { color: #f87171; font-weight: 700; }
.lv1 .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 0 32px; }
.lv1 .tape { max-height: 520px; overflow: auto; border: 1px solid #2a2f3a; border-radius: 6px; background: #0f1218; }
.lv1 .tape td { padding: 3px 10px; border-bottom: 1px solid #171c25; white-space: nowrap; }
.lv1 .tape td.d { white-space: normal; }
.lv1 .tape tr.sec td { background: #161b24; color: #cbd5e1; font-weight: 700; font-size: 12px; position: sticky; top: 0; }
.lv1 .tag { display: inline-block; min-width: 54px; text-align: center; padding: 1px 6px; border-radius: 3px; font-size: 11px; font-weight: 700; color: #0b0e14; }
.lv1 .t-ESPN { background: #60a5fa; } .lv1 .t-KALSHI { background: #fbbf24; } .lv1 .t-MODEL { background: #4ade80; }
.lv1 tr.err td { color: #fca5a5; }
.lv1 button.f { background: #1f2430; color: #e5e7eb; border: 1px solid #343b4a; border-radius: 4px; padding: 3px 12px; margin-right: 6px; cursor: pointer; font-family: inherit; }
.lv1 button.f[aria-pressed="true"] { background: #2563eb; border-color: #2563eb; }
.lv1 .logbox { border: 1px solid #2a2f3a; border-radius: 6px; padding: 8px 10px; max-height: 260px; overflow: auto; font-family: "SF Mono", Menlo, monospace; font-size: 11px; white-space: pre-wrap; background: #0f1218; }
`;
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
  return (
    <span key={label} className={on === goodWhenOn ? "good" : "bad"}>
      {label}: {on ? "TRUE" : "FALSE"}
    </span>
  );
}
function Table({ rows }: { rows: Array<[string, unknown]> }) {
  return (
    <table>
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k}>
            <td className="k">{k}</td>
            <td>{show(v)}</td>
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
      <div className="logbox">{rows.length ? rows.join("\n") : "no entries"}</div>
    </div>
  );
}

type TapeRow = { t: number; seq: number; src: "ESPN" | "KALSHI" | "MODEL"; game: string; ok: boolean; ms?: number; detail?: string; actions?: string[]; after?: string };

function hms(t: number): string {
  const d = new Date(t);
  const p = (n: number, w = 2) => String(n).padStart(w, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** Every ESPN poll, Kalshi poll and model output, newest first, grouped by the second it happened. */
function LiveTape({ sessionId }: { sessionId: string | null }) {
  const [rows, setRows] = useState<TapeRow[]>([]);
  const [paused, setPaused] = useState(false);
  const [show_, setShow] = useState<Record<string, boolean>>({ ESPN: true, KALSHI: true, MODEL: true });
  const [game, setGame] = useState("");
  const [status, setStatus] = useState("connecting…");
  const lastSeq = useRef(0);
  const inflight = useRef(false);
  const n = useRef(0);

  useEffect(() => {
    if (!sessionId || paused) return;
    let dead = false;
    const pull = async () => {
      if (inflight.current) return;
      inflight.current = true;
      n.current += 1;
      // Every 30th pull re-reads the whole tape so a bot restart (sequence reset) heals itself.
      const since = n.current % 30 === 0 ? 0 : lastSeq.current;
      try {
        const r = await fetch(`/api/momento/execution/nba/live_v1_tape?since=${since}`, { headers: { "x-momento-scope": sessionId } });
        const body = (await r.json()) as { ok?: boolean; rows?: TapeRow[]; reason?: string };
        if (dead) return;
        if (!r.ok || !body.ok) {
          setStatus(`tape unavailable: ${body.reason ?? r.status}`);
          return;
        }
        const incoming = body.rows ?? [];
        setStatus(`live · ${new Date().toLocaleTimeString()}`);
        if (incoming.length) {
          lastSeq.current = Math.max(lastSeq.current, ...incoming.map((x) => x.seq));
          setRows((old) => {
            const seen = new Set(old.map((x) => `${x.t}-${x.seq}`));
            const merged = old.concat(incoming.filter((x) => !seen.has(`${x.t}-${x.seq}`)));
            merged.sort((a, b) => b.t - a.t || b.seq - a.seq);
            return merged.slice(0, 1200);
          });
        }
      } catch (exc) {
        if (!dead) setStatus(`tape error: ${(exc as Error).message}`);
      } finally {
        inflight.current = false;
      }
    };
    void pull();
    const id = window.setInterval(() => void pull(), 1000);
    return () => {
      dead = true;
      window.clearInterval(id);
    };
  }, [sessionId, paused]);

  const games = useMemo(() => Array.from(new Set(rows.map((r) => r.game))).sort(), [rows]);
  const visible = rows.filter((r) => show_[r.src] && (!game || r.game === game)).slice(0, 400);
  const groups: Array<{ sec: number; rows: TapeRow[] }> = [];
  for (const r of visible) {
    const sec = Math.floor(r.t / 1000);
    const last = groups[groups.length - 1];
    if (last && last.sec === sec) last.rows.push(r);
    else groups.push({ sec, rows: [r] });
  }
  return (
    <div>
      <p>
        {(["ESPN", "KALSHI", "MODEL"] as const).map((k) => (
          <button key={k} type="button" className="f" aria-pressed={show_[k]} onClick={() => setShow({ ...show_, [k]: !show_[k] })}>
            {k}
          </button>
        ))}
        <select value={game} onChange={(e) => setGame(e.target.value)} style={{ marginRight: 8, fontFamily: "inherit" }}>
          <option value="">all games</option>
          {games.map((g) => (
            <option key={g} value={g}>
              {g}
            </option>
          ))}
        </select>
        <button type="button" className="f" aria-pressed={paused} onClick={() => setPaused(!paused)}>
          {paused ? "Resume" : "Pause"}
        </button>
        <span className="muted">
          {status} · {rows.length} rows held · one block per second, newest first
        </span>
      </p>
      <div className="tape">
        <table>
          <thead>
            <tr>
              <th style={{ width: 110 }}>Time</th>
              <th style={{ width: 80 }}>Source</th>
              <th style={{ width: 150 }}>Game</th>
              <th style={{ width: 70 }}>Took</th>
              <th>Result / model output</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((g) => [
              <tr key={`s${g.sec}`} className="sec">
                <td colSpan={5}>
                  {hms(g.sec * 1000)} — {g.rows.filter((r) => r.src === "ESPN").length} ESPN · {g.rows.filter((r) => r.src === "KALSHI").length} Kalshi ·{" "}
                  {g.rows.filter((r) => r.src === "MODEL").length} model
                </td>
              </tr>,
              ...g.rows.map((r) => (
                <tr key={`${r.t}-${r.seq}`} className={r.ok ? "" : "err"}>
                  <td className="mono">
                    {hms(r.t)}.{String(r.t % 1000).padStart(3, "0")}
                  </td>
                  <td>
                    <span className={`tag t-${r.src}`}>{r.src}</span>
                  </td>
                  <td>{r.game}</td>
                  <td className="mono">{r.ms !== undefined ? `${r.ms} ms` : ""}</td>
                  <td className="d">
                    {r.detail}
                    {r.actions && r.actions.length ? <div className="pass mono">ACTION: {r.actions.join(" ; ")}</div> : null}
                  </td>
                </tr>
              )),
            ])}
          </tbody>
        </table>
      </div>
    </div>
  );
}
export function NbaLiveV1({ body, sessionId }: { body: Json; sessionId: string | null }) {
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
  const lastRecon = obj(account.last_reconciliation);
  const risk = obj(room.risk);
  const queue = obj(room.queue);
  const latency = obj(room.latency);
  const settlement = obj(room.settlement);
  const games = arr(room.games);
  const fast = obj(room.fast_poll);
  const fastRate = obj(fast.rate_limit);
  const fastEspn = obj(fast.espn);
  const fastProc = obj(fast.process);
  const ws = obj(room.ws_shadow);
  const wsLat = obj(ws.latency);
  const wsTape = obj(ws.tape);
  const hot = obj(ws.hot_path);
  const hotVerify = obj(hot.rest_verification);
  const pctl = (v: unknown) => {
    const o = obj(v);
    return o.n ? `p50 ${show(o.p50_ms)} · p95 ${show(o.p95_ms)} · max ${show(o.max_ms)} ms (n=${show(o.n)})` : "UNAVAILABLE";
  };
  const us = (v: unknown) => {
    const o = obj(v);
    return o.n ? `n=${show(o.n)} · p50 ${show(o.p50_ms)} · p95 ${show(o.p95_ms)} · p99 ${show(o.p99_ms)} · max ${show(o.max_ms)} ms` : "UNAVAILABLE";
  };
  const failing = gates.filter((g) => g.pass !== true);
  const lat = (k: string) => {
    const h = obj(latency[k]);
    return h.n ? `p50 ${show(h.p50_ms)} · p99 ${show(h.p99_ms)} · max ${show(h.max_ms)} ms (n=${show(h.n)})` : "no samples yet";
  };
  const live = body.runtime === "DEPLOYED" && Boolean(v1.room);
  return (
    <div className="lv1">
      <style>{CSS}</style>
      {live ? (
        <>
          <div className="chips">
            {chip("ARMED", body.armed === true)}
            {chip("EXECUTING", body.executing === true)}
            {chip("HEALTHY", body.healthy === true)}
            {chip("KILL SWITCH", v1.kill_switch === true, false)}
          </div>
          <p className="muted">
            {show(room.mode)} · heartbeat {show(body.heartbeat)} ({show(body.heartbeat_age_s)}s) · observed {show(body.observed_at)} · observe-only: arm/disarm happens on the host
          </p>
        </>
      ) : (
        <p>Worker not observable: {show(body.reason ?? body.runtime)}</p>
      )}

      <h2>Live tape — ESPN polls, Kalshi polls, model outputs</h2>
      <LiveTape sessionId={sessionId} />

      {live ? (
        <>
          <h2>Polling health</h2>
          <div className="grid2">
            <Table
              rows={[
                ["Transport / urgent mode", `${show(feed.transport)} / ${show(feed.urgent_mode)}`],
                ["Cycle time, last / max of 50", `${show(feed.cycle_ms_last)} / ${show(feed.cycle_ms_max_last_50)} ms`],
                ["Tick", `${show(feed.tick_seconds)} s`],
                ["Games mapped", polling.mapped_games],
                ["ESPN / Kalshi polled this cycle", `${show(polling.games_polled_per_cycle_espn)} / ${show(polling.games_polled_per_cycle_quotes)}`],
              ]}
            />
            <Table
              rows={[
                ["Max poll age (all / live / exposed)", `${secs(polling.max_poll_age_ms_all)} / ${secs(polling.live_game_poll_age_ms)} / ${secs(polling.exposed_game_poll_age_ms)}`],
                ["Never polled (ESPN / Kalshi)", `${show(polling.never_polled_espn)} / ${show(polling.never_polled_quotes)}`],
                ["Failing (ESPN / Kalshi)", `${arr(polling.failing_espn).length} / ${arr(polling.failing_quotes).length}`],
                ["Model decision latency", lat("decision")],
                ["Durable commit latency", lat("durable_commit")],
                ["Ingest queue depth / dropped", `${show(queue.depth)} / ${show(queue.dropped)}`],
              ]}
            />
          </div>

          <h2>Fast REST — {show(fast.FAST_REST)}</h2>
          <div className="grid2">
            <Table
              rows={[
                ["Tiers (games)", fast.tiers],
                ["Cycle target / cycles / missed or late", `${show(fast.cycle_target_ms)} ms / ${show(fast.cycles)} / ${show(fast.missed_or_late_cycles)}`],
                ["Kalshi workers", fast.kalshi_workers],
                ["Per-game Kalshi interval, entry-window games", pctl(fast.kalshi_poll_interval_fast_games)],
                ["Per-game Kalshi interval, all games", pctl(fast.kalshi_poll_interval_all_games)],
                ["Kalshi request latency", us(fast.kalshi_request_latency)],
                ["FIRST78 detection (quote receive → decision)", fast.first78_detection],
              ]}
            />
            <Table
              rows={[
                ["Rate limit source / read tokens per s", `${show(fastRate.limit_source)} / ${show(fastRate.read_tokens_per_s)}`],
                ["Polling allowed / measured (req/s)", `${show(fastRate.poll_requests_per_s_allowed)} / ${show(fastRate.poll_requests_per_s_measured_10s)}`],
                ["Granted / deferred / HTTP 429", `${show(fastRate.granted)} / ${show(fastRate.deferred)} / ${show(fastRate.http_429)}`],
                ["Backoff now", `${show(fast.backoff_ms)} ms`],
                ["ESPN mode", fastEspn.mode],
                ["ESPN clock: structured / display fallback / parse failures / source mismatches", `${show(obj(fastEspn.clock_normalization).ESPN_CLOCK_STRUCTURED_USED)} / ${show(obj(fastEspn.clock_normalization).ESPN_CLOCK_DISPLAY_FALLBACK_USED)} / ${show(obj(fastEspn.clock_normalization).ESPN_CLOCK_PARSE_FAILURE)} / ${show(obj(fastEspn.clock_normalization).ESPN_CLOCK_SOURCE_MISMATCH)}`],
                ["ESPN scoreboard requests / errors", `${show(fastEspn.scoreboard_requests)} / ${show(fastEspn.scoreboard_errors)}`],
                ["ESPN state age (max)", `${show(fastEspn.state_age_ms_max)} ms`],
                ["Process RSS / CPU seconds / threads", `${show(fastProc.rss_kb)} kB / ${show(fastProc.cpu_seconds_total)} / ${show(fastProc.threads)}`],
              ]}
            />
          </div>

          <h2>WebSocket shadow and REST-vs-WS comparison — {show(ws.WS_SHADOW)}</h2>
          <p className="muted">Feed authority: {show(ws.feed_authority)} · promotion: {show(ws.promotion)}. Shadow triggers never create fills, slots, or P&amp;L.</p>
          <div className="grid2">
            <Table
              rows={[
                ["WS_CONNECTED", ws.WS_CONNECTED],
                ["WS_SUBSCRIPTIONS_ACTIVE", ws.WS_SUBSCRIPTIONS_ACTIVE],
                ["WS_LAST_MESSAGE_AGE", ws.WS_LAST_MESSAGE_AGE_MS === undefined ? "UNAVAILABLE" : `${show(ws.WS_LAST_MESSAGE_AGE_MS)} ms`],
                ["WS_SEQUENCE_GAPS / WS_RESYNCS / WS_RECONNECTS", `${show(ws.WS_SEQUENCE_GAPS)} / ${show(ws.WS_RESYNCS)} / ${show(ws.WS_RECONNECTS)}`],
                ["WS_BOOKS_SYNCED / WS_BOOKS_UNCERTAIN (of expected)", `${show(ws.WS_BOOKS_SYNCED)} / ${show(ws.WS_BOOKS_UNCERTAIN)} (of ${show(ws.WS_EXPECTED_MARKETS)})`],
                ["Messages / duplicates ignored / malformed / mismatches", `${show(ws.WS_MESSAGES)} / ${show(ws.WS_DUPLICATES_IGNORED)} / ${show(ws.WS_MALFORMED)} / ${show(ws.WS_SNAPSHOT_MISMATCHES)}`],
                ["Dropped by backpressure", ws.WS_DROPPED_BY_BACKPRESSURE],
                ["REST_LAST_POLL_AGE", ws.REST_LAST_POLL_AGE_MS === undefined ? "UNAVAILABLE" : `${show(ws.REST_LAST_POLL_AGE_MS)} ms`],
              ]}
            />
            <Table
              rows={[
                ["WS_FIRST78_COUNT", ws.WS_FIRST78_COUNT],
                ["REST_FIRST78_COUNT", ws.REST_FIRST78_COUNT],
                ["REST_MISSED_FIRST78", ws.REST_MISSED_FIRST78],
                ["REST_LATE_FIRST78 (late + price-late)", ws.REST_LATE_FIRST78],
                ["REST false-first / history uncertain (excluded)", `${show(ws.REST_FALSE_FIRST78)} / ${show(ws.FIRST78_HISTORY_UNCERTAIN_EVENTS)}`],
                ["REST_P95_DETECTION_DELAY", ws.REST_P95_DETECTION_DELAY_MS === undefined ? "UNAVAILABLE" : `${show(ws.REST_P95_DETECTION_DELAY_MS)} ms`],
                ["Socket receive → parsed", us(wsLat.socket_receive_to_parsed_us)],
                ["Parsed → canonical book", us(wsLat.parsed_to_canonical_book_us)],
                ["Book update → shadow decision", us(wsLat.book_update_to_shadow_decision_us)],
                ["Tape rows written / dropped", `${show(wsTape.rows_written)} / ${show(wsTape.rows_dropped)}`],
              ]}
            />
          </div>
          <h3>Event-driven hot path (feed authority: {show(hot.FEED_AUTHORITY)})</h3>
          <div className="grid2">
            <Table
              rows={[
                ["FEED_AUTHORITY / requested by authorization", `${show(hot.FEED_AUTHORITY)} / ${show(hot.authority_requested_by_authorization)}`],
                ["Authority switches (REST⇄WS)", hot.authority_switches],
                ["WS quotes fed to the reducer / refresh feeds", `${show(hot.ws_quotes_fed_to_reducer)} / ${show(hot.ws_refresh_feeds)}`],
                ["Sub-cent levels rounded against us", hot.ws_subcent_levels_rounded_against_us],
                ["REST verification converged / diverged", `${show(hotVerify.converged)} / ${show(hotVerify.diverged)}`],
                ["REST fallback games", hot.rest_fallback_games],
              ]}
            />
            <Table
              rows={[
                ["Book event received → reducer returned", us(hot.ws_receive_to_reducer_returned)],
                ["Book event → order send boundary (incl. ACK)", us(hot.pipeline_event_to_send_boundary)],
                ["Reducer decision", us(hot.pipeline_decision)],
                ["Durable commit", us(hot.pipeline_durable_commit)],
                ["Signal → durable intent", us(hot.pipeline_signal_to_durable_intent)],
                ["Intent → boundary (send + ACK)", us(hot.pipeline_intent_to_boundary_includes_ack)],
              ]}
            />
          </div>
          <Log title="Recent WebSocket events" lines={ws.recent_events} />

          <h2>Games ({games.length})</h2>
          <table>
            <thead>
              <tr>
                {["Game", "ESPN", "A bid/ask", "B bid/ask", "ESPN age", "Kalshi age", "History", "FIRST78", "Trade"].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {games.map((g) => {
                const e = obj(g.espn);
                const a = obj(g.a);
                const b = obj(g.b);
                const touch = obj(g.touch);
                const errs = [g.espn_err, g.kalshi_err].filter(Boolean).map(show).join(" | ");
                return (
                  <tr key={show(g.event_id)} className={errs ? "err" : ""}>
                    <td>{show(g.event_id).replace("KXNBAGAME-", "")}</td>
                    <td>{e.status ? `${show(e.status)} · Q${show(e.period)} ${show(e.clock_seconds)}s ${show(e.score)}` : "—"}</td>
                    <td className="mono">{a.bid !== undefined ? `${show(a.bid)} / ${show(a.ask)}` : "—"}</td>
                    <td className="mono">{b.bid !== undefined ? `${show(b.bid)} / ${show(b.ask)}` : "—"}</td>
                    <td className="mono">{secs(g.espn_age)}</td>
                    <td className="mono">{secs(g.kalshi_age)}</td>
                    <td>{show(g.history)}</td>
                    <td>{g.touch && g.touch !== "NONE_YET" ? `touch ${show(touch.mid2)} ${show(touch.reason)}` : g.eligible ? "ELIGIBLE" : show(g.reason ?? "waiting")}</td>
                    <td>{g.trade === true ? "OPEN" : "—"}{errs ? ` · ${errs}` : ""}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          <h2>Authorization and gates — {failing.length === 0 ? "all pass" : `${failing.length} failing`}</h2>
          <div className="grid2">
            <Table
              rows={[
                ["Authorization file", `armed=${show(authFile.armed)} · by ${show(authFile.authorized_by)} · expires ${show(authFile.expires_at)}`],
                ["Live boundary connected", auth.live_boundary_connected],
                ["Live trades / real orders sent", `${show(auth.live_trades)} / ${show(auth.mutations_sent)}`],
                ["Binary sha256", obj(room.identity).binary_sha256],
                ["Git / build", `${show(obj(room.identity).git_sha).slice(0, 10)} / ${show(obj(room.identity).build_id)}`],
              ]}
            />
            <table>
              <tbody>
                {gates.map((g) => (
                  <tr key={show(g.name)}>
                    <td className={g.pass === true ? "pass" : "fail"} style={{ width: 54 }}>
                      {g.pass === true ? "PASS" : "FAIL"}
                    </td>
                    <td>{show(g.name)}</td>
                    <td className="muted">{show(g.detail)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h2>Execution, account, risk</h2>
          <div className="grid2">
            <Table
              rows={[
                ["WAL seq / healthy", `${show(wal.seq)} / ${show(wal.healthy)}`],
                ["Last snapshot seq / age", `${show(wal.last_snapshot_seq)} / ${secs(wal.last_snapshot_age_ms)}`],
                ["Outbox rows / unknown", `${show(outbox.rows)} / ${show(outbox.unknown_in_outbox)}`],
                ["Unknown orders (engine)", execution.unknown_orders_engine],
                ["Shadow refusals", execution.shadow_refusals],
                ["Settlement ingestion", settlement],
              ]}
            />
            <Table
              rows={[
                ["Account clean / cash", `${show(account.clean)} / ${usd(account.cash_centicents)}`],
                ["Reserved / available collateral", `${usd(account.reserved_trade_budgets_centicents)} / ${usd(account.available_collateral_centicents)}`],
                ["Last reconciliation age", secs(account.last_reconciliation_age_ms)],
                ["Positions / resting orders", `${show(lastRecon.positions)} / ${show(lastRecon.resting_orders)}`],
                ["Portfolio state / incidents", `${show(risk.portfolio_state)} / ${show(risk.active_incidents)}`],
                ["Storage faults / rejected inputs", `${show(risk.storage_faults)} / ${show(risk.rejected_inputs)}`],
              ]}
            />
          </div>

          <h2>Logs</h2>
          <div className="grid2">
            <Log title="Service journal" lines={logs.journal} />
            <Log title="Engine actions" lines={logs.actions} />
            <Log title="Development ledger" lines={logs.development} />
            <Log title="Game transitions" lines={logs.transitions} />
          </div>
        </>
      ) : null}
    </div>
  );
}
