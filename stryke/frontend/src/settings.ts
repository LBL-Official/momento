// Settings live in localStorage; the season / competition default comes from the API calendar until the user overrides it.
import { useEffect, useState } from "react";

export type Settings = {
  season: string | null; stype: string | null; team: string | null; norm: "min" | "75" | "100"; liveRefreshS: number;
  showAbbrTooltips: boolean; cardStats: "advanced" | "basic";
};
const KEY = "stryke.settings.v1";
const DEFAULTS: Settings = { season: null, stype: null, team: null, norm: "min", liveRefreshS: 10, showAbbrTooltips: true, cardStats: "advanced" };

export function loadSettings(): Settings {
  try { return { ...DEFAULTS, ...(JSON.parse(localStorage.getItem(KEY) || "{}") as Partial<Settings>) }; } catch { return { ...DEFAULTS }; }
}
export function saveSettings(s: Settings) { try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* ignore */ } }

const listeners = new Set<(s: Settings) => void>();
let current = loadSettings();
export function getSettings() { return current; }
export function updateSettings(patch: Partial<Settings>) {
  current = { ...current, ...patch };
  saveSettings(current);
  listeners.forEach((l) => l(current));
}
export function useSettings(): [Settings, (p: Partial<Settings>) => void] {
  const [s, setS] = useState(current);
  useEffect(() => { listeners.add(setS); return () => { listeners.delete(setS); }; }, []);
  return [s, updateSettings];
}
