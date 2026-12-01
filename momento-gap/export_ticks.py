"""Raw order-book downloads for the pace-spread site (nothing held back, apart from what is not ours to publish).

  ~/MomentoArchive/gap/ticks/ncaab/<event>.json.gz   per game: KXNCAAMBTOTAL top-of-book quotes per strike (change-only + 20 s heartbeat, NO side, cents, receipt-stamped seconds vs tip),
                                                      trade prints, ESPN state (period, clock, score), settlement. From the momento-replay packs.
  ~/MomentoArchive/gap/ticks/nba/<date>_<hour>.parquet  KXNBATOTAL top-of-book ticks (ticker, wall_ns, best_bid_e4, best_ask_e4; YES side, 1e-4 dollars), every game, tick level.
  ~/MomentoArchive/gap/ticks/README.txt

DROPPED on purpose: Pinnacle / sportsbook data in the replay packs (`pin`, `ml`, `machine`), the owner's own account fills (`real_fills`) and play-by-play text.
"""
import gzip, json, shutil
from pathlib import Path
import gap_lib as L

OUT = L.ARCHIVE / "ticks"
WEB = L.REPO / "momento-replay/web"


def ncaab():
    (OUT / "ncaab").mkdir(parents=True, exist_ok=True)
    idx = json.load(open(WEB / "data/index.json"))["games"]
    want = set(L.load_games("ncaab").event.str.replace("KXNCAAMBTOTAL-", ""))
    n = 0
    for g in idx:
        suf = g["id"].split(":")[-1]
        if suf not in want: continue
        p = json.load(gzip.open(WEB / g["file"]))
        keep = [i for i, c in enumerate(p["contracts"]) if c.get("m") == "total"]
        o = dict(event=f"KXNCAAMBTOTAL-{suf}", date=p["date"], tip=p["tip"], final_total=p["final_total"], sizes_known=p["sizes_known"], source=p["source"],
                 contracts=[p["contracts"][i] for i in keep], strikes=[p["strikes"][i] for i in keep], no_wins=[p["no_wins"][i] for i in keep],
                 quotes=[p["q"][i] for i in keep], prints=[p["pr"][i] for i in keep] if p.get("pr") else None,
                 state=p["st"],
                 units="t = seconds vs tip; nb/na = NO bid / ask in cents; prints px = NO price in cents, c = contracts; state = ESPN period/clock(s)/home/away")
        with gzip.open(OUT / "ncaab" / f"{suf}.json.gz", "wt") as f: json.dump(o, f, separators=(",", ":"))
        n += 1
    return n


def nba():
    (OUT / "nba").mkdir(parents=True, exist_ok=True)
    n = 0
    for f in sorted((L.ARCHIVE / "nba_tape").glob("*.parquet")):
        if f.stat().st_size > 3000:
            shutil.copy(f, OUT / "nba" / f.name); n += 1
    t = L.ARCHIVE / "nba_totals_trades.parquet"
    if t.exists(): shutil.copy(t, OUT / "nba" / t.name)
    return n


def main():
    a, b = ncaab(), nba()
    (OUT / "README.txt").write_text(f"""StrykeMachine pace-spread: raw order-book data
==============================================
ncaab/<event>.json.gz  ({a} games)  JSON. quotes[i] = {{t, nb, na}} for strikes[i] (NO side, cents, t = seconds vs tip, change-only plus a 20 s heartbeat); prints[i] = {{t, px, c}};
                       state = ESPN {{t, per, clk, h, a}}; no_wins[i] = true if the game total finished under strikes[i]. Source: the archive's Kalshi top-of-book ladder
                       (about 1 Hz, receipt-stamped). No depth beyond the best level.
nba/<UTC date>_<hour>.parquet ({b} files)  KXNBATOTAL top-of-book ticks, every game: ticker, wall_ns (receipt, ns since epoch), best_bid_e4 / best_ask_e4 (YES side, 1e-4 dollars; NO bid = 1 - YES ask),
                       tick level. nba_totals_trades.parquet (when present) = trade prints for the same ladders.
Research data, as is. Assumed fills are not fills.
""")
    print(a, "ncaab games,", b, "nba files")


if __name__ == "__main__":
    main()
