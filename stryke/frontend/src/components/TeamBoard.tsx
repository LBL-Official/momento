import { useEffect, useMemo, useState } from "react";
import { Board, getJson, Meta, scopeParams, Scope } from "../api";
import { fmt, STYPE_LABEL } from "../format";
import { useSettings } from "../settings";
import { BenchCard, StarterCard } from "./PlayerCard";
import { LeaguePicker } from "./LeaguePicker";

export function TeamBoard({ meta, tri, scope, gid }: { meta: Meta; tri: string; scope: Scope; gid?: string | null }) {
  const [board, setBoard] = useState<Board | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [settings] = useSettings();
  const [pick, setPick] = useState(false);
  useEffect(() => {
    setErr(null);
    getJson<Board>(`/api/teams/${tri}/board`, { ...scopeParams(scope), game: gid || undefined }).then(setBoard).catch((e) => setErr(e.message));
  }, [tri, scope.season, scope.stype, scope.as_of, scope.last_n, gid]);
  const byPid = useMemo(() => new Map((board?.players || []).map((p) => [p.pid, p])), [board]);
  if (err) return <div className="err">{err}</div>;
  if (!board) return <div className="spin">Loading {tri}…</div>;
  const t = board.team;
  const lu = board.lineup;
  const g = board.game;
  const opp = g ? (g.home === tri ? g.away : g.home) : null;
  const statusCls = lu.status.toLowerCase();
  const others = board.players.filter((p) => !lu.starters.some((s) => s.pid === p.pid) && !lu.bench.some((b) => b.pid === p.pid));
  const modeLabel = board.mode === "completed" ? "Official lineup" : board.mode === "live" ? "Live game" : board.mode === "upcoming" ? "Next game" : "Season rotation";
  return (
    <div style={{ ["--team" as any]: t.accent }}>
      <div className="team-h">
        <img src={`/img/logo/${t.tri}`} alt="" />
        <div>
          <h1>{t.city} {t.name}</h1>
          <div className="sub">
            <span>{t.conf} · {t.div}</span>
            <span>{scope.season} {STYPE_LABEL[scope.stype] || scope.stype}</span>
            {board.team_summary.games ? <span className="num">{board.team_summary.wins}-{(board.team_summary.games || 0) - (board.team_summary.wins || 0)} · ORtg {fmt.n(board.team_summary.ortg)} · DRtg {fmt.n(board.team_summary.drtg)} · Net {fmt.signed(board.team_summary.net)} · Pace {fmt.n(board.team_summary.pace)}</span> : <span>No games in this competition yet</span>}
            <button className="btn sm" onClick={() => setPick((x) => !x)}>{pick ? "Hide teams" : "Switch team"}</button>
          </div>
        </div>
        <div className="right">
          {g ? (
            <>
              <div>{modeLabel}: <b>{g.away} @ {g.home}</b> · {fmt.dateLong(g.date_et)}{g.tip_utc ? " · " + fmt.time(g.tip_utc) : ""}</div>
              <div>{board.mode === "completed" ? <a href={`#/game/${g.gid}`}><b>{g.away === tri ? "" : ""}Box & possessions →</b></a> : board.mode === "live" ? <a href={`#/live/${g.gid}`} className="tag live">LIVE →</a> : <a href={`#/pregame/${g.gid}`}>Pregame view →</a>}</div>
            </>
          ) : <div>{modeLabel}</div>}
        </div>
      </div>
      {pick && <div style={{ marginBottom: 18 }}><LeaguePicker meta={meta} selected={tri} compact onPick={(tt) => { setPick(false); window.location.hash = `#/team/${tt.tri}`; }} /></div>}
      <div className="board-h">
        <h2>Starting five</h2>
        <span className={"tag " + statusCls}>{lu.status}</span>
        {lu.attribution && <span className="small muted">per {lu.attribution.author}{lu.attribution.at ? " · " + fmt.time(lu.attribution.at) : ""}</span>}
        {lu.status === "PROJECTED" && lu.confidence != null && <span className="small muted num">confidence {fmt.pct0(lu.confidence)}%</span>}
        {lu.nontraditional && <span className="small stale">non-traditional lineup: slots are a best fit</span>}
        <span className="grow" />
        <span className="small dim">{lu.evidence?.games_in_scope != null ? `${lu.evidence.games_in_scope} games of evidence` : ""}{lu.evidence?.prior?.length ? ` · blended with ${lu.evidence.prior.map((p: any) => `${p.season} ${p.stype} (${p.games})`).join(", ")} at ${fmt.pct0(lu.evidence.weight_current)}% current` : ""}</span>
      </div>
      {lu.starters.length === 5 ? (
        <div className="starters">
          {lu.starters.map((s) => <StarterCard key={s.pid} team={t} lp={s} bp={byPid.get(s.pid)} status={lu.status} norm={settings.norm} />)}
        </div>
      ) : <div className="empty">No lineup evidence for {t.tri} in {scope.season} {STYPE_LABEL[scope.stype]}.</div>}
      <div className="board-h" style={{ marginTop: 18 }}>
        <h2>Bench rotation</h2>
        <span className="small dim">{lu.status === "OFFICIAL" ? "ordered by first entry" : "ordered by expected minutes, then median first entry"}</span>
      </div>
      <div className="bench">
        {lu.bench.map((b) => <BenchCard key={b.pid} team={t} lp={b} bp={byPid.get(b.pid)} status={lu.status} norm={settings.norm} />)}
      </div>
      {others.length > 0 && (
        <div className="others">
          <div className="board-h"><h2>Also on roster in scope</h2><span className="small dim">appeared on a boxscore but not in the current rotation evidence</span></div>
          <div className="bench">{others.map((p) => <BenchCard key={p.pid} team={t} lp={{ pid: p.pid, name: p.name, name_i: p.name_i, jersey: p.jersey, rank: null, availability: p.gp ? "roster" : "dnp", exp_min: p.l10_min ?? undefined }} bp={p} status="ROSTER" norm={settings.norm} />)}</div>
        </div>
      )}
      <div className="board-note">
        {lu.status === "OFFICIAL" && <><b>Official.</b> Starters and positions as recorded on the NBA boxscore; bench order is the order players first entered. </>}
        {lu.status === "CONFIRMED" && <><b>Confirmed.</b> Starting five reported by {lu.attribution?.author} ({lu.attribution?.headline}). Positions are STRYKE's slot assignment from positions the NBA has listed for each player. </>}
        {lu.status === "EXPECTED" && <><b>Expected, not confirmed.</b> Reported by {lu.attribution?.author}. </>}
        {lu.status === "PROJECTED" && <><b>Projected, not confirmed.</b> Score = 0.55 × recency-weighted start rate + 0.25 × L5 minutes/34 + 0.20 × early-Q1 entry share; players reported OUT are removed, QUESTIONABLE × 0.6. Back-tested on 2025-26: {lu.validation ? `${fmt.pct0(lu.validation.per_starter_accuracy[0])}–${fmt.pct0(lu.validation.per_starter_accuracy[1])}% of starters, ${fmt.pct0(lu.validation.all_five_accuracy[0])}–${fmt.pct0(lu.validation.all_five_accuracy[1])}% complete fives.` : ""} </>}
        {lu.status === "SEASON" && <><b>Season rotation.</b> The five with the most starts in this competition; bench by minutes per roster game. Pick a game under Games for an official lineup. </>}
        Card statistics are {scope.last_n ? `the last ${scope.last_n} games` : "the full"} {scope.season} {STYPE_LABEL[scope.stype]?.toLowerCase()} sample{scope.as_of ? ` before ${fmt.time(scope.as_of)} ${fmt.date(scope.as_of.slice(0, 10))}` : ""}; — means no attempts or no minutes.
        {lu.news?.available && (lu.news.items?.length ? <> News feed ({lu.news.generated_at ? fmt.time(lu.news.generated_at) : ""}): {lu.news.items.slice(0, 3).map((i: any, k: number) => <span key={k}>{k ? " · " : ""}{i.headline} <span className="dim">({i.author})</span></span>)}</> : null)}
      </div>
    </div>
  );
}
