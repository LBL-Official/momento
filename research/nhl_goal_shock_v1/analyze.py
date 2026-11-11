"""NHL goal-shock study, phase A/B/C measurements from the bot's own recordings (stdlib only, read-only).

Inputs  ($NHL_DATA/bot): tape/YYYYMMDD.jsonl (1 Hz per live game: ESPN score/clock, Pinnacle live fair + provider receipt time, Kalshi bid/ask/size for
                         both teams), decisions.jsonl (SCORE_CHANGE, PIN_SHOCK, markouts, orders).
Outputs (this folder, out/): event_catalog.csv, pinnacle_kalshi_lead_lag.csv, orderbook_response.csv, markouts.csv.
Resolution is the tape's 1 s (Kalshi public REST, no WebSocket): sub-second claims are NOT supported by this data. Lead/lag is measured on our own
receipt clock: Pinnacle = ingestor receipt `rt`, ESPN = poll that first showed the score, Kalshi = tape row time.
"""
from __future__ import annotations
import csv, glob, json, os, sys
from pathlib import Path

DATA = Path(os.environ.get("NHL_DATA", Path.home() / "MomentoArchive/divergence/nhl")) / "bot"
OUT = Path(__file__).resolve().parent / "out"
OFFSETS = [-30, -10, -5, 0, 1, 2, 5, 10, 30, 60]
KALSHI_MOVE_C = 3          # a "Kalshi repricing" = dog-side mid moved by >= 3c from its level at the Pinnacle shock


def rows(path):
    try:
        for line in open(path):
            try:
                yield json.loads(line)
            except ValueError:
                pass
    except OSError:
        return


def load():
    tape = {}
    for p in sorted(glob.glob(str(DATA / "tape/*.jsonl"))):
        for r in rows(p):
            tape.setdefault(r["ev"], []).append(r)
    for v in tape.values():
        v.sort(key=lambda r: r["t"])
    dec = list(rows(DATA / "decisions.jsonl"))
    return tape, dec


def mid(q):
    return None if not q or q["b"] <= 0 or q["a"] <= q["b"] else (q["a"] + q["b"]) / 2


def dog_side(row):
    pre = row.get("pre")
    return None if pre is None or pre == 0.5 else ("home" if pre < 0.5 else "away")


def at(series, t):
    """last tape row at or before t"""
    best = None
    for r in series:
        if r["t"] <= t:
            best = r
        else:
            break
    return best


def first_kalshi_move(series, side, t0, base):
    for r in series:
        if r["t"] >= t0:
            m = mid(r["k"].get(side))
            if m is not None and base is not None and abs(m - base) >= KALSHI_MOVE_C:
                return r["t"]
    return None


def main():
    tape, dec = load()
    OUT.mkdir(exist_ok=True)
    cat = [d for d in dec if d["kind"] == "SCORE_CHANGE"]
    with open(OUT / "event_catalog.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["game", "espn_seen_ts", "category", "underdog", "scorer", "from", "to", "period", "remaining_s", "dog_lead_before", "dog_lead_after", "pin_fair_home_at_seen", "pin_age_s"])
        for d in cat:
            w.writerow([d["game"], d["espn_seen_ts"], d["category"], d.get("underdog"), d.get("scorer"), d["from"], d["to"], d["period"], d["remaining_s"],
                        d.get("dog_lead_before"), d.get("dog_lead_after"), d.get("pin_fair_home"), d.get("pin_age_s")])
    shocks = [d for d in dec if d["kind"] == "PIN_SHOCK"]
    ll, ob = [], []
    for s in shocks:
        series = tape.get(s["game"], [])
        if not series:
            continue
        t_pin = s["pin_rt"] or s["ts"]                      # when the ingestor received the repriced Pinnacle line
        row0 = at(series, t_pin) or series[0]
        ev, team = s["game"], s["side"]
        side = "home" if ev.endswith(team) else "away"       # event ticker ends with AWAY+HOME codes
        base = mid(row0["k"].get(side))
        t_k = first_kalshi_move(series, side, t_pin, base)
        goal = next((c for c in cat if c["game"] == ev and 0 <= c["espn_seen_ts"] - t_pin <= 180), None)
        ll.append({"game": ev, "team": team, "is_underdog": s["is_underdog"], "delta_pp": round(s["delta_pp"], 2), "t_pin_rt": t_pin, "pin_age_at_journal_s": s["pin_age_s"],
                   "t_kalshi_move": t_k, "kalshi_minus_pin_s": None if t_k is None else round(t_k - t_pin, 2),
                   "t_espn_seen": goal and goal["espn_seen_ts"], "espn_minus_pin_s": goal and round(goal["espn_seen_ts"] - t_pin, 2),
                   "espn_category": goal and goal["category"], "kalshi_first": None if t_k is None else (t_k < t_pin), "no_espn_goal_within_180s": goal is None})
        for off in OFFSETS:
            r = at(series, t_pin + off)
            if r:
                q = r["k"].get(side) or {}
                ob.append({"game": ev, "team": team, "offset_s": off, "bid": q.get("b"), "ask": q.get("a"), "bid_sz": q.get("bs"), "ask_sz": q.get("as"),
                           "mid": mid(q), "spread": None if not q else q["a"] - q["b"], "pin_fair_home": (r.get("pin") or {}).get("p_home")})

    def dump(name, data):
        with open(OUT / name, "w", newline="") as f:
            if data:
                w = csv.DictWriter(f, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)
    dump("pinnacle_kalshi_lead_lag.csv", ll)
    dump("orderbook_response.csv", ob)
    mk = [{"game": d["game"], "h": d["h"], "no_mid": d["no_mid"], "fair_dog": d["fair_dog"], "bid_c": d["bid_c"]} for d in dec if d["kind"] == "MARKOUT"]
    dump("markouts.csv", mk)
    n_t = sum(1 for c in cat if c["category"] == "TARGET_DOG_1_TO_2")
    lead = [r["kalshi_minus_pin_s"] for r in ll if r["kalshi_minus_pin_s"] is not None and r["is_underdog"]]
    print(f"events={len(cat)} target_dog_1_to_2={n_t} pin_shocks={len(shocks)} (underdog {sum(1 for s in shocks if s['is_underdog'])}) "
          f"kalshi_lag_samples={len(lead)} median_kalshi_minus_pin_s={sorted(lead)[len(lead)//2] if lead else None}")


if __name__ == "__main__":
    main()
