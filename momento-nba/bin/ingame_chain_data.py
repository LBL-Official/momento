#!/usr/bin/env python3
"""Read-only: build web/ingame_chain.json (in-game remaining-score ladders per game / decision, UNCALIBRATED) from the hash chain ~/MomentoArchive/machine-markets/ingame_chain/rows.jsonl.
No Kalshi price, no outcome, no order. Reader shape: machine/ingame_chain/ingame_chain/reader.py docstring. Atomic write (tmp + os.replace)."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.expanduser("~/Desktop/Momento-machine-v1/machine/ingame_chain"))
from ingame_chain import reader, store                                    # noqa: E402

OUT = os.path.join(HERE, "..", "web", "ingame_chain.json")


def main(argv):
    src = argv[1] if len(argv) > 1 else str(store.STORE)
    out = argv[2] if len(argv) > 2 else OUT
    d = reader.build(src)
    tmp = out + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(tmp, out)
    print(f"wrote {out}: games={len(d['games'])} chain_ok={d['chain']['verified']} n={d['chain']['n']}")


if __name__ == "__main__":
    main(sys.argv)
