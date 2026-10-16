// Tabs 4–9 of the Advanced Stats interface.
import { useEffect, useState } from "react";
import { getJson, Scope, scopeParams } from "../../api";
import { Info, Q, useDefs } from "./FeatureInfo";
import { Bars, Dots, LineChart, Matrix, fmt3, pct } from "./charts";
import { Insufficient, Section, Ctx, View } from "./AdvancedStats";

const ORIGIN_NAME: Record<string, string> = { period_start: "period start", after_made_fg: "after made FG", def_rebound: "defensive rebound", live_tov: "live-ball TOV", dead_tov: "dead-ball TOV", after_ft: "after free throws", other: "other" };

// ------------------------------------------------------------------ Tab 4 — Efficiency Lab
export function EfficiencyLab({ d, view, compare }: { d: any; view: View; compare: any }) {
  const xs = d.xsv; const ta = d.tacr; const poe = d.poe;
  return (
    <>
      <div className="acards">
        {[{ id: "xsv", label: "Expected pts / shot (quality)", v: xs.unsupported ? "—" : fmt3(xs.xpts_per_fga_quality), s: xs.unsupported ? xs.reason : `conversion spec ${fmt3(xs.xpts_per_fga_conversion)} · league surface ${fmt3(xs.xpts_per_fga_league_surface)}`, q: xs.quality },
          { id: "xsv", label: "Actual pts / shot", v: xs.unsupported ? "—" : fmt3(xs.actual_pts_per_fga), s: `FG ${pct(xs.fg_pct)} · expected FG ${pct(xs.expected_fg_quality)}`, q: xs.quality },
          { id: "csmr", label: "Contextual residual", v: d.csmr.unsupported ? "—" : fmt3(view.estimate === "raw" ? d.csmr.per_fga : d.csmr.per_fga_shrunk), s: d.csmr.unsupported ? "" : `per FGA · total ${fmt3(d.csmr.total_points_above_expected, 1)} pts · 90% [${fmt3(d.csmr.boot_lo)}, ${fmt3(d.csmr.boot_hi)}]`, q: d.csmr.quality },
          { id: "fgi", label: "Foul-generation efficiency", v: fmt3(d.fgi.trips_per_100_poss, 1), s: `trips per 100 poss · ${d.fgi.and_ones} and-ones · FT ${pct(d.fgi.ft_pct_shrunk)} · ${pct(d.fgi.bonus?.share_in_bonus)} of trips in the bonus`, q: d.fgi.quality },
          { id: "scev", label: "Second-chance value", v: d.scev.unsupported ? "—" : fmt3(d.scev.observed_pts_after_oreb, 2), s: d.scev.unsupported ? d.scev.reason : `pts after own OREB (n ${d.scev.n}) · shrunk ${fmt3(d.scev.expected_pts_after_oreb, 2)} · league ${fmt3(d.scev.league_mean, 2)} · putback ${pct(d.scev.putback_rate, 0)}`, q: d.scev.quality },
          { id: "orrp", label: "Offensive rebound efficiency", v: pct(d.orrp.player_share_of_team_oreb_on, 1), s: `share of team live OREB on court · ${d.orrp.player_credited_oreb} credited · team live ORRP ${pct(d.orrp.orrp_live)}`, q: d.orrp.quality },
          { id: "tacr", label: "Tempo-adjusted creation", v: ta.unsupported ? "—" : fmt3(ta.tacr_per_100_poss, 1), s: ta.unsupported ? ta.reason : `expected pts per 100 poss on court · ${fmt3(ta.tacr_per_off_min, 2)} per off min · actual ${fmt3(ta.actual_per_100_poss, 1)}`, q: ta.quality },
          { id: "tsm", label: "Turnover severity", v: fmt3(d.tsm.expected_opponent_pts_per_tov, 2), s: `expected opponent pts per TOV · ${d.tsm.n_turnovers} TOV · live ${pct(d.tsm.live_share, 0)} · ${fmt3(d.tsm.tov_per_100_poss, 1)} per 100`, q: d.tsm.quality }].map((c, i) => (
          <div key={i} className="acard"><div className="acard-l"><Info id={c.id} model={d.bundle?.bundle_id}>{c.label}</Info><Q q={c.q} /></div><div className="acard-v num">{c.v}</div><div className="mini">{c.s}</div></div>))}
      </div>
      <div className="cols c2">
        <Section title={<Info id="poe">Possession-origin efficiency</Info>} note="team PPP while on court by how the possession began · shrunk toward the league PPP for that origin · player share of attempts">
          <table className="t"><thead><tr><th className="l">origin</th><th>n</th><th>share</th><th>PPP</th><th>league</th><th>dur (s)</th><th>FGA/poss</th><th>TOV</th><th>OREB</th><th>3PA share</th><th>player FGA share</th><th>player pts/poss</th></tr></thead>
            <tbody>{Object.entries(poe.origins).map(([o, v]: any) => <tr key={o}><td className="l">{ORIGIN_NAME[o] || o}</td><td>{v.n}</td><td>{pct(v.share, 0)}</td><td>{fmt3(view.estimate === "raw" ? v.ppp_raw : v.ppp_shrunk, 3)}</td><td className="dim">{fmt3(v.league_ppp, 3)}</td><td>{fmt3(v.duration_s, 1)}</td><td>{fmt3(v.fga_rate, 2)}</td><td>{pct(v.tov_rate, 0)}</td><td>{pct(v.oreb_rate, 0)}</td><td>{pct(v.three_share, 0)}</td><td>{pct(v.player_fga_share)}</td><td>{fmt3(v.player_pts_per_poss, 2)}</td></tr>)}</tbody></table>
        </Section>
        <Section title={<Info id="tsm">Turnover classification & severity</Info>} note={d.tsm.severity_definition}>
          <Bars horizontal items={Object.entries(d.tsm.type_probs).filter(([k]) => (d.tsm.type_counts[k] || 0) > 0 || true).map(([k, v]: any) => ({ label: `${k.replace(/_/g, " ")} (${d.tsm.type_counts[k] || 0})`, value: v, sub: "" }))} format={(v) => (v * 100).toFixed(1) + "%"} />
          <div className="mini">severity (expected opponent points on the next possession): {Object.entries(d.tsm.severity_by_type).map(([k, v]: any) => `${k.replace(/_/g, " ")} ${fmt3(v, 2)}`).join(" · ")} · overall {fmt3(d.tsm.severity_overall, 2)} · {d.tsm.note}</div>
        </Section>
      </div>
      <div className="cols c2">
        <Section title={<Info id="fgi">Foul generation detail</Info>} note="trips reconstructed from free-throw sequences; a shooting foul on an attempt is one trip">
          <div className="kv"><div><span className="dim">trips</span><b>{d.fgi.trips}</b></div><div><span className="dim">FTA / FTM</span><b>{d.fgi.fta} / {d.fgi.ftm}</b></div><div><span className="dim">FTA per trip</span><b>{fmt3(d.fgi.fta_per_trip, 2)}</b></div><div><span className="dim">trips per FGA+trip</span><b>{pct(d.fgi.trips_per_fga_plus_trip)}</b></div><div><span className="dim">and-one rate / FGM</span><b>{pct(d.fgi.and_one_rate_per_fgm)}</b></div><div><span className="dim">expected FT points</span><b>{fmt3(d.fgi.expected_ft_points, 1)}</b></div><div><span className="dim">trips in bonus</span><b>{d.fgi.bonus?.trips_in_bonus} / {d.fgi.bonus?.trips_total}</b></div><div><span className="dim">technical / flagrant trips</span><b>{d.fgi.technical_or_flagrant_trips}</b></div><div><span className="dim">team trips on court</span><b>{d.fgi.team_trips_while_on} ({d.fgi.team_trips_unassigned} unassigned)</b></div></div>
        </Section>
        <Section title={<Info id="scev">Second-chance detail</Info>} note={d.scev.unsupported ? d.scev.reason : d.scev.note}>
          {d.scev.unsupported ? <Insufficient reason={d.scev.reason} /> : <>
            <div className="kv"><div><span className="dim">continuations</span><b>{d.scev.n}</b></div><div><span className="dim">pts after OREB</span><b>{fmt3(d.scev.observed_pts_after_oreb, 2)}</b></div><div><span className="dim">90% CI</span><b>[{fmt3(d.scev.boot_lo, 2)}, {fmt3(d.scev.boot_hi, 2)}]</b></div><div><span className="dim">remaining time</span><b>{fmt3(d.scev.mean_remaining_s, 1)} s</b></div><div><span className="dim">putback rate</span><b>{pct(d.scev.putback_rate, 0)}</b></div><div><span className="dim">2nd continuation</span><b>{pct(d.scev.second_continuations_share, 0)}</b></div></div>
            <Bars items={Object.entries(d.scev.next_shot_zone_mix).map(([k, v]: any) => ({ label: k, value: v }))} format={(v) => (v * 100).toFixed(0) + "%"} height={110} />
          </>}
        </Section>
      </div>
      {compare && <Section title="Comparison" note="same scope and filters"><table className="t"><thead><tr><th className="l">metric</th><th>this player</th><th>comparison</th></tr></thead><tbody>
        {[["xPTS/FGA quality", xs.xpts_per_fga_quality, compare.xsv?.xpts_per_fga_quality], ["actual pts/FGA", xs.actual_pts_per_fga, compare.xsv?.actual_pts_per_fga], ["CSMR shrunk", d.csmr.per_fga_shrunk, compare.csmr?.per_fga_shrunk], ["SSS", d.sss.surplus_per_fga, compare.sss?.surplus_per_fga], ["trips /100", d.fgi.trips_per_100_poss, compare.fgi?.trips_per_100_poss], ["TOV /100", d.tsm.tov_per_100_poss, compare.tsm?.tov_per_100_poss], ["TACR /100", ta.tacr_per_100_poss, compare.tacr?.tacr_per_100_poss]].map(([l, a, b]: any) => <tr key={l}><td className="l">{l}</td><td>{fmt3(a)}</td><td>{fmt3(b)}</td></tr>)}</tbody></table></Section>}
    </>
  );
}

