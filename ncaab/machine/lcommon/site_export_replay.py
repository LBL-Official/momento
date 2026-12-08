"""Write halftime ladder blocks (L1 paths, M1 contract) for EVAL games to ~/MomentoArchive/ncaab/machine/live/site_export/<gid>.json.
    python -m lcommon.site_export_replay [--n 10] [--paths 4000]
Research only; read-only DB; submits nothing."""
from __future__ import annotations
import argparse, json, math, pathlib, sys

LIVE = pathlib.Path.home() / "MomentoArchive/ncaab/machine/live/site_export"


def strikes_around(total_mu: float, cur: int, n: int = 5):
    base = math.floor(total_mu) + 0.5
    ks = [base + 2 * i for i in range(-(n // 2), n // 2 + 1)]
    return [k for k in ks if k > cur]


def main():
    import duckdb
    from . import core
    from .events import triggers
    from .snapshot import freeze
    from .providers import M1Provider, _backend
    from . import playertable as PT
    from .replay import ROOT, PLAY_COLS, sample_games
    from . import ladder as LD
    from .site_export import ladder_block
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--paths", type=int, default=4000)
    ap.add_argument("--out", default=str(LIVE))
    a = ap.parse_args()
    _backend()
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import l1
    from l1 import method as L1M
    from ncaab_machine import releases as R
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend/tools/v1"))
    from common import team_rows
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    prov = M1Provider(R.load("ncaab-machine-mcs1/1.0.0"), team_rows(), 2000)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    cid = core.constants()["constants_id"]
    done = 0
    for g in sample_games(ROOT / "prep", a.n):
        gid, date = str(g["game_id"]), str(g["date"])[:10]
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        gm = dict(g, date_et=date, home=str(g["home"]), away=str(g["away"]))
        try:
            k = prov(gm)
        except Exception as e:      # noqa: BLE001
            print(gid, "contract error", repr(e)); continue
        table = PT.build(ROOT / "db/ncaab_stryke.duckdb", date, [gm["home"], gm["away"]])
        k.provenance["player_g40"] = table
        starters = con.execute("SELECT team_id, athlete_id FROM player_game WHERE game_id = ? AND starter", [gid]).fetchall()
        ht = [t for t in triggers(pl, gid, gm["home"], gm["away"], starters=starters) if t["kind"] == "HALFTIME"]
        if not ht:
            print(gid, "no halftime"); continue
        t = ht[0]
        st = t["state"]
        snap = freeze(st, k, t["receipt_ns"], avail=(), market=(), constants_id=cid)
        th_h, th_a, pace_t, _, _ = L1M.tilts(snap)
        res = L1M.run_paths(snap, a.paths, th_h, th_a, pace_t)
        P = LD.paths_from_result(res, st.home, st.away)
        cur = st.home + st.away
        ks = strikes_around(float(k.total_mu), cur)
        lad = LD.ladder(P, st.elapsed_s, max(2400.0 - st.elapsed_s, 0.0), ks, spread_lines=[-5.5, -2.5, 0.5, 2.5, 5.5])
        blk = ladder_block(lad, f"M1 contract + L1 continuation; game {gid}", "halftime", method_id="L1", receipt="reconstructed", receipt_ns=int(t["receipt_ns"]))
        doc = {"game_id": gid, "date_et": date, "home": gm["home"], "away": gm["away"], "ladder": blk}
        (out / f"{gid}.json").write_text(json.dumps(doc, indent=1, allow_nan=False))
        done += 1
        print(done, gid, ks, flush=True)


if __name__ == "__main__":
    main()
