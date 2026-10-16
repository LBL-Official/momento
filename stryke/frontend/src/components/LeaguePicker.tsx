import { Meta, Team } from "../api";

export function LeaguePicker({ meta, selected, compact, onPick }: { meta: Meta; selected?: string | null; compact?: boolean; onPick?: (t: Team) => void }) {
  const confs = ["East", "West"];
  return (
    <div className={"league" + (compact ? " compact" : "")}>
      {confs.map((c) => (
        <div key={c} className="conf">
          <div className="conf-h caps">{c === "East" ? "Eastern Conference" : "Western Conference"}</div>
          <div className="divs">
            {meta.nav.filter((d) => d.conference === c).map((d) => (
              <div key={d.division} className="div">
                <div className="div-h">{d.division}</div>
                <div className="logos">
                  {d.teams.map((t) => (
                    <a key={t.tri} href={`#/team/${t.tri}`} className={"logo" + (selected === t.tri ? " on" : "")} aria-label={`${t.city} ${t.name}`} title={`${t.city} ${t.name}`}
                      style={{ ["--team" as any]: t.accent }} onClick={(e) => { if (onPick) { e.preventDefault(); onPick(t); } }}>
                      <img src={`/img/logo/${t.tri}`} alt={`${t.city} ${t.name}`} loading="lazy" />
                      {!compact && <span className="logo-tri">{t.tri}</span>}
                    </a>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
