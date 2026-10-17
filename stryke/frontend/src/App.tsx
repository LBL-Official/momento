import { useCallback, useEffect, useMemo, useState } from "react";
import { getJson, Meta, Scope } from "./api";
import { STYPE_LABEL } from "./format";
import { useSettings } from "./settings";
import { Nav } from "./components/Nav";
import { LeaguePicker } from "./components/LeaguePicker";
import { TeamBoard } from "./components/TeamBoard";
import { PlayerDetail } from "./components/PlayerDetail";
import { Q2Readiness } from "./components/advanced/Rotation";
import { GamePage, GamesPage, PregamePage } from "./components/Games";
import { MethodologyPage, SettingsPage } from "./components/Settings";
import { LivePage } from "./components/Live";
import { PlayersPage } from "./components/Players";
import { LearningPage } from "./components/Learning";
import { HistoryPage } from "./components/History";
import { ReadinessPage } from "./components/Readiness";

function useHash() {
  const [h, setH] = useState(window.location.hash);
  useEffect(() => { const f = () => setH(window.location.hash); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  const path = h.replace(/^#\/?/, "");
  const [route, query] = path.split("?");
  return { route, parts: route.split("/").filter(Boolean), query: new URLSearchParams(query || "") };
}

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [settings, set] = useSettings();
  const { route, parts, query } = useHash();
  const [tab, setTab] = useState("Overview");
  const reloadMeta = useCallback(() => getJson<Meta>("/api/meta").then(setMeta).catch((e) => setErr(e.message)), []);
  useEffect(() => { reloadMeta(); }, []);
  const scope = useMemo<Scope>(() => {
    const season = query.get("season") || settings.season || meta?.default.season || "2026-27";
    const stype = query.get("stype") || settings.stype || meta?.default.stype || "preseason";
    const last_n = query.get("last_n") ? Number(query.get("last_n")) : null;
    return { season, stype, as_of: query.get("as_of") || null, last_n, mode: query.get("mode") || undefined } as Scope;
  }, [meta, settings.season, settings.stype, query.toString()]);
  useEffect(() => { window.scrollTo(0, 0); }, [route]);
  if (err) return <div className="page"><div className="err">Cannot reach the STRYKE API: {err}. Start it with <code>stryke/bin/stryke</code>.</div></div>;
  if (!meta) return <div className="page"><div className="spin">Starting STRYKE…</div></div>;
  const setScope = (p: Partial<Scope>) => {
    const q = new URLSearchParams(query);
    for (const [k, v] of Object.entries(p)) { if (v == null || v === "") q.delete(k); else q.set(k, String(v)); }
    window.location.hash = "#/" + route + (q.toString() ? "?" + q.toString() : "");
  };
  let body: React.ReactNode;
  const head = parts[0] || "";
  if (head === "" || head === "teams") {
    const tri = head === "" && settings.team ? settings.team : null;
    body = tri ? <TeamBoard meta={meta} tri={tri} scope={scope} /> : (
      <div><div className="page-h"><h1>Teams</h1><span className="muted">30 franchises by conference and division — click a logo</span></div><LeaguePicker meta={meta} selected={settings.team} /></div>
    );
  } else if (head === "team" && parts[1]) {
    body = <TeamBoard meta={meta} tri={parts[1].toUpperCase()} scope={scope} gid={query.get("game")} />;
  } else if (head === "player" && parts[1]) {
    body = <PlayerDetail meta={meta} pid={Number(parts[1])} scope={scope} tab={tab} setTab={setTab} />;
  } else if (head === "players") {
    body = <PlayersPage meta={meta} scope={scope} />;
  } else if (head === "games") {
    body = <GamesPage meta={meta} scope={scope} />;
  } else if (head === "game" && parts[1]) {
    body = <GamePage meta={meta} gid={parts[1]} />;
  } else if (head === "q2" && parts[1]) {
    body = <Q2Readiness meta={meta} gid={parts[1]} />;
  } else if (head === "pregame" && parts[1]) {
    body = <PregamePage meta={meta} gid={parts[1]} scope={scope} />;
  } else if (head === "live" && parts[1]) {
    body = <LivePage meta={meta} gid={parts[1]} scope={scope} />;
  } else if (head === "history") {
    body = <HistoryPage meta={meta} sub={parts[1] || "replay"} />;
  } else if (head === "readiness") {
    body = <ReadinessPage meta={meta} sub={parts[1] || "overview"} query={query} />;
  } else if (head === "learning") {
    body = <LearningPage meta={meta} scope={scope} />;
  } else if (head === "settings" && parts[1] === "methodology") {
    body = <MethodologyPage focus={parts[2]} />;
  } else if (head === "settings") {
    body = <SettingsPage meta={meta} reloadMeta={reloadMeta} />;
  } else {
    body = <div className="empty">Unknown route.</div>;
  }
  const showScopeBar = !["settings", "games", "game", "live", "pregame", "history", "readiness"].includes(head);
  return (
    <>
      <Nav meta={meta} route={route} scope={scope} />
      <div className="page">
        {showScopeBar && (
          <div className="toolbar" style={{ marginBottom: 12 }}>
            <span className="caps">Scope</span>
            <select value={`${scope.season}|${scope.stype}`} onChange={(e) => { const [season, stype] = e.target.value.split("|"); setScope({ season, stype }); }}>
              {meta.options.map((o) => <option key={o.season + o.stype} value={`${o.season}|${o.stype}`}>{o.label}</option>)}
            </select>
            <div className="seg">{[null, 3, 5, 10].map((n) => <button key={String(n)} className={(scope.last_n || null) === n ? "on" : ""} onClick={() => setScope({ last_n: n })}>{n ? `last ${n}` : "all games"}</button>)}</div>
            {scope.as_of && <><span className="tag projected">cutoff {scope.as_of}{(scope as any).mode ? ` · ${(scope as any).mode}` : ""}</span><input type="datetime-local" value={scope.as_of.slice(0, 16)} onChange={(e) => setScope({ as_of: e.target.value ? e.target.value + ":00-05:00" : null })} /><button className="btn sm" onClick={() => setScope({ as_of: null, mode: null } as any)}>clear</button></>}
            {!scope.as_of && <button className="btn sm" onClick={() => setScope({ as_of: `${meta.today_et}T12:00:00-05:00` })}>set point-in-time cutoff</button>}
            <span className="grow" />
            {scope.season === meta.default.season && scope.stype === meta.default.stype ? <span className="small dim">current competition per NBA calendar</span> : <span className="small stale">viewing {scope.season} {STYPE_LABEL[scope.stype]} — current is {meta.default.season} {STYPE_LABEL[meta.default.stype]}</span>}
          </div>
        )}
        {body}
      </div>
    </>
  );
}
