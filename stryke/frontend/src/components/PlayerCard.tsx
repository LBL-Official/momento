import { useState } from "react";
import { BoardPlayer, LineupPlayer, Rates, Team } from "../api";
import { fmt } from "../format";
import { Abbr } from "./Stat";
import { ShotMix } from "./ShotMix";

export function Headshot({ pid, name, className }: { pid: number; name?: string; className?: string }) {
  const [missing, setMissing] = useState(false);
  const initials = (name || "").split(" ").map((x) => x[0]).join("").slice(0, 2);
  return (
    <>
      {missing && <div className="noimg">{initials}</div>}
      <img src={`/img/headshot/${pid}`} alt={name || ""} className={(className || "") + (missing ? " missing" : "")} loading="lazy" onError={() => setMissing(true)} />
    </>
  );
}

function splitName(p: { name?: string | null; first_name?: string | null; last_name?: string | null }) {
  if (p.first_name && p.last_name) return [p.first_name, p.last_name];
  const parts = (p.name || "").split(" ");
  return [parts[0] || "", parts.slice(1).join(" ")];
}

const NA = <span className="val na">—</span>;
function Val({ v, kind }: { v: number | null | undefined; kind: "pct" | "n2" | "n1" | "signed" | "int" }) {
  if (v == null) return NA;
  const t = kind === "pct" ? fmt.pct(v, 1) : kind === "n2" ? fmt.n(v, 2) : kind === "n1" ? fmt.n(v, 1) : kind === "signed" ? fmt.signed(v, 1) : fmt.i(v);
  return <span className="val">{t}</span>;
}

export function StarterCard({ team, lp, bp, status, norm }: { team: Team; lp: LineupPlayer; bp?: BoardPlayer; status: string; norm: "min" | "75" | "100" }) {
  const [first, last] = splitName(bp || lp);
  const r: Rates | null = bp?.rates || null;
  const prodKey = norm === "min" ? "pts_min" : norm === "75" ? "pts_75" : "pts_100";
  const prodLab = norm === "min" ? "PTS/MIN" : norm === "75" ? "PTS/75" : "PTS/100";
  const out = lp.availability === "out";
  return (
    <div role="link" tabIndex={0} onClick={() => { window.location.hash = `#/player/${lp.pid}`; }} onKeyDown={(e) => { if (e.key === "Enter") window.location.hash = `#/player/${lp.pid}`; }} className={"card starter" + (out ? " out" : "")} style={{ ["--team" as any]: team.accent }}>
      <div className="card-img">
        <Headshot pid={lp.pid} name={lp.name} />
        <div className="card-slot">{lp.slot}{lp.pos_official && lp.pos_official !== lp.slot ? <small>listed {lp.pos_official}</small> : null}</div>
        {lp.jersey && <div className="card-num">#{lp.jersey}</div>}
        <div className="card-status">
          {out ? <span className="avail out">Out</span> : lp.availability === "questionable" ? <span className="avail questionable">Questionable</span> : null}
        </div>
      </div>
      <div className="card-name"><span className="first">{first}</span><span className="last">{last}</span></div>
      <div className="card-stats">
        <div><span className="lab"><Abbr id={prodKey} label={prodLab} /></span><Val v={r?.[prodKey]} kind={norm === "min" ? "n2" : "n1"} /></div>
        <div><span className="lab"><Abbr id="usg" label="USG%" /></span><Val v={r?.usg} kind="pct" /></div>
        <div><span className="lab"><Abbr id="ts" label="TS%" /></span><Val v={r?.ts} kind="pct" /></div>
        <div><span className="lab"><Abbr id="tov_pct" label="TOV%" /></span><Val v={r?.tov_pct} kind="pct" /></div>
        <div><span className="lab"><Abbr id="on_ortg" label="ORtg on" /></span><Val v={r?.on_ortg} kind="n1" /></div>
      </div>
      <ShotMix zones={bp?.shot_mix?.zones} fga={bp?.shot_mix?.fga} />
      <div className="card-foot">
        <span className="num">{bp?.gp ?? 0} GP · {fmt.n(bp?.mpg, 1)} MPG</span>
        <span className="grow" />
        {status === "OFFICIAL" ? <span className="num">{fmt.n(lp.exp_min, 1)} min</span> : status === "SEASON" ? <span className="num">{lp.starts} starts</span> : <span className="num" title="recency-weighted start rate">{fmt.pct0(lp.start_rate_w)}% starts</span>}
      </div>
    </div>
  );
}

export function BenchCard({ team, lp, bp, status, norm }: { team: Team; lp: LineupPlayer; bp?: BoardPlayer; status: string; norm: "min" | "75" | "100" }) {
  const [first, last] = splitName(bp || lp);
  const r = bp?.rates || null;
  const prodKey = norm === "min" ? "pts_min" : norm === "75" ? "pts_75" : "pts_100";
  const prodLab = norm === "min" ? "PTS/MIN" : norm === "75" ? "PTS/75" : "PTS/100";
  const out = lp.availability === "out" || lp.availability === "dnp";
  const minLab = status === "OFFICIAL" ? "MIN" : "xMIN";
  const minVal = status === "OFFICIAL" ? lp.min : lp.exp_min;
  return (
    <div role="link" tabIndex={0} onClick={() => { window.location.hash = `#/player/${lp.pid}`; }} onKeyDown={(e) => { if (e.key === "Enter") window.location.hash = `#/player/${lp.pid}`; }} className={"card bench" + (out ? " out" : "")} style={{ ["--team" as any]: team.accent }}>
      <div className="card-img">
        <Headshot pid={lp.pid} name={lp.name} />
        {lp.rank != null ? <div className="card-rank">B{lp.rank}</div> : <div className="card-rank">{lp.availability === "out" ? "OUT" : "DNP"}</div>}
      </div>
      <div className="body">
        <div className="card-name row"><span className="grow" style={{ minWidth: 0 }}><span className="first">{first}{lp.jersey ? ` · #${lp.jersey}` : ""}</span><span className="last">{last}</span></span>
          {lp.availability === "questionable" && <span className="avail questionable">Q</span>}</div>
        <div className="card-stats">
          <div><span className="lab"><Abbr id={prodKey} label={prodLab} /></span><Val v={r?.[prodKey]} kind={norm === "min" ? "n2" : "n1"} /></div>
          <div><span className="lab"><Abbr id="usg" label="USG%" /></span><Val v={r?.usg} kind="pct" /></div>
          <div><span className="lab"><Abbr id="ts" label="TS%" /></span><Val v={r?.ts} kind="pct" /></div>
          <div><span className="lab">{status === "OFFICIAL" ? minLab : <Abbr id="exp_min" label={minLab} />}</span><Val v={minVal} kind="n1" /></div>
        </div>
      </div>
    </div>
  );
}