// ------------------------------------------------------------------ Tab 5 — Lineup & Teammate Intelligence
export function LineupLab({ d, view, pid, scope, setCtx }: { d: any; view: View; pid: number; scope: Scope; setCtx: (f: (c: Ctx) => Ctx) => void }) {
  const lie = d.lie; const tsmi = d.tsmi; const ore = d.ore;
  const [teamLie, setTeamLie] = useState<any>(null);
  useEffect(() => { if (d.team) getJson<any>(`/api/features/team/${d.team}/lie`, scopeParams(scope)).then(setTeamLie).catch(() => setTeamLie(null)); }, [d.team, scope.season, scope.stype, scope.as_of]);
  const players = teamLie?.players || [];
  const pairIdx: Record<string, any> = {};
  for (const p of teamLie?.pairs || []) pairIdx[`${p.pair[0]}-${p.pair[1]}`] = p;
  const top = players.slice(0, 9);
  return (
    <>
      <div className="cols c2">
        <Section title={<Info id="ore">Most frequent five-man lineups</Info>} note="possessions · minutes · shot-attempt entropy (1 = balanced) · credited-terminal coverage">
          <table className="t"><thead><tr><th className="l">lineup</th><th>poss</th><th>min</th><th>H(FGA)</th><th>H(terminal)</th><th>H(pts)</th><th>coverage</th><th>team-attributed</th></tr></thead>
            <tbody>{(ore.lineups || []).map((l: any) => <tr key={l.lineup}><td className="l">{l.names.map((n: string) => (n || "").split(" ").slice(-1)[0]).join(" · ")}</td><td>{l.poss}</td><td>{fmt3(l.minutes, 0)}</td><td>{fmt3(l.entropy_fga)}</td><td>{fmt3(l.entropy_terminal)}</td><td>{fmt3(l.entropy_pts)}</td><td>{pct(l.terminal_coverage, 0)}</td><td>{pct(l.team_attributed_share, 0)}</td></tr>)}</tbody></table>
          <div className="mini">{ore.note}</div>
        </Section>
        <Section title={<Info id="lie" n={lie.n_poss}>Lineup interaction effects</Info>} note={lie.unsupported ? lie.reason : `ridge regression on ${lie.n_poss} team possessions · per-100 effects with 90% game-bootstrap intervals · ${lie.note}`}>
          {lie.unsupported ? <Insufficient reason={lie.reason} /> : <>
            {lie.player && <div className="kv"><div><span className="dim">own offence effect /100</span><b>{(lie.player.offence.per_100 >= 0 ? "+" : "") + fmt3(lie.player.offence.per_100, 1)} <span className="dim">[{fmt3(lie.player.offence.lo, 1)}, {fmt3(lie.player.offence.hi, 1)}]</span></b></div><div><span className="dim">own defence allowed /100</span><b>{(lie.player.defence_allowed.per_100 >= 0 ? "+" : "") + fmt3(lie.player.defence_allowed.per_100, 1)} <span className="dim">[{fmt3(lie.player.defence_allowed.lo, 1)}, {fmt3(lie.player.defence_allowed.hi, 1)}]</span></b></div><div><span className="dim">team baseline /100</span><b>{fmt3(lie.team_baseline_per_100, 1)}</b></div></div>}
            <Dots items={(lie.pairs || []).slice(0, 10).map((p: any) => ({ label: p.names.filter((n: string) => n !== lie.player?.name).map((n: string) => (n || "").split(" ").slice(-1)[0]).join(" + ") || p.names.join(" + "), value: p.interaction.per_100, lo: p.interaction.lo, hi: p.interaction.hi, n: p.poss }))} refValue={0} refLabel="additive" format={(v) => (v >= 0 ? "+" : "") + v.toFixed(1)} />
          </>}
        </Section>
      </div>
      {top.length > 1 && <Section title={<Info id="lie">Pairwise interaction matrix (team)</Info>} note="offence pair interactions per 100 possessions beyond additive player effects; blank = fewer than 150 shared possessions (shrunk to 0)">
        <Matrix rows={top.map((p: any) => (p.name || "").split(" ").slice(-1)[0])} cols={top.map((p: any) => (p.name || "").split(" ").slice(-1)[0])} values={top.map((a: any) => top.map((b: any) => a.pid === b.pid ? null : (pairIdx[`${Math.min(a.pid, b.pid)}-${Math.max(a.pid, b.pid)}`]?.interaction.per_100 ?? null)))} format={(v) => (v >= 0 ? "+" : "") + v.toFixed(1)} rowLabel="pair" />
      </Section>}
      <div className="cols c2">
        <Section title={<Info id="tsmi">Teammate shot-mix influence</Info>} note="zone-mix deltas (teammate on − off), JSD/ln2, Δ expected shot value · min 40 attempts per state">
          <table className="t"><thead><tr><th className="l">teammate</th><th>n on / off</th><th>rim share on→off</th><th>3PA share on→off</th><th>pull-up share</th><th>Δ xSV</th><th>JSD</th><th /></tr></thead>
            <tbody>{(tsmi.teammates || []).filter((m: any) => view.quality === "all" || (view.quality === "moderate" ? m.quality !== "low" : m.quality === "high")).map((m: any) => <tr key={m.teammate}><td className="l">{m.name}</td><td>{m.n_on} / {m.n_off}</td><td>{pct(m.rim_share_on, 0)} → {pct(m.rim_share_off, 0)}</td><td>{pct(m.three_share_on, 0)} → {pct(m.three_share_off, 0)} <span className="dim">[{fmt3((m.three_share_delta_lo ?? 0) * 100, 0)}, {fmt3((m.three_share_delta_hi ?? 0) * 100, 0)} pp]</span></td><td>{pct(m.pullup_share_on, 0)} → {pct(m.pullup_share_off, 0)}</td><td className={(m.delta_xsv ?? 0) >= 0 ? "pos" : "neg"}>{m.delta_xsv == null ? "—" : (m.delta_xsv >= 0 ? "+" : "") + fmt3(m.delta_xsv, 3)}</td><td>{fmt3(m.jsd_norm, 3)}</td><td><button className="btn sm" onClick={() => setCtx((c) => ({ ...c, teammate_on: m.teammate }))}>filter: on</button></td></tr>)}</tbody></table>
          <div className="mini">{tsmi.note}</div>
        </Section>
        <Section title={<Info id="ure">Adjusted vs raw on/off</Info>} note="shot share Δ when the teammate sits: raw split vs usage-model counterfactual (observed fives, teammate swapped)">
          <Dots items={(d.ure.teammates || []).slice(0, 10).flatMap((m: any) => [{ label: `${(m.name || "").split(" ").slice(-1)[0]} raw`, value: m.delta_pp_raw, lo: m.boot_lo_pp, hi: m.boot_hi_pp, n: m.poss_off }, ...(m.adjusted_delta_pp != null ? [{ label: `${(m.name || "").split(" ").slice(-1)[0]} adjusted`, value: m.adjusted_delta_pp }] : [])])} refValue={0} refLabel="no change" format={(v) => (v >= 0 ? "+" : "") + v.toFixed(1) + " pp"} />
        </Section>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ Tab 6 — Temporal & Stint Analytics
export function TemporalLab({ d, pid, scope, games }: { d: any; pid: number; scope: Scope; games: { gid: string; date: string }[] }) {
  const [gid, setGid] = useState<string>(d.last_game_timeline?.gid || games[games.length - 1]?.gid || "");
  const [tl, setTl] = useState<any>(d.last_game_timeline);
  const [cp, setCp] = useState<any>(d.last_game_changepoints);
  const [hls, setHls] = useState<number[]>([1, 3, 8]);
  const [ev, setEv] = useState<string>("fga");
  useEffect(() => {
    if (!gid || gid === d.last_game_timeline?.gid) { setTl(d.last_game_timeline); setCp(d.last_game_changepoints); return; }
    getJson<any>(`/api/features/player/${pid}/timeline`, { ...scopeParams(scope), gid }).then(setTl).catch(() => setTl(null));
    getJson<any>(`/api/features/player/${pid}/changepoints`, { ...scopeParams(scope), gid, event: ev }).then((r) => setCp(r.within_game)).catch(() => setCp(null));
  }, [gid, pid, ev]);
  const sce = d.sce; const psa = d.psa; const mh = d.multi_horizon;
  return (
    <>
      <Section title={<Info id="decayed_rate">Recency-weighted event intensity</Info>} note="λ̂(t) at several half-lives on the game clock · exposure = offensive possession time on court · shrunk toward the season baseline"
        right={<div className="ctx"><label>Game <select value={gid} onChange={(e) => setGid(e.target.value)}>{games.map((g) => <option key={g.gid} value={g.gid}>{g.date} {g.gid}</option>)}</select></label>
          <label>Event <select value={ev} onChange={(e) => setEv(e.target.value)}><option value="fga">FGA</option><option value="fg3a">3PA</option><option value="ft_trip">FT trips</option><option value="turnover">turnovers</option></select></label>
          <label>Half-lives <div className="seg">{[1, 2, 3, 5, 8, 12].map((h) => <button key={h} className={hls.includes(h) ? "on" : ""} onClick={() => setHls((x) => x.includes(h) ? x.filter((y) => y !== h) : [...x, h].sort((a, b) => a - b))}>{h}m</button>)}</div></label></div>}>
        {!tl || tl.unsupported ? <Insufficient reason={tl?.reason} /> : <>
          <LineChart series={[...hls.filter((h) => tl.series[h]).map((h) => ({ name: `h = ${h} min (raw)`, pts: tl.series[h].t.map((t: number, i: number) => ({ x: t / 60, y: tl.series[h][`${ev}_raw`][i] })) })), ...hls.filter((h) => tl.series[h]).slice(0, 1).map((h) => ({ name: `h = ${h} min (shrunk, prior ${tl.within_game_prior_exposure_min ?? 8} min)`, pts: tl.series[h].t.map((t: number, i: number) => ({ x: t / 60, y: tl.series[h][`${ev}_shrunk`][i] })), dashed: true, color: "#fdd663" }))]} refY={{ y: tl.baseline.rates[ev], label: "season" }} xFormat={(x) => `${x.toFixed(0)}'`} yFormat={(y) => y.toFixed(2)} xLabel="game clock (min)" yLabel={`${ev} per offensive minute`} height={200}
            markers={(cp?.alerts || []).map((a: any) => ({ x: a.minute, label: `change? p=${a.p_recent_change.toFixed(2)} (${a.reliability})` }))} />
          <div className="cols c2">
            <div><div className="caps">Plain windows</div><table className="t"><thead><tr><th className="l">window</th><th>exposure (min)</th><th>FGA/min</th><th>3PA/min</th><th>trips/min</th><th>TOV/min</th></tr></thead><tbody>{Object.entries(tl.plain).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>{fmt3(v.exposure_min, 1)}</td><td>{fmt3(v.fga, 2)}</td><td>{fmt3(v.fg3a, 2)}</td><td>{fmt3(v.ft_trip, 2)}</td><td>{fmt3(v.turnover, 2)}</td></tr>)}</tbody></table></div>
            <div><div className="caps">Stints (this game)</div><table className="t"><thead><tr><th className="l">entry → exit</th><th>exposure</th><th>FGA/min</th><th>3PA/min</th><th>trips/min</th></tr></thead><tbody>{tl.stints.map((s: any, i: number) => <tr key={i}><td className="l">{(s.entry_s / 60).toFixed(1)}' → {(s.exit_s / 60).toFixed(1)}'</td><td>{fmt3(s.exposure_s / 60, 1)} min</td><td>{fmt3(s.rates.fga, 2)}</td><td>{fmt3(s.rates.fg3a, 2)}</td><td>{fmt3(s.rates.ft_trip, 2)}</td></tr>)}</tbody></table></div>
          </div>
          <div className="mini">ESS at the end of the game for h = {hls[0]} min: {tl.series[hls[0]] ? fmt3(tl.series[hls[0]].ess.slice(-1)[0], 1) : "—"} events · {tl.exposure_definition}</div>
        </>}
      </Section>
      <div className="cols c2">
        <Section title={<Info id="changepoint">Within-game change-point (BOCPD)</Info>} note={cp ? `${cp.method} · season rate ${fmt3(cp.season_rate, 3)} per min` : ""}>
          {cp ? <>
            <LineChart series={[{ name: "P(change in last 3 min)", pts: cp.p_recent_change.map((p: number, i: number) => ({ x: i, y: i >= 4 ? p : null })) }, { name: "posterior rate", pts: cp.expected_rate.map((r: number, i: number) => ({ x: i, y: r })), color: "#fdd663", dashed: true }]} xFormat={(x) => `${x.toFixed(0)}'`} yDomain={[0, Math.max(1, ...cp.expected_rate)]} height={140} />
            <div className="mini">alerts: {cp.alerts.length ? cp.alerts.map((a: any) => `min ${a.minute} (p ${a.p_recent_change.toFixed(2)}, ${a.counts_last_3} events in ${a.exposure_last_3_min.toFixed(1)} exposure min, ${a.reliability})`).join("; ") : "none — warm-up bins never alert"}</div>
          </> : <div className="mini dim">no within-game series</div>}
        </Section>
        <Section title={<Info id="decayed_rate">Across games: horizons</Info>} note={`gamma–Poisson prior ${fmt3(mh.prior_exposure_min, 0)} exposure minutes · recent window excluded from its baseline`}>
          <table className="t"><thead><tr><th className="l">window</th><th>off min</th><th>FGA/min</th><th>baseline</th><th>z</th><th>3PA/min</th><th>trips/min</th><th>TOV/min</th></tr></thead>
            <tbody>{mh.horizons.map((h: any) => <tr key={h.window}><td className="l">{h.window.replace("_", " ")}</td><td>{fmt3(h.off_minutes, 0)}</td><td>{fmt3(h.events.fga.shrunk)} <span className="dim">[{fmt3(h.events.fga.lo, 2)}, {fmt3(h.events.fga.hi, 2)}]</span></td><td className="dim">{fmt3(h.events.fga.baseline)}</td><td className={Math.abs(h.events.fga.z ?? 0) > 2 ? "pos" : ""}>{fmt3(h.events.fga.z, 2)}</td><td>{fmt3(h.events.fg3a.shrunk)}</td><td>{fmt3(h.events.ft_trip.shrunk)}</td><td>{fmt3(h.events.turnover.shrunk)}</td></tr>)}
              {mh.decayed.map((x: any) => <tr key={x.half_life_games} className="faint"><td className="l">decayed h={x.half_life_games} games</td><td>{fmt3(x.weighted_minutes, 0)}</td><td>{fmt3(x.events.fga.shrunk)}</td><td className="dim">{fmt3(x.events.fga.baseline)}</td><td className="dim">ESS {fmt3(x.ess_games, 1)}</td><td>{fmt3(x.events.fg3a.shrunk)}</td><td>{fmt3(x.events.ft_trip.shrunk)}</td><td>{fmt3(x.events.turnover.shrunk)}</td></tr>)}</tbody></table>
        </Section>
      </div>
      <div className="cols c2">
        <Section title={<Info id="sce">Stint-conditioned efficiency</Info>} note={`${sce.note} · coverage ${pct(sce.coverage, 0)}`}>
          <table className="t"><thead><tr><th className="l">stint age</th><th>off min</th><th>FGA/min</th><th>shot share</th><th>xSV</th><th>pts/FGA</th><th>FG%</th><th>3PA share</th><th>TOV/min</th><th>team pts/100</th></tr></thead>
            <tbody>{sce.bins.map((b: any) => <tr key={b.bin}><td className="l">{b.bin}</td><td>{fmt3(b.off_minutes, 0)}</td><td>{fmt3(b.fga_per_min, 2)}</td><td>{pct(b.shot_share)}</td><td>{fmt3(b.xsv_quality, 3)}</td><td>{fmt3(b.pts_per_fga, 3)}</td><td>{pct(b.fg_pct)}</td><td>{pct(b.three_share, 0)}</td><td>{fmt3(b.tov_per_min, 3)}</td><td>{fmt3(b.team_pts_per_100, 1)}</td></tr>)}</tbody></table>
          {sce.curve?.length > 0 && <LineChart series={[{ name: "FGA per minute by stint age (kernel-smoothed)", pts: sce.curve.map((c: any) => ({ x: c.age_min, y: c.fga_per_min })) }]} xFormat={(x) => `${x.toFixed(0)}'`} height={120} xLabel="minutes since entering" />}
          {sce.defence_by_stint_age?.length > 0 && <div className="mini">defence by own stint age (opp pts/100): {sce.defence_by_stint_age.map((b: any) => `${b.bin} ${fmt3(b.opp_pts_per_100, 1)} (${b.poss})`).join(" · ")}</div>}
        </Section>
        <Section title={<Info id="psa">Post-substitution adaptation</Info>} note={`${psa.note} · primary scorer = ${psa.primary_name || "—"} · base ${fmt3(psa.base_fga_per_min, 3)} FGA/min`}>
          <table className="t"><thead><tr><th className="l">after…</th>{["0-2", "2-5", "5+"].map((w) => <th key={w}>{w} min</th>)}</tr></thead>
            <tbody>{Object.entries(psa.windows).map(([k, ws]: any) => <tr key={k}><td className="l">{k.replace(/_/g, " ")}</td>{["0-2", "2-5", "5+"].map((w) => { const v = ws[w]; return <td key={w}>{v?.fga_per_min == null ? "—" : <>{fmt3(v.fga_per_min, 2)} <span className={v.delta_vs_base >= 0 ? "pos" : "neg"}>({v.delta_vs_base >= 0 ? "+" : ""}{fmt3(v.delta_vs_base, 2)})</span><div className="dim">{v.fga} FGA / {fmt3(v.off_minutes, 0)} min</div></>}</td>; })}</tr>)}</tbody></table>
        </Section>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ Tab 7 — Distributions & Archetypes
export function DistributionsTab({ d, pid, scope }: { d: any; pid: number; scope: Scope }) {
  const [arch, setArch] = useState<any>(null);
  useEffect(() => { getJson<any>("/api/features/league/archetypes", scopeParams(scope)).then(setArch).catch(() => setArch(null)); }, [scope.season, scope.stype, scope.as_of]);
  const me = arch?.assignments?.[String(pid)];
  const cluster = me ? arch.clusters[me.cluster] : null;
  const peers = arch ? Object.entries(arch.assignments).filter(([, a]: any) => a.cluster === me?.cluster).map(([p, a]: any) => ({ pid: Number(p), ...a })).sort((a: any, b: any) => b.confidence - a.confidence) : [];
  return (
    <>
      <div className="cols c2">
        <Section title={<Info id="oei">Event-type probability distribution</Info>} note="per team possession while on court (observed, reconstructed endings)">
          <Bars items={Object.entries(d.oei.per_possession_distribution).map(([k, v]: any) => ({ label: k.replace(/_/g, " "), value: v }))} format={(v) => (v * 100).toFixed(1) + "%"} height={130} />
        </Section>
        <Section title={<Info id="sdd">Shot-diet & origin distributions</Info>} note="Dirichlet-smoothed shares">
          <Bars items={Object.entries(d.sdd.origin).map(([k, v]: any) => ({ label: ORIGIN_NAME[k] || k, value: v }))} format={(v) => (v * 100).toFixed(0) + "%"} height={120} />
          <div className="mini">entropy of shot zones: {fmt3(-Object.values(d.sdd.zone).reduce((s: number, p: any) => s + (p > 0 ? p * Math.log(p) : 0), 0) / Math.log(6), 3)} (normalized, 6 zones)</div>
        </Section>
      </div>
      <Section title="Player archetype (learned structure)" note={arch ? `k = ${arch.k} clusters on ${arch.features.length} behaviour features · silhouette ${fmt3(arch.silhouette, 2)} · bootstrap stability (ARI) ${fmt3(arch.stability_ari, 2)} · ${arch.note}` : "loading…"}>
        {arch?.unsupported && <Insufficient reason={arch.reason} />}
        {me && cluster && <>
          <div className="kv"><div><span className="dim">archetype</span><b>{cluster.label}</b></div><div><span className="dim">cluster size</span><b>{cluster.n}</b></div><div><span className="dim">assignment confidence</span><b>{pct(me.confidence, 0)}</b></div></div>
          <table className="t"><thead><tr><th className="l">feature</th><th>cluster mean</th></tr></thead><tbody>{Object.entries(cluster.profile).map(([k, v]: any) => <tr key={k}><td className="l">{k.replace(/_/g, " ")}</td><td>{fmt3(v, 3)}</td></tr>)}</tbody></table>
          <div className="mini">similar players by learned behaviour: {peers.filter((p: any) => p.pid !== pid).slice(0, 10).map((p: any) => `${p.name} (${pct(p.confidence, 0)})`).join(" · ")}</div>
          <div className="mini">archetypes are unsupervised structure, chosen by silhouette penalized by instability; they are not validated predictors and not observed roles.</div>
        </>}
        {arch && !arch.unsupported && !me && <div className="mini">this player is below the exposure threshold for the archetype model (150 minutes, 40 attempts).</div>}
      </Section>
      <Section title={<Info id="rsi">Distribution drift & stability over time</Info>} note="role stability (1 − JSD/ln2) and shot-diet drift by window">
        <Bars items={(d.rsi.windows || []).map((w: any) => ({ label: `RSI last ${w.window}`, value: w.rsi }))} format={(v) => v.toFixed(3)} height={110} />
      </Section>
    </>
  );
}

// ------------------------------------------------------------------ Tab 8 — Research & Model Diagnostics
export function DiagnosticsTab({ d, scope }: { d: any; scope: Scope }) {
  const [val, setVal] = useState<any>(null);
  const [acc, setAcc] = useState<any>(null);
  const defs = useDefs();
  useEffect(() => { getJson<any>("/api/features/validation", { season: scope.season }).then(setVal).catch(() => setVal(null)); getJson<any>("/api/models/calibration", scopeParams(scope)).then(setAcc).catch(() => setAcc(null)); }, [scope.season, scope.stype]);
  const rows = val?.rows || [];
  const disc = d.discovery;
  return (
    <>
      <Section title="Feature definitions, estimators and versions" note="every statistic on this page comes from the central registry; the model column is the bundle actually used">
        <table className="t"><thead><tr><th className="l">feature</th><th className="l">provenance</th><th className="l">estimator</th><th className="l">model / bundle</th><th>version</th></tr></thead>
          <tbody>{defs && Object.values(defs).filter((f) => f.family !== "X").map((f) => <tr key={f.id}><td className="l"><Info id={f.id}>{f.name}</Info></td><td className="l">{f.provenance}</td><td className="l mono small">{f.impl.split(".").slice(-2).join(".")}</td><td className="l mono small">{f.provenance === "inferred" ? (d.bundle?.bundle_id || "none eligible") : "—"}</td><td>{f.version}</td></tr>)}</tbody></table>
      </Section>
      <Section title="Conditional performance surprise (this player)" note={d.cps.unsupported ? d.cps.reason : d.cps.note}>
        {d.cps.unsupported ? <Insufficient reason={d.cps.reason} /> : <Dots items={d.cps.components.map((c: any) => ({ label: c.component, value: c.z, n: c.n }))} refValue={0} refLabel="expected" format={(v) => (v >= 0 ? "+" : "") + v.toFixed(2) + " z"} />}
        {!d.cps.unsupported && <div className="mini">BH-significant (q = 0.10): {d.cps.components.filter((c: any) => c.significant_bh10).map((c: any) => c.component).join(", ") || "none"}</div>}
      </Section>
      <Section title="Interaction discovery (this player)" note={disc.unsupported ? disc.reason : `${disc.method} · ${disc.retained} of ${disc.n_candidates} candidates retained`}>
        {disc.unsupported ? <Insufficient reason={disc.reason} /> : (
          <table className="t"><thead><tr><th className="l">candidate</th><th>LR</th><th>df</th><th>p</th><th>BH</th><th>held-out gain (nats/trial)</th><th>n test</th><th className="l">verdict</th></tr></thead>
            <tbody>{disc.candidates.map((c: any, i: number) => <tr key={i}><td className="l">{c.label}</td><td>{fmt3(c.lr, 1)}</td><td>{c.df}</td><td>{fmt3(c.p, 4)}</td><td>{c.bh_pass ? "✓" : "—"}</td><td className={(c.heldout_gain_nats_per_trial ?? 0) > 0 ? "pos" : "neg"}>{fmt3(c.heldout_gain_nats_per_trial, 5)}</td><td>{c.n_test}</td><td className="l">{c.verdict}</td></tr>)}</tbody></table>
        )}
      </Section>
      <Section title="Validation results (season)" note={val ? (rows.length ? `${rows.length} recorded metrics · chronological splits · game-clustered bootstrap where shown` : "no validation run recorded for this season yet (POST /api/features/validation/run)") : "loading…"}>
        {rows.length > 0 && <table className="t"><thead><tr><th className="l">task</th><th className="l">feature</th><th className="l">metric</th><th>model</th><th>baseline</th><th>Δ</th><th>90% CI</th><th>n</th><th className="l">ran</th></tr></thead>
          <tbody>{rows.map((r: any, i: number) => <tr key={i}><td className="l">{r.task}</td><td className="l">{r.feature_id}</td><td className="l small">{r.metric}</td><td>{fmt3(r.model, 4)}</td><td>{fmt3(r.baseline, 4)}</td><td className={(r.delta ?? 0) <= 0 ? "pos" : "neg"}>{fmt3(r.delta, 4)}</td><td className="dim">{r.ci_lo == null ? "—" : `[${fmt3(r.ci_lo, 4)}, ${fmt3(r.ci_hi, 4)}]`}</td><td>{r.n}</td><td className="l dim small">{String(r.ran_at).slice(0, 16)}</td></tr>)}</tbody></table>}
        {val?.job?.running && <div className="mini">validation running: {val.job.phase}</div>}
      </Section>
      {acc && <Section title="Model calibration (bundle)" note="shot-make calibration from the champion bundle's chronological holdout (ACCEPTANCE_REPORT)"><pre className="mono small" style={{ maxHeight: 220, overflow: "auto" }}>{JSON.stringify(acc.summary || acc, null, 1).slice(0, 4000)}</pre></Section>}
    </>
  );
}

// ------------------------------------------------------------------ Tab 9 — Data Provenance
export function ProvenanceTab({ d, scope, pid }: { d: any; scope: Scope; pid: number }) {
  const [prov, setProv] = useState<any>(null);
  const [cov, setCov] = useState<any>(null);
  useEffect(() => { getJson<any>("/api/machine/v2/provenance", { season: scope.season, stype: scope.stype, cutoff: scope.as_of || undefined, mode: scope.mode }).then(setProv).catch(() => setProv(null)); getJson<any>("/api/historical/coverage").then(setCov).catch(() => setCov(null)); }, [scope.season, scope.stype, scope.as_of]);
  const defs = useDefs();
  return (
    <>
      <Section title="Where these statistics come from" note="sources, coverage, reconstruction quality, and what is not measurable">
        {prov && <div className="kv"><div><span className="dim">games eligible before cutoff</span><b>{prov.games_eligible}</b></div><div><span className="dim">dates</span><b>{prov.first_date} → {prov.last_date}</b></div><div><span className="dim">availability cutoff</span><b>{prov.actual_availability_cutoff}</b></div><div><span className="dim">knowledge mode</span><b>{prov.knowledge_mode}</b></div><div><span className="dim">ESPN-era games</span><b>{prov.espn_era_games}</b></div><div><span className="dim">engine</span><b>{prov.engine_version}</b></div><div><span className="dim">certified zero-leakage</span><b>no — {prov.replay_integrity.limitation}</b></div></div>}
        <div className="mini">sources: {prov?.sources?.join(" · ")}</div>
        <div className="mini">unavailable from the sources (never fabricated): {prov?.unavailable_inputs?.join(", ")}</div>
      </Section>
      <Section title="Model artefact" note="the bundle used for every inferred feature on this page">
        {d.bundle ? <div className="kv"><div><span className="dim">bundle</span><b className="mono">{d.bundle.bundle_id}</b></div><div><span className="dim">trained through</span><b>{d.bundle.train_through}</b></div><div><span className="dim">model version</span><b>{d.bundle.model_version}</b></div><div><span className="dim">knowledge cutoff</span><b>{String(d.bundle.lineage?.cutoff)}</b></div><div><span className="dim">last eligible observation</span><b>{String(d.bundle.lineage?.max_eligible_observation)}</b></div><div><span className="dim">prior bundle</span><b className="mono">{String(d.bundle.lineage?.prior_bundle)}</b></div></div> : <div className="mini stale">no bundle trained before the cutoff: inferred features are unavailable (not fabricated); train one via History → Model Comparison.</div>}
        <div className="mini">feature engine {d.version} · schema {d.schema} · payload computed in {fmt3(d.seconds, 1)} s ({d.cache})</div>
      </Section>
      <Section title="Historical coverage by season" note="stored reconstructed games; ESPN seasons carry the documented gaps">
        {cov && <table className="t"><thead><tr><th className="l">season</th><th className="l">competition</th><th>games</th><th>shots</th><th>possessions</th><th>wallclock</th><th>FGM gap</th><th className="l">source</th></tr></thead>
          <tbody>{cov.seasons.map((s: any) => <tr key={s.season + s.stype}><td className="l">{s.season}</td><td className="l">{s.stype}</td><td>{s.games}</td><td>{s.shots}</td><td>{s.possessions}</td><td>{pct(s.event_wallclock_share, 0)}</td><td>{fmt3(s.fgm_gap_mean, 2)}</td><td className="l">{s.source}</td></tr>)}</tbody></table>}
      </Section>
      <Section title="Feature provenance classes" note="observed = counted from the feed · reconstructed = deterministic from events · inferred = model or shrinkage">
        <table className="t"><thead><tr><th className="l">feature</th><th className="l">class</th><th className="l">sources</th><th className="l">historical availability</th></tr></thead>
          <tbody>{defs && Object.values(defs).map((f) => <tr key={f.id}><td className="l">{f.name}</td><td className="l">{f.provenance}</td><td className="l small">{(f.sources || []).join(", ")}</td><td className="l small">{f.historical_from}</td></tr>)}</tbody></table>
      </Section>
    </>
  );
}
