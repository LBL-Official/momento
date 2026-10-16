// Compact shot-mix bar: primary-zone attempt shares (sum to 100% of FGA), ordered rim -> three.
const ORDER = ["ra", "paint", "mid_short", "mid_long", "corner3", "atb3"];
const LABEL: Record<string, string> = { ra: "Rim", paint: "Paint", mid_short: "Short mid", mid_long: "Long 2", corner3: "Corner 3", atb3: "ATB 3" };
const SHADE: Record<string, string> = { ra: "#e8e8e8", paint: "#b9b9b9", mid_short: "#8d8d8d", mid_long: "#666", corner3: "#4d4d4d", atb3: "#383838" };

export function ShotMix({ zones, fga, league, height = 5, legend }: { zones?: Record<string, { share: number; n?: number; fg?: number }> | null; fga?: number; league?: Record<string, { share: number }> | null; height?: number; legend?: boolean }) {
  if (!zones || !fga) return <div className="shotmix empty-mix" style={{ height }} />;
  return (
    <div className="shotmix-wrap">
      <div className="shotmix" style={{ height }} title={ORDER.map((z) => `${LABEL[z]} ${((zones[z]?.share || 0) * 100).toFixed(0)}%`).join(" · ")}>
        {ORDER.map((z) => (zones[z]?.share ? <i key={z} style={{ width: `${zones[z].share * 100}%`, background: SHADE[z] }} /> : null))}
      </div>
      {legend && (
        <div className="shotmix-legend">
          {ORDER.map((z) => (
            <span key={z}><i style={{ background: SHADE[z] }} />{LABEL[z]} <b className="num">{((zones[z]?.share || 0) * 100).toFixed(0)}</b>{league?.[z] ? <span className="dim num"> / {(league[z].share * 100).toFixed(0)}</span> : null}</span>
          ))}
        </div>
      )}
    </div>
  );
}
export const ZONE_LABEL = LABEL;
export const ZONE_ORDER = ORDER;
