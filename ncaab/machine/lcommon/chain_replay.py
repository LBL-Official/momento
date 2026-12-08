"""Run the media-timeout decision chain (lcommon.chain) over EVAL games from the stored STRYKE-NCAAB plays. Research only; no orders.

Receipts are RECONSTRUCTED (archive wallclock + lag): every row has pit_basis=reconstructed; they are not recorded poller receipts.
Insert-only: re-running appends nothing for keys already in the chain.
    python -m lcommon.chain_replay [--n 40] [--chain <path>]
"""
from __future__ import annotations
import argparse, collections, json, pathlib, statistics, sys

ROOT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1"
CHAIN = pathlib.Path.home() / "MomentoArchive/ncaab/machine/live/chain_2026-12-03/chain.jsonl"


def summarize(chain) -> dict:
    bodies = [r["body"] for r in chain.rows]
    margins = [(b["deadline_ns"] - b["ready_ns"]) / 1e9 for b in bodies]
    st = collections.Counter(b["status"] for b in bodies)
    q = (lambda p: round(statistics.quantiles(margins, n=100)[p - 1], 2)) if len(margins) > 1 else (lambda p: None)
    return {"rows": len(bodies), "games": len({b["game_id"] for b in bodies}), "status": dict(st),
            "miss_reasons": dict(collections.Counter(b["miss_reason"] for b in bodies if b["status"] != "SERVED")),
            "games_with_first_2h_row": len({b["game_id"] for b in bodies if b["first_2h_media_timeout"]}),
            "pit_basis": dict(collections.Counter(b["pit_basis"] for b in bodies)),
            "deadline_margin_s": {"min": round(min(margins), 2), "p05": q(5), "median": round(statistics.median(margins), 2), "max": round(max(margins), 2)} if margins else None,
            "verify": chain.verify()}


def main():
    import duckdb
    from . import core  # noqa: F401
    from .chain import Chain, record_game
    from .providers import M1Provider, _backend
    from .replay import sample_games, PLAY_COLS
    from . import playertable as PT
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--chain", default=str(CHAIN))
    ap.add_argument("--n-sims-contract", type=int, default=2000)
    a = ap.parse_args()
    _backend()
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import l3, l8      # noqa: F401  (registers the methods)
    from ncaab_machine import releases as R
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend/tools/v1"))
    from common import team_rows
    chain = Chain(a.chain)
    before = len(chain.rows)
    games = sample_games(ROOT / "prep", a.n)
    prov = M1Provider(R.load("ncaab-machine-mcs1/1.0.0"), team_rows(), a.n_sims_contract)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    errors = []
    for gi, g in enumerate(games):
        gid = str(g["game_id"])
        date = str(g["date"])[:10]
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        gm = dict(g, date_et=date, home=str(g["home"]), away=str(g["away"]))
        try:
            k = prov(gm)
            k.provenance["player_g40"] = PT.build(ROOT / "db/ncaab_stryke.duckdb", date, [gm["home"], gm["away"]])
            w = record_game(chain, pl, gid, gm["home"], gm["away"], k, methods=("L3", "L8"))
        except Exception as e:      # noqa: BLE001
            errors.append({"game_id": gid, "error": repr(e)})
            continue
        print(gi + 1, "/", len(games), gid, len(w), "rows", flush=True)
    s = summarize(chain)
    s.update(appended_this_run=len(chain.rows) - before, rows_before=before, errors=errors)
    print(json.dumps(s, indent=1, default=str))


if __name__ == "__main__":
    main()
