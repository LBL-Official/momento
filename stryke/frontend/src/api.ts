// Typed fetch helpers. Every statistical call carries the scope (season, stype, as_of, last_n).
export type Scope = { season: string; stype: string; as_of?: string | null; last_n?: number | null; mode?: string };

export class ApiError extends Error {
  status: number;
  constructor(status: number, msg: string) { super(msg); this.status = status; }
}

export async function getJson<T>(path: string, params?: Record<string, string | number | boolean | null | undefined>): Promise<T> {
  const url = new URL(path, window.location.origin);
  if (params) for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, String(v));
  const r = await fetch(url.toString(), { headers: { Accept: "application/json" } });
  if (!r.ok) {
    let msg = `${r.status} ${path}`;
    try { const j = await r.json(); if (j.detail) msg = `${r.status}: ${j.detail}`; } catch { /* ignore */ }
    throw new ApiError(r.status, msg);
  }
  return (await r.json()) as T;
}

export async function postJson<T>(path: string, params?: Record<string, string | number | boolean | undefined>): Promise<T> {
  const url = new URL(path, window.location.origin);
  if (params) for (const [k, v] of Object.entries(params)) if (v !== undefined) url.searchParams.set(k, String(v));
  const r = await fetch(url.toString(), { method: "POST" });
  if (!r.ok) throw new ApiError(r.status, `${r.status} ${path}`);
  return (await r.json()) as T;
}

export function scopeParams(s: Scope) {
  return { season: s.season, stype: s.stype, as_of: s.as_of || undefined, last_n: s.last_n || undefined, mode: s.mode || undefined };
}

export type Team = { id: number; tri: string; city: string; name: string; conf: string; div: string; primary: string; secondary: string; accent: string };
export type Rates = Record<string, number | null>;
export type BoardPlayer = {
  pid: number; name: string; name_i: string; first_name?: string; last_name?: string; pos: string | null; pos_recent?: string | null; jersey: string | null;
  status?: string | null; dnp?: string | null; roster_games: number; gp: number; gs: number; min_total?: number; mpg?: number | null; l5_min?: number | null; l10_min?: number | null;
  rates: Rates | null; shot_mix?: { fga: number; zones: Record<string, { n: number; made: number; share: number; fg: number }> } | null;
};
export type LineupPlayer = {
  pid: number; name: string; name_i: string; jersey: string | null; slot?: string; slot_fit?: number; pos_official?: string | null; score?: number;
  availability?: string; availability_note?: any; exp_min?: number; l5_min?: number; l10_min?: number; p_q1?: number | null; p_enter_by_q2?: number; rank?: number | null;
  first_entry?: number | null; first_entry_med?: number | null; min?: number; start_rate_w?: number; n_played?: number; starts_l10?: number; positions?: string[]; starts?: number; games?: number; dnp?: string | null; status?: string | null;
};
export type Lineup = {
  team: string; status: "OFFICIAL" | "CONFIRMED" | "EXPECTED" | "PROJECTED" | "SEASON" | "NO_DATA"; confidence: number | null; attribution?: any;
  nontraditional?: boolean; slot_fit?: number; starters: LineupPlayer[]; bench: LineupPlayer[]; evidence?: any; news?: any; validation?: any;
};
export type Board = {
  team: Team; scope: Scope; mode: string; game: any; lineup: Lineup; players: BoardPlayer[]; league: Rates; league_zones: Record<string, { fg: number; share: number; ppa: number }>;
  team_summary: Rates; recent_games: any[]; upcoming: any[];
};
export type Meta = {
  app: string; version: string; engine_version: string; metrics_version: string; default: { season: string; stype: string };
  options: { season: string; stype: string; label: string; first: string; last: string; n: number; scheduled?: number }[]; windows: any; today_et: string;
  nav: { conference: string; division: string; teams: Team[] }[]; teams: Team[]; coverage: any[]; stats_nba_blocked: boolean;
};
export type MetricDoc = {
  id: string; name: string; abbr: string; category: string; kind: string; formula: string; numerator: string; denominator: string; source: string;
  inclusion: string; normalization: string; weighting: string; min_sample: string; limitations: string; missing: string; version: string; impl: string; short: string;
};
