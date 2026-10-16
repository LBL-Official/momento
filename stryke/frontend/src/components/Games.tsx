import { useEffect, useMemo, useState } from "react";
import { getJson, Meta, Scope, scopeParams } from "../api";
import { fmt, STYPE_LABEL } from "../format";
import { TeamBoard } from "./TeamBoard";

export function GamesPage({ meta, scope }: { meta: Meta; scope: Scope }) {
  const [games, setGames] = useState<any[] | null>(null);
  const [day, setDay] = useState<string>(meta.today_et);
  useEffect(() => { getJson<{ games: any[] }>("/api/schedule", { season: scope.season, stype: scope.stype }).then((r) => setGames(r.games)); }, [scope.season, scope.stype]);
  const days = useMemo(() => Array.from(new Set((games || []).map((g) => g.date_et))).sort(), [games]);
  useEffect(() => { if (days.length && !days.includes(day)) { const next = days.find((d) => d >= meta.today_et) || days[days.length - 1]; setDay(next); } }, [days]);
  const list = (games || []).filter((g) => g.date_et === day);
  const idx = days.indexOf(day);
  const tm = (tri: string) => meta.teams.find((t) => t.tri === tri);
  return (
    <div>
      <div className="page-h"><h1>Games</h1><span className="muted">{scope.season} {STYPE_LABEL[scope.stype]}</span><span className="grow" />
        <div className="toolbar"><button className="btn sm" disabled={idx <= 0} onClick={() => setDay(days[idx - 1])}>‹</button><input type="date" value={day} onChange={(e) => setDay(e.target.value)} /><button className="btn sm" disabled={idx >= days.length - 1} onClick={() => setDay(days[idx + 1])}>›</button><button className="btn sm" onClick={() => setDay(days.find((d) => d >= meta.today_et) || day)}>today</button></div></div>
      {!games ? <div className="spin">Loading schedule…</div> : list.length === 0 ? <div className="empty">No games on {fmt.dateLong(day)} in this competition.</div> : (
        <div className="games-list">
          {list.map((g) => {
            const live = g.status === 2;
            const done = g.status === 3 || g.stored;
            const href = done ? `#/game/${g.gid}` : live ? `#/live/${g.gid}` : `#/pregame/${g.gid}`;
            return (
              <a key={g.gid} href={href} className="game-card">
                <div><div className="teams"><img src={`/img/logo/${g.away}`} alt="" />{tm(g.away)?.name || g.away}</div><div className="teams" style={{ marginTop: 4 }}><img src={`/img/logo/${g.home}`} alt="" />{tm(g.home)?.name || g.home}</div></div>
                <div><div className="score">{done || live ? g.away_pts ?? g.away_score ?? "" : ""}</div><div className="score" style={{ marginTop: 4 }}>{done || live ? g.home_pts ?? g.home_score ?? "" : ""}</div></div>
                <div className="st">{live ? <span className="tag live">LIVE · {g.status_text?.trim()}</span> : done ? <span>Final{g.stored ? " · reconstructed" : " · not yet ingested"}</span> : <span>{fmt.time(g.tip_utc)} ET · pregame</span>}<span className="dim">{g.arena}</span></div>
              </a>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function PregamePage({ meta, gid, scope }: { meta: Meta; gid: string; scope: Scope }) {
  const [g, setG] = useState<any>(null);
  useEffect(() => { getJson<{ games: any[] }>("/api/schedule", { season: scope.season, stype: scope.stype }).then((r) => setG(r.games.find((x) => x.gid === gid) || null)); }, [gid, scope.season, scope.stype]);
  if (!g) return <div className="spin">Loading game…</div>;
  const sc: Scope = { ...scope, as_of: g.tip_utc };
  return (
    <div>
      <div className="page-h"><h1>{g.away} @ {g.home}</h1><span className="muted">{fmt.dateLong(g.date_et)} · {fmt.time(g.tip_utc)} · {g.arena}</span><span className="tag projected">PREGAME</span><a className="btn sm" href={`#/q2/${g.gid}`}>Q2 readiness</a><span className="grow" /><span className="small dim">All statistics below use only games whose last event came before {fmt.time(g.tip_utc)} on {fmt.date(g.date_et)} (analysis cutoff = scheduled tip; games still in progress are excluded).</span></div>
      <div className="pregame">
        <div><TeamBoard meta={meta} tri={g.away} scope={sc} gid={gid} /></div>
        <div><TeamBoard meta={meta} tri={g.home} scope={sc} gid={gid} /></div>
      </div>
    </div>
  );
}

export function GamePage({ meta, gid }: { meta: Meta; gid: string }) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showEv, setShowEv] = useState(false);
  const [ev, setEv] = useState<any[] | null>(null);
  useEffect(() => { getJson<any>(`/api/games/${gid}`).then(setD).catch((e) => setErr(e.message)); }, [gid]);
  useEffect(() => { if (showEv && !ev) getJson<any>(`/api/games/${gid}`, { events: true }).then((x) => setEv(x.events)); }, [showEv]);
  if (err) return <div className="err">{err} — this game is not in the store yet. Run a sync from Settings.</div>;
  if (!d) return <div className="spin">Loading game…</div>;
  const g = d.game;
  const tm = (tri: string) => meta.teams.find((t) => t.tri === tri);
  const names = Object.fromEntries(d.players.map((p: any) => [String(p.pid), p.name_i]));
  const nm = (k: string) => (k || "").split("-").map((x) => names[x] || x).join(" · ");
  return (
    <div>
      <div className="live-h">
        <div><div className="teams" style={{ fontSize: 16, fontWeight: 600 }}><img src={`/img/logo/${g.away}`} alt="" style={{ width: 28, verticalAlign: "middle", marginRight: 8 }} /><a href={`#/team/${g.away}`}>{tm(g.away)?.city} {tm(g.away)?.name}</a></div><div className="score">{g.away_pts}</div></div>
        <div className="clock"><b>FINAL{g.periods > 4 ? ` / ${g.periods - 4}OT` : ""}</b>{fmt.dateLong(String(g.date))}<br /><span className="dim">{g.arena} · {g.n_possessions} possessions · engine {g.engine_version}</span></div>
        <div style={{ textAlign: "right" }}><div className="teams" style={{ fontSize: 16, fontWeight: 600, justifyContent: "flex-end" }}><a href={`#/team/${g.home}`}>{tm(g.home)?.city} {tm(g.home)?.name}</a><img src={`/img/logo/${g.home}`} alt="" style={{ width: 28, verticalAlign: "middle", marginLeft: 8 }} /></div><div className="score">{g.home_pts}</div></div>
      </div>
      <div className="cols c2" style={{ marginTop: 16 }}>
        {d.teams.map((t: any) => (
          <div key={t.team}>
            <div className="section-h"><h2>{t.team}</h2><span className="muted">{t.poss} possessions (feed) · {t.poss_formula} (formula) · ORtg {fmt.n(100 * t.pts / t.poss)} · q {t.q_pts}</span></div>
            <table className="t"><thead><tr><th className="l">Player</th><th>Pos</th><th>MIN</th><th>PTS</th><th>FG</th><th>3P</th><th>FT</th><th>REB</th><th>AST</th><th>TOV</th><th>PF</th><th>+/-</th><th className="l">On court</th></tr></thead><tbody>
              {d.players.filter((p: any) => p.team === t.team).map((p: any) => (
                <tr key={p.pid} className={p.min ? "" : "faint"}><td className="l"><a href={`#/player/${p.pid}`}>{p.name}</a>{p.starter ? " ●" : ""}</td><td>{p.pos || ""}</td><td>{fmt.n(p.min, 1)}{p.min_box != null && Math.abs(p.min - p.min_box) > 0.05 ? <span className="stale" title="box minutes differ"> *</span> : ""}</td>
                  {p.min ? <><td>{p.pts}</td><td>{p.fgm}-{p.fga}</td><td>{p.fg3m}-{p.fg3a}</td><td>{p.ftm}-{p.fta}</td><td>{p.oreb + p.dreb}</td><td>{p.ast}</td><td>{p.tov}</td><td>{p.pf}</td><td>{fmt.signed(p.pm, 0)}</td></> : <td colSpan={9} className="l dim">{p.dnp || p.status}</td>}
                  <td className="l"><Strip stints={p.stints} /></td></tr>
              ))}
            </tbody></table>
          </div>
        ))}
      </div>
      <div className="section"><div className="section-h"><h2>Lineup segments</h2><span className="muted">{d.segments.length} intervals with both fives constant</span></div>
        <div className="feed" style={{ maxHeight: 300 }}>{d.segments.map((s: any) => <div key={s.seg_idx} style={{ gridTemplateColumns: "120px 1fr 1fr 80px" }}><span className="dim">{fmt.elapsedQ(s.start_s)} → {fmt.elapsedQ(s.end_s)}</span><span>{g.away}: {nm(s.away_lineup)}</span><span>{g.home}: {nm(s.home_lineup)}</span><span className="num">{s.away_pts}-{s.home_pts}</span></div>)}</div></div>
      <div className="section"><div className="section-h"><h2>Possessions</h2><span className="muted">{d.possessions.length} · outcome, ending actor, points</span></div>
        <div className="feed" style={{ maxHeight: 320 }}>{d.possessions.map((p: any) => <div key={p.poss_idx} style={{ gridTemplateColumns: "60px 80px 50px 1fr 60px" }}><span className="dim">{fmt.elapsedQ(p.end_s)}</span><span>{p.off}</span><span>{p.pts}{p.pts_tech_def ? ` (${p.pts_tech_def} tech)` : ""}</span><span>{p.outcome} · {p.end_pid ? names[String(p.end_pid)] : "—"}{p.oreb ? ` · ${p.oreb} OREB` : ""}{p.fta ? ` · ${p.ftm}/${p.fta} FT` : ""}</span><span className="dim">{p.score_diff_start >= 0 ? "+" : ""}{p.score_diff_start}</span></div>)}</div></div>
      <div className="section"><div className="section-h"><h2>Events</h2><button className="btn sm" onClick={() => setShowEv((x) => !x)}>{showEv ? "hide" : `show all ${g.n_events}`}</button></div>
        {showEv && (ev ? <div className="feed" style={{ maxHeight: 420 }}>{ev.map((e: any) => <div key={e.action_number}><span className="dim">{fmt.elapsedQ(e.elapsed_s)}</span><span>{e.team || ""}</span><span>{e.description}</span><span className="dim">{e.score_away}-{e.score_home}</span></div>)}</div> : <div className="spin">Loading events…</div>)}</div>
    </div>
  );
}

function Strip({ stints }: { stints: string | null }) {
  const segs = (stints || "").split(";").filter(Boolean).map((s) => s.split("-").map(Number));
  const cells = Array.from({ length: 48 }, (_, m) => segs.some(([a, b]) => a < (m + 1) * 60 && b > m * 60));
  return <div className="strip" style={{ width: 150 }}>{cells.map((on, i) => <i key={i} className={(on ? "on" : "") + (i % 12 === 0 && i ? " q" : "")} />)}</div>;
}
