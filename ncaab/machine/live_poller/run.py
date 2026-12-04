import argparse
from .poller import run_forever

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="NCAAB live ESPN observation poller (read-only public GETs)")
    ap.add_argument("--only", nargs="*", help="poll only these ESPN game ids")
    ap.add_argument("--max-games", type=int)
    ap.add_argument("--stop-after-s", type=float, help="exit after N seconds (local tests)")
    a = ap.parse_args()
    run_forever(max_games=a.max_games, only=set(a.only) if a.only else None, stop_after_s=a.stop_after_s)
