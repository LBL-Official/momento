import { useEffect, useState } from "react";
import { getJson, Meta } from "../api";
import { STYPE_LABEL } from "../format";
import { useSettings } from "../settings";

export function Nav({ meta, route, scope }: { meta: Meta | null; route: string; scope: { season: string; stype: string } }) {
  const [settings] = useSettings();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<{ pid: number; name: string; team: string; last_date: string }[]>([]);
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const h = setTimeout(() => getJson<{ players: any[] }>("/api/players/search", { q }).then((r) => setHits(r.players)).catch(() => setHits([])), 120);
    return () => clearTimeout(h);
  }, [q]);
  const items: [string, string][] = [["#/", "STRYKE"], ["#/teams", "Teams"], ["#/games", "Games"], ["#/players", "Players"], ["#/learning", "Learning"], ["#/history", "History"], ["#/readiness", "Readiness"]];
  const active = (h: string) => (h === "#/" ? route === "" || route.startsWith("team") : route.startsWith(h.slice(2)));
  return (
    <nav className="nav">
      <div className="nav-inner">
        {items.map(([h, l], i) => (
          <a key={h} href={h} className={"nav-item" + (active(h) ? " on" : "") + (i === 0 ? " brand" : "")}>{l}</a>
        ))}
        <span className="nav-scope dim">{scope.season} · {STYPE_LABEL[scope.stype] || scope.stype}{settings.team ? " · " + settings.team : ""}</span>
        <div className="grow" />
        <div className="nav-search">
          <input placeholder="Find a player" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && hits[0]) { window.location.hash = `#/player/${hits[0].pid}`; setQ(""); } if (e.key === "Escape") setQ(""); }} />
          {hits.length > 0 && q && (
            <div className="nav-hits">
              {hits.map((h) => (
                <a key={h.pid} href={`#/player/${h.pid}`} onClick={() => setQ("")}><img src={`/img/headshot/${h.pid}`} alt="" loading="lazy" /><span>{h.name}</span><span className="dim">{h.team}</span></a>
              ))}
            </div>
          )}
        </div>
        <a href="#/settings" className={"nav-item gear" + (route.startsWith("settings") ? " on" : "")} aria-label="Settings" title="Settings">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.6 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /></svg>
        </a>
      </div>
    </nav>
  );
}
