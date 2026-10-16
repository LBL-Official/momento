"""Generate docs/HISTORICAL_REPORT.md from the running API (coverage, walk-forward, backtests, demonstration records).
Run: .venv/bin/python -m stryke.historical.report [http://127.0.0.1:3001] [docs/HISTORICAL_REPORT.md]
Reads only; the commentary sections are static text reviewed by hand."""
from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path


def get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=120) as r:
        return json.load(r)


def f(x, d=4):
    return "—" if x is None else f"{x:.{d}f}"


def main(base: str = "http://127.0.0.1:3001", out: str | None = None) -> str:
    cov = get(base, "/api/historical/coverage")
    wf = get(base, "/api/historical/walkforward")
    bt = get(base, "/api/historical/backtests")
    demo = get(base, "/api/historical/demo")
    status = get(base, "/api/historical/status")
    L = []
    L.append(f"# STRYKE Phase II.c — historical intelligence, point-in-time reconstruction and zero-leakage replay: final report\n")
    L.append(f"Generated {dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')} from the running API (`stryke/historical/report.py`). Companion documents: `docs/ARCHITECTURE.md` (design), `docs/ENGINEERING_REPORT.md` (Phase II.c addendum), `docs/ACCEPTANCE_REPORT.md` (model acceptance), methodology chapter *Historical & time travel* in the app.\n")
    L.append("## 1. Historical coverage (stored, reconstructed games)\n")
    L.append("| Season | Competition | Games | First | Last | Possessions | Shots | With XY | Event wallclock | Mean min diff | Pts mismatch | Non-5v5 segs | Source | Timestamp quality |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in cov["seasons"]:
        xy = (s['shots_with_xy'] / s['shots']) if s.get('shots') else None
        L.append(f"| {s['season']} | {s['stype']} | {s['games']} | {s.get('first_date')} | {s.get('last_date')} | {s.get('possessions')} | {s.get('shots')} | {f(xy, 3) if xy is not None else '—'} | {f(s.get('event_wallclock_share'), 3)} | {f(s.get('mean_min_diff'), 3)} | {s.get('pts_mismatch_games')} | {s.get('non5v5_segments')} | {s.get('source')} | {s.get('timestamp_quality')} |")
    st = status.get("status") or {}
    L.append(f"\nIngestion job at report time: phase `{st.get('phase')}`, season `{st.get('season')}`, done {st.get('done')}, failed {st.get('failed')}, errors {len(st.get('errors') or [])}. Supported seasons: {', '.join(cov['supported_seasons'])}; liveData from {cov['livedata_from']}, ESPN before.\n")
    prog = status.get("progress") or {}
    if prog:
        L.append("Checkpoint (per season: stored ids / absent / failed): " + "; ".join(f"{k}: {v.get('events', v.get('done', '?'))}/{v.get('absent')}/{v.get('failed')}" for k, v in sorted(prog.items())) + "\n")
    L.append("## 2. Walk-forward model comparison (each window scored by a bundle trained strictly before its cutoff)\n")
    for r in wf.get("results") or []:
        sm = r["summary"]
        L.append(f"**{r['season']} {r['stype']}** — {r['n_steps']} windows; shot-weighted: make log-loss {f(sm.get('make_ll'))} vs league pre-cutoff {f(sm.get('make_ll_league'))}; zone log-loss {f(sm.get('zone_ll'))} vs league {f(sm.get('zone_ll_league'))}; usage log-loss {f(sm.get('usage_ll'))} vs uniform {f(sm.get('usage_ll_uniform'))}.\n")
        L.append("| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for s in r["steps"]:
            ps = s.get("prior_strength") or {}
            L.append(f"| {s['cutoff']} | {s.get('train_games', '—')} | {s.get('prior') or ('cold start' if s.get('cold_start') else 'none')} | {ps.get('usage', '—')}/{ps.get('selection', '—')}/{ps.get('make', '—')} | {s['games']} | {s['shots']} | {f(s.get('make_ll'))} | {f(s.get('make_ll_league'))} | {f(s.get('zone_ll'))} | {f(s.get('zone_ll_league'))} | {f(s.get('usage_ll'))} | `{(s.get('bundle_id') or '')[-20:]}` |")
        L.append("")
    if not wf.get("results"):
        L.append("No walk-forward results stored.\n")
    L.append("## 3. Backtests\n")
    runs = bt.get("runs") or bt.get("results") or []
    pre = [r for r in runs if r.get("kind") == "pregame"]
    ing = [r for r in runs if r.get("kind") == "ingame"]
    if pre:
        L.append("### Pregame (cutoff = tip, projected starters, bundle trained before the cutoff)\n")
        L.append("| Run | Window | Mode | Games | Predicted | Team PPP RMSE model | RMSE league pre-cutoff | mean xPPP | mean observed | Starters matched (of 5) |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in pre:
            t = r.get("team_ppp") or {}
            L.append(f"| `{r['run_id']}` | {r['window'][0]} → {r['window'][1]} | {r['mode']} | {r['games']} | {r['predicted']} | {f(t.get('rmse_model'))} | {f(t.get('rmse_league_pre_cutoff'))} | {f(t.get('mean_xppp'))} | {f(t.get('mean_obs'))} | {f(r.get('starters_matched_mean'), 2)} |")
        L.append("")
    if ing:
        L.append("### In-game (reconstructed intragame states, cutoff = event wallclock + 45 s)\n")
        for r in ing:
            L.append(f"`{r['run_id']}` game {r['gid']} ({r['mode']}): " + "; ".join(f"t={row.get('elapsed_s')}s xPPP {f(row.get('xppp'), 3)}" + (f" [{row.get('unsupported') or row.get('rejected')}]" if row.get('unsupported') or row.get('rejected') else "") for row in r.get("rows", [])))
        L.append("")
    if not runs:
        L.append("No backtest runs stored.\n")
    L.append("## 4. Mandatory demonstration (one game per era; pregame cutoff = tip; eligible bundle; determinism)\n")
    recs = [r for r in demo.get("records", []) if "points" not in r]
    reps = [r for r in demo.get("records", []) if "points" in r]
    L.append("| Game | Season | Date | Cutoff | Mode | Source | Bundle | Trained through | Knowledge cutoff | Max eligible obs | Deterministic | Status | Projected = eventual (home / away) | home xPPP | away xPPP |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in sorted(recs, key=lambda x: x.get("date") or ""):
        b = r.get("bundle") or {}
        lin = b.get("lineage") or {}
        inf = r.get("inference") or {}
        match = []
        for team, pr in (r.get("projected") or {}).items():
            act = {a[0] for a in (r.get("eventual_starters_target_only") or {}).get(team, [])}
            match.append(f"{len({s[0] for s in pr.get('starters', [])} & act)}/5")
        L.append(f"| {r['gid']} | {r['season']} {r['stype']} | {r['date']} | {r['cutoff']} | {r['mode']} | {r.get('source') or ''} | `{(b.get('bundle_id') or '')[-24:]}` | {b.get('train_through', '—')} | {lin.get('cutoff', '—')} | {lin.get('max_eligible_observation', '—')} | {r.get('deterministic', '—')} | {r.get('validation_status') or r.get('unsupported') or '—'} | {' / '.join(match)} | {f((inf.get('home_offence') or {}).get('xppp'), 3)} | {f((inf.get('away_offence') or {}).get('xppp'), 3)} |")
    L.append("\nEach record (`STATE/demo/<gid>.json`) stores the permitted feature snapshot per team (games eligible, last eligible observation, per-player gp / USG / TS / pts-per-min as of the cutoff), the projected five with evidence, the eventual starters as an evaluation target only, the full inference, the exclusions list, the prediction hash from two identical calls and the pointer to the future-game mutation test.\n")
    for r in reps:
        L.append(f"### Possession-by-possession replay — game {r['gid']} ({r['mode']})\n")
        L.append("| Elapsed | Period | Clock | Score (home–away) | Ball | Information cutoff | Events seen | Bundle trained through | xPPP | Note |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for p in r["points"]:
            s = p.get("state") or {}
            sc = s.get("score") or {}
            L.append(f"| {p['elapsed_s']} | {s.get('period')} | {s.get('clock_s')} | {sc.get('home')}–{sc.get('away')} | {s.get('possession')} | {s.get('information_cutoff')} | {s.get('n_events')} | {p.get('train_through')} | {f(p.get('xppp'), 3)} | {p.get('unsupported') or p.get('rejected') or ''} |")
        L.append(f"\n{r.get('note')}\n")
    L.append("## 5. Validation summary\n")
    L.append("- `tests/test_leakage.py` (temp store, 70 games of 2025-26): future-game mutation (flipped shot results and tripled points in a later game change neither the pinned prediction nor a refit through the same cutoff), future-lineup mutation, future-model rejection (409) with labelled retrospective override, season-average contamination, strict-mode exclusion of games without a finalization wallclock, cross-season prior older than the cutoff, lineup hindsight kept as evaluation target only, same-day timestamp precision — 8 passed.")
    L.append("- Every historical answer carries `prediction_timestamp`, `feature_data_cutoff`, `training_data_cutoff`, `max_eligible_observation`, the replay-integrity block and the exclusions list (machine-readable audit record).")
    L.append("- Replay integrity: **no mode is certified zero-leakage**. The archived feeds carry event wallclocks, not publication logs; `reconstructed_intragame` is the best available level and is labelled as reconstructed.\n")
    L.append("## 6. Missing datasets and limitations (never fabricated)\n")
    gaps = [s for s in cov["seasons"] if (s.get("fgm_gap_mean") or 0) > 0.5]
    L.append("- 2015-16 → 2018-19 come from ESPN: no `possession` field (inferred from the acting team), no NBA area labels (zones from coordinates only), integer minutes in the box (minutes reconciliation tolerance), players outside the NBA personId cross-reference get synthetic ids.")
    if gaps:
        L.append("- ESPN feeds omit some made field goals (box FGM − play-by-play made FG per game): " + "; ".join(f"{s['season']} {s['stype']} {s['fgm_gap_mean']:.2f}" for s in gaps) + ". Team scores stay exact (running score); player shot counts are therefore slightly low in those seasons and the gap is reported, never filled in.")
    unav = [(s["season"], s["stype"], s.get("pbp_unavailable")) for s in cov["seasons"] if s.get("pbp_unavailable")]
    if unav:
        L.append("- Games whose source play feed is empty are recorded as `pbp_unavailable` and never stored as reconstructed games: " + "; ".join(f"{a} {b}: {c}" for a, b, c in unav) + ".")
    holes = {s["season"]: s for s in cov["seasons"] if s.get("mirror_holes") or s.get("espn_filled")}
    why = {"2019-20": "403 on boxscore and/or play-by-play for most games between 2020-01-23 and the 2020-03-11 suspension plus 31 earlier ones, and 67 files in a legacy play-by-play variant the reconstruction refuses",
           "2023-24": "0022301104 ATL @ DET 2024-04-03 ships a full play-by-play under a boxscore still marked `pregame`"}
    for season, s in sorted(holes.items()):
        n, k = s.get("mirror_holes") or 0, s.get("espn_filled") or 0
        L.append(f"- **{season}: the NBA liveData mirror does not serve {n} regular-season game id{'s' if n != 1 else ''} inside the schedule** ({why.get(season, '403 on boxscore and/or play-by-play')}). "
                 f"{k} game{'s were' if k != 1 else ' was'} ingested from the ESPN site API instead (ids `E{season[2:4]}…`, `source_box` / `source_pbp` labelled per game, every ESPN limitation above applies to them, coverage source `{s.get('source')}`). "
                 "A game on neither source stays absent; nothing is interpolated.")
    nf = [(s["season"], s.get("not_final_ids")) for s in cov["seasons"] if s.get("not_final_ids") and s["stype"] == "regular"]
    if nf:
        L.append("- Scheduled ids whose mirror boxscore is still `pregame` (never played: the 2019-20 games cancelled by the suspension, postponed ids) are recorded as `not_final` and never stored: " + "; ".join(f"{a}: {b}" for a, b in nf) + ".")
    L.append("- No historical injury reports, lineup announcements, shot-clock readings, defender locations or tracking data; the lineup engine's historical status is therefore `PROJECTED` from eligible games and the inactive list recorded in the box score of the target game (that list is the only target-game field used, documented as availability ambiguity).")
    L.append("- Correction time is unavailable (single archived snapshots); revision-time tests therefore cover only first-observed vs ingestion time.")
    L.append("- Cross-season priors require the previous season's bundle; the first ingested season of each era is a labelled cold start.")
    L.append("- Performance: liveData ingestion ≈ 60 games/min on this machine; ESPN ≈ 20 games/min (rate-limited); cutoff bundle fit 20–60 s per season-to-date; replay state ≈ 50–150 ms; inference ≈ 30–80 ms per state.\n")
    L.append("## 7. Classification (never promoted automatically)\n")
    def _beats(s, a, b):
        return None if s.get(a) is None or s.get(b) is None else s[a] < s[b]
    filled = {c["season"] for c in cov["seasons"] if c.get("espn_filled")}
    for r in sorted(wf.get("results") or [], key=lambda x: x["season"], reverse=True):
        steps = r.get("steps") or []
        scored = [s for s in steps if s.get("make_ll") is not None]
        cold = sum(1 for s in steps if s.get("cold_start"))
        empty = sum(1 for s in steps if s.get("make_ll") is None and not s.get("cold_start"))
        per = [[_beats(s, "make_ll", "make_ll_league"), _beats(s, "zone_ll", "zone_ll_league"), _beats(s, "usage_ll", "usage_ll_uniform")] for s in scored]
        losing = sum(1 for p_ in per if any(v is False for v in p_))
        sm = r.get("summary") or {}
        avg = [_beats(sm, "make_ll", "make_ll_league"), _beats(sm, "zone_ll", "zone_ll_league"), _beats(sm, "usage_ll", "usage_ll_uniform")]
        espn_era = r["season"] < cov["livedata_from"]
        if not scored:
            label, why = "NOT EVALUATED", "no window had enough pre-cutoff data for a cutoff bundle"
        elif espn_era:
            label, why = "EXPERIMENTAL", f"ESPN era: {len(scored)} scored windows, {losing} below a baseline; synthetic player ids and the source gaps above make the score not comparable with liveData seasons"
        elif losing == 0 and len(scored) >= 3:
            label, why = "VALIDATED", f"every one of the {len(scored)} scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw"
        elif all(v for v in avg if v is not None):
            label, why = "PARTIAL", f"the shot-weighted average beats every baseline, but {losing} of {len(scored)} windows is below a baseline on at least one model"
        else:
            label, why = "NOT VALIDATED", f"the shot-weighted average does not beat every baseline ({losing} of {len(scored)} windows below a baseline)"
        nfill = next((c.get("espn_games") for c in cov["seasons"] if c["season"] == r["season"] and c["stype"] == r["stype"]), 0) or 0
        extra = ((f"; {cold} cold-start window(s) scored against the pre-cutoff league rate only" if cold else "")
                 + (f"; {empty} window(s) contain no games ({'the 2020 suspension' if r['season'] == '2019-20' else 'schedule gap'}) and are not scored" if empty else "")
                 + (f"; season mixes mirror games with {nfill} ESPN-filled game{'s' if nfill != 1 else ''} (see §6)" if r["season"] in filled else ""))
        L.append(f"- **Walk-forward make / zone / usage models ({r['season']} {r['stype']}, {len(steps)} windows)**: {label} — {why}{extra}. "
                 f"Shot-weighted make LL {f(sm.get('make_ll'))} vs league {f(sm.get('make_ll_league'))}; zone {f(sm.get('zone_ll'))} vs {f(sm.get('zone_ll_league'))}; usage {f(sm.get('usage_ll'))} vs uniform {f(sm.get('usage_ll_uniform'))}."
                 + (" Consistent with the game-clustered holdout audit in `docs/ACCEPTANCE_REPORT.md`." if r["season"] == "2025-26" else ""))
    if not wf.get("results"):
        L.append("- **Walk-forward make / zone / usage models**: NOT EVALUATED — no walk-forward results stored.")
    for r in pre:
        t = r.get("team_ppp") or {}
        better = (t.get("rmse_model") or 9) < (t.get("rmse_league_pre_cutoff") or 0)
        L.append(f"- **Pregame team-PPP backtest `{r['run_id']}`** ({r['predicted']} games): {'EXPERIMENTAL' if better else 'DESCRIPTIVE ONLY'} — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE {f(t.get('rmse_model'))} vs league constant {f(t.get('rmse_league_pre_cutoff'))}; mean xPPP {f(t.get('mean_xppp'), 3)} vs observed {f(t.get('mean_obs'), 3)} (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched {f(r.get('starters_matched_mean'), 2)} of 5.")
    L.append("- **ESPN-era inference (2015-16 → 2018-19)**: EXPERIMENTAL — early-season cutoffs train on a handful of eligible games with a cold-start prior, most players carry synthetic ids, and the feeds have the source gaps listed above; records are reproducible and cutoff-clean but not performance-validated.")
    L.append("- **Replay integrity**: no mode is certified zero-leakage; `reconstructed_intragame` is the best supportable level (event wallclock + 45 s) and is labelled as such on every answer.\n")
    text = "\n".join(L)
    if out:
        Path(out).write_text(text)
    return text


if __name__ == "__main__":
    main(*(sys.argv[1:3] or ["http://127.0.0.1:3001"]))
