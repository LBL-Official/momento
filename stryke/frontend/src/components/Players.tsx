import { useEffect, useState } from "react";
import { getJson, Meta, Scope } from "../api";
import { fmt } from "../format";

export function PlayersPage({ meta, scope }: { meta: Meta; scope: Scope }) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<any[]>([]);
  const [a, setA] = useState<number | null>(null);
  const [b, setB] = useState<number | null>(null);
  const [cmp, setCmp] = useState<any>(null);
  useEffect(() => { if (q.trim().length < 2) { setRows([]); return; } const h = setTimeout(() => getJson<any>("/api/players/search", { q, limit: 30 }).then((r) => setRows(r.players)), 120); return () => clearTimeout(h); }, [q]);
  useEffect(() => { if (a && b) getJson<any>("/api/compare", { a, b, season: scope.season, stype: scope.stype, last_n: scope.last_n || undefined }).then(setCmp); else setCmp(null); }, [a, b, scope.season, scope.stype, scope.last_n]);
  const R = (k: string, lab: string, kind: "pct" | "n2" | "n1" | "signed" = "pct") => {
    const f = (x: any) => (x == null ? "—" : kind === "pct" ? fmt.pct(x) : kind === "n2" ? fmt.n(x, 2) : kind === "signed" ? fmt.signed(x) : fmt.n(x, 1));
    return <tr><td className="l">{lab}</td><td>{f(cmp.a.summary.rates?.[k])}</td><td>{f(cmp.b.summary.rates?.[k])}</td><td className="muted">{f(cmp.league?.[k])}</td></tr>;
  };
  return (
    <div>
      <div className="page-h"><h1>Players</h1><span className="muted">search, then open or compare two on the same scope</span></div>
      <input placeholder="Search by name…" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 320 }} />
      {rows.length > 0 && (
        <table className="t" style={{ marginTop: 10, maxWidth: 640 }}><thead><tr><th className="l">Player</th><th className="l">Team</th><th className="l">Last game</th><th>Compare</th></tr></thead><tbody>
          {rows.map((p) => <tr key={p.pid}><td className="l"><a href={`#/player/${p.pid}`}>{p.name}</a></td><td className="l">{p.team}</td><td className="l">{fmt.date(p.last_date)}</td><td><button className={"btn sm" + (a === p.pid ? " on" : "")} onClick={() => setA(p.pid)}>A</button> <button className={"btn sm" + (b === p.pid ? " on" : "")} onClick={() => setB(p.pid)}>B</button></td></tr>)}
        </tbody></table>
      )}
      {cmp && (
        <div className="section"><div className="section-h"><h2>Comparison</h2><span className="muted">{scope.season} {scope.stype} · same normalization</span></div>
          <table className="t" style={{ maxWidth: 720 }}><thead><tr><th className="l">Stat</th><th><a href={`#/player/${a}`}>{cmp.a.summary.name || a}</a></th><th><a href={`#/player/${b}`}>{cmp.b.summary.name || b}</a></th><th>League</th></tr></thead><tbody>
            <tr><td className="l">GP · MIN</td><td>{cmp.a.summary.rates?.gp} · {fmt.i(cmp.a.summary.rates?.min)}</td><td>{cmp.b.summary.rates?.gp} · {fmt.i(cmp.b.summary.rates?.min)}</td><td /></tr>
            {R("pts_min", "PTS/MIN", "n2")}{R("pts_75", "PTS/75", "n1")}{R("usg", "USG%")}{R("ts", "TS%")}{R("efg", "eFG%")}{R("tov_pct", "TOV%")}{R("ast_pct", "AST%")}{R("ftr", "FTr", "n2")}{R("fg3ar", "3PAr")}{R("on_net", "Net on", "signed")}{R("onoff_net", "On/off", "signed")}
            {["ra", "paint", "mid_short", "mid_long", "corner3", "atb3"].map((z) => <tr key={z}><td className="l">{cmp.a.profile.zones[z].label}: share · FG%</td><td>{fmt.pct0(cmp.a.profile.zones[z].fga_share)}% · {fmt.pct(cmp.a.profile.zones[z].fg)}</td><td>{fmt.pct0(cmp.b.profile.zones[z].fga_share)}% · {fmt.pct(cmp.b.profile.zones[z].fg)}</td><td className="muted">{fmt.pct0(cmp.a.profile.zones[z].league_share)}% · {fmt.pct(cmp.a.profile.zones[z].league_fg)}</td></tr>)}
          </tbody></table>
        </div>
      )}
    </div>
  );
}
