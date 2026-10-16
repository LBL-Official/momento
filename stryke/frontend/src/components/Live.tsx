import { useEffect, useRef, useState } from "react";
import { getJson, Meta, Scope } from "../api";
import { fmt } from "../format";
import { useSettings } from "../settings";

export function LivePage({ meta, gid, scope }: { meta: Meta; gid: string; scope: Scope }) {
  const [s] = useSettings();
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const es = useRef<EventSource | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () => getJson<any>(`/api/live/${gid}`).then((x) => { if (alive) { setD(x); setErr(null); } }).catch((e) => alive && setErr(e.message));
    load();
    try {
      es.current = new EventSource(`/api/live/${gid}/stream?interval=${s.liveRefreshS}`);
      es.current.onmessage = (ev) => { try { const x = JSON.parse(ev.data); if (alive && x && x.state) setD(x); } catch { /* ignore */ } };
      es.current.onerror = () => { /* fall back to polling */ };
    } catch { /* no SSE */ }
    const h = setInterval(() => { setTick((t) => t + 1); if (!es.current || es.current.readyState === 2) load(); }, s.liveRefreshS * 1000);
    return () => { alive = false; clearInterval(h); es.current?.close(); };
  }, [gid, s.liveRefreshS]);
  if (err) return <div className="err">{err}</div>;
  if (!d) return <div className="spin">Connecting to live feed…</div>;
  const st = d.state;
  const g = d.game;
  const tm = (tri: string) => meta.teams.find((t) => t.tri === tri);
  const age = d.fetched_at ? Math.round((Date.now() - new Date(d.fetched_at).getTime()) / 1000) : null;
  const stale = age != null && age > 45;
  const side = (tri: string) => {
    const t = st.teams[tri];
    const on = (t?.oncourt || []).map((pid: number) => d.players.find((p: any) => p.pid === pid)).filter(Boolean);
    return (
      <div>
        <div className="section-h"><h2>{tm(tri)?.name} on court</h2><span className="muted">{t?.bonus ? "in bonus · " : ""}{t?.timeouts} TO</span></div>
        <div className="oncourt">{on.map((p: any) => <a key={p.pid} href={`#/player/${p.pid}`} className="p"><img src={`/img/headshot/${p.pid}`} alt="" /><b>{p.name_i}</b><span className="num">{fmt.n(p.min, 1)} min · {p.pts} pts · {p.pf} PF</span><br /><span className="num dim">USG {fmt.pct(p.usg)} · TS {fmt.pct(p.ts)}</span></a>)}</div>
        <table className="t" style={{ marginTop: 10 }}><thead><tr><th className="l">Player</th><th>MIN</th><th>PTS</th><th>FGA</th><th>PTS/MIN</th><th>USG%</th><th>TS%</th><th>PF</th><th>Rim</th><th>Paint</th><th>Mid</th><th>3</th><th>Szn USG%</th></tr></thead><tbody>
          {d.players.filter((p: any) => p.team === tri && p.min > 0).sort((a: any, b: any) => b.min - a.min).map((p: any) => <tr key={p.pid} className={(t?.oncourt || []).includes(p.pid) ? "" : "faint"}><td className="l"><a href={`#/player/${p.pid}`}>{p.name_i}</a></td><td>{fmt.n(p.min, 1)}</td><td>{p.pts}</td><td>{p.fga}</td><td>{fmt.n(p.pts_min, 2)}</td><td>{fmt.pct(p.usg)}</td><td>{fmt.pct(p.ts)}</td><td>{p.pf}</td><td>{p.zones?.ra || 0}</td><td>{p.zones?.paint || 0}</td><td>{(p.zones?.mid_short || 0) + (p.zones?.mid_long || 0)}</td><td>{(p.zones?.corner3 || 0) + (p.zones?.atb3 || 0)}</td><td className="muted">{fmt.pct(p.season_usg)}</td></tr>)}
        </tbody></table>
      </div>
    );
  };
  return (
    <div>
      <div className="live-h">
        <div><div style={{ fontSize: 16, fontWeight: 600 }}><img src={`/img/logo/${g.away}`} alt="" style={{ width: 28, verticalAlign: "middle", marginRight: 8 }} /><a href={`#/team/${g.away}`}>{tm(g.away)?.city} {tm(g.away)?.name}</a></div><div className="score">{st.teams[g.away]?.score}</div></div>
        <div className="clock"><b>{st.status === 3 ? "FINAL" : `${st.period <= 4 ? "Q" + st.period : "OT" + (st.period - 4)} ${fmt.clock(st.clock_s)}`}</b>{st.status_text}<br /><span className={stale ? "stale" : "dim"}>feed {fmt.time(d.fetched_at)} · {age != null ? `${age}s ago` : ""}{stale ? " · STALE" : ""} · {d.source}</span></div>
        <div style={{ textAlign: "right" }}><div style={{ fontSize: 16, fontWeight: 600 }}><a href={`#/team/${g.home}`}>{tm(g.home)?.city} {tm(g.home)?.name}</a><img src={`/img/logo/${g.home}`} alt="" style={{ width: 28, verticalAlign: "middle", marginLeft: 8 }} /></div><div className="score">{st.teams[g.home]?.score}</div></div>
      </div>
      <p className="mini" style={{ marginTop: 8 }}>Current-game statistics are reconstructed from the live play-by-play ({d.n_events} events, {d.n_possessions} possessions so far); the "Szn" column is the {scope.season} {scope.stype} value before this game, never including it. The liveData feed lags the broadcast by roughly 10–40 s; sub-second accuracy is not available.</p>
      <div className="cols c2" style={{ marginTop: 12 }}>{side(g.away)}{side(g.home)}</div>
      <div className="section"><div className="section-h"><h2>Current lineup stint</h2><span className="muted">since {fmt.elapsedQ(d.current_segment?.start_s)} · {d.current_segment ? `${d.current_segment.away_pts}-${d.current_segment.home_pts} in the stint` : ""}</span></div>
        <div className="cols c2"><div>{g.away}: {(d.current_segment?.away_lineup || "").split("-").map((x: string) => d.names?.[x] || x).join(" · ")}</div><div>{g.home}: {(d.current_segment?.home_lineup || "").split("-").map((x: string) => d.names?.[x] || x).join(" · ")}</div></div></div>
      <div className="section"><div className="section-h"><h2>Possession & event timeline</h2><span className="muted">latest first</span></div>
        <div className="feed" style={{ maxHeight: 360 }}>{[...d.recent_events].reverse().map((e: any) => <div key={e.action_number}><span className="dim">{fmt.elapsedQ(e.elapsed_s)}</span><span>{e.team || ""}</span><span>{e.description}</span><span className="dim">{e.score_away}-{e.score_home}</span></div>)}</div></div>
    </div>
  );
}
