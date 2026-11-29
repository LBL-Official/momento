#!/Users/user/Desktop/Momento-machine-v1/.venv-v1/bin/python
"""Writes web/manual_board.json: the Master manual-trading board (read-only import of slate_manual/slate_pinnacle/slate_drift) for every slate game.
Run: /Users/user/Desktop/Momento-machine-v1/.venv-v1/bin/python bin/manual_board_data.py   (needs numpy; plain python3 has none).
Local files only: no network, no orders, no credentials."""
import calendar, json, os, sys, time
from pathlib import Path

HOME = Path.home()
MV1 = Path("/Users/user/Desktop/Momento-machine-v1")
os.environ.setdefault("MASTER_REPO", str(MV1))
os.environ.setdefault("MASTER_MARKETS_DIR", str(HOME / "MomentoArchive" / "machine-markets"))
os.environ.setdefault("MASTER_PINNACLE_DIR", str(HOME / "MomentoArchive" / "machine-pinnacle"))
os.environ.setdefault("MASTER_DRAG_DIR", str(HOME / "MomentoArchive" / "machine-drag"))
sys.path.insert(0, str(MV1 / "master" / "backend"))
sys.path.insert(0, str(MV1 / "machine" / "pinnacle"))
sys.dont_write_bytecode = True

from master import slate_chains as sc, slate_manual as sm, slate_drift as sd  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "web" / "manual_board.json"


IN_PROGRESS = "IN PROGRESS: pregame model vs live line, not comparable"


def started(tip_utc, now_epoch, live=False):
    """True when the game has begun: tip time <= now (boundary counts as started) or live checkpoints exist."""
    if live:
        return True
    try:
        return calendar.timegm(time.strptime(tip_utc, "%Y-%m-%dT%H:%M:%SZ")) <= now_epoch
    except (TypeError, ValueError):
        return False


def mark_in_progress(b, now_epoch, live=False):
    """Own layer over the read-only Master board: for a started game no row keeps a flag; gaps stay as information. Returns True if marked."""
    if not started(b.get("tip_utc"), now_epoch, live):
        return False
    for m in b.get("markets") or []:
        for r in m.get("rows") or []:
            r["signal"] = {"flag": False, "state": "IN_PROGRESS", "reason": IN_PROGRESS}
    b["signals"], b["n_signals"], b["in_progress"] = [], 0, True
    return True


def _one(gid):
    try:
        return gid, sm.board(gid), None
    except Exception as e:
        return gid, None, f"{type(e).__name__}: {e}"


def main():
    t0 = time.time()
    doc = {"built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "threshold_c": sm.THRESHOLD_C, "games": [], "signals": [], "errors": []}
    gids = []
    try:
        sd_ = json.loads((OUT.parent / "slate_data.json").read_text())
        gids = [g["gid"] for g in sd_.get("games", []) if g.get("gid")]
    except Exception as e:
        doc["errors"].append(f"slate_data.json: {type(e).__name__}")
    if not gids:
        try:
            gids = [g["gid"] for g in (sc.games_list().get("games") or [])]
        except Exception as e:
            doc["errors"].append(f"games_list: {type(e).__name__}")
    try:
        live_gids = {g for g, v in json.loads((OUT.parent / "live_data.json").read_text()).get("games", {}).items() if v}
    except Exception:
        live_gids = set()
    import multiprocessing as mp
    with mp.get_context("fork").Pool(min(len(gids), os.cpu_count() or 2, 8) or 1) as pool:
        results = pool.map(_one, gids)
    for gid, b, err in results:
        if err:
            doc["errors"].append(f"{gid}: {err}")
            continue
        doc["games"].append(b)
        mark_in_progress(b, time.time(), live=gid in live_gids)
        for s in b.get("signals") or []:
            doc["signals"].append({**s, "gid": gid, "away": b.get("away"), "home": b.get("home")})
    try:
        doc["drift"] = sd.panel()
    except Exception as e:
        doc["drift"] = {"available": False, "reason": f"{type(e).__name__}: {e}"}
    doc["calibration_serving"] = next((g["calibration_serving"] for g in doc["games"] if g.get("calibration_serving")), None)   # same for every game; hoisted for the page
    doc["elapsed_s"] = round(time.time() - t0, 2)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, separators=(",", ":"), default=str))
    os.replace(tmp, OUT)
    print(f"manual_board.json: {len(doc['games'])} games, {len(doc['signals'])} signals, {doc['elapsed_s']}s, errors={len(doc['errors'])}")


if __name__ == "__main__":
    main()
