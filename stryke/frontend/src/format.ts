export const fmt = {
  pct: (v: number | null | undefined, d = 1) => (v == null || Number.isNaN(v) ? "—" : (v * 100).toFixed(d)),
  pct0: (v: number | null | undefined) => (v == null ? "—" : (v * 100).toFixed(0)),
  n: (v: number | null | undefined, d = 1) => (v == null || Number.isNaN(v) ? "—" : v.toFixed(d)),
  i: (v: number | null | undefined) => (v == null ? "—" : Math.round(v).toString()),
  signed: (v: number | null | undefined, d = 1) => (v == null ? "—" : (v > 0 ? "+" : "") + v.toFixed(d)),
  clock: (s: number | null | undefined) => {
    if (s == null) return "—";
    const m = Math.floor(s / 60); const r = Math.floor(s % 60);
    return `${m}:${r.toString().padStart(2, "0")}`;
  },
  elapsedQ: (s: number | null | undefined) => {
    if (s == null) return "—";
    const p = s < 2880 ? Math.floor(s / 720) + 1 : 5 + Math.floor((s - 2880) / 300);
    const start = p <= 4 ? (p - 1) * 720 : 2880 + (p - 5) * 300;
    const len = p <= 4 ? 720 : 300;
    const rem = start + len - s;
    return `${p <= 4 ? "Q" + p : "OT" + (p - 4)} ${fmt.clock(rem)}`;
  },
  date: (d: string | null | undefined) => (d ? new Date(d + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "—"),
  dateLong: (d: string | null | undefined) => (d ? new Date(d + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" }) : "—"),
  time: (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/New_York" }) : "—"),
};
export const STYPE_LABEL: Record<string, string> = { preseason: "Preseason", regular: "Regular season", playoffs: "Playoffs", playin: "Play-in", cup: "NBA Cup" };
