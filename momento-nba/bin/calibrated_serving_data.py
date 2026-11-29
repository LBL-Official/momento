#!/usr/bin/env python3
"""CLI around calibrated_serving: `--status` prints per-group labels from the frozen gate; `--game FILE.json` serves one game ({"paths":{cell:[[h..],[a..]]},"strikes":{q:[..]}}) and prints JSON.
Read-only; writes nothing."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import calibrated_serving as cs

fr = cs.load_frozen()
if "--status" in sys.argv or len(sys.argv) == 1:
    print(json.dumps({"frozen_loaded": fr is not None, "addendum": fr and fr["addendum"], "status": cs.group_status(fr)}, indent=1))
elif "--game" in sys.argv:
    d = json.load(open(sys.argv[sys.argv.index("--game") + 1]))
    print(json.dumps(cs.serve_game(fr, {k: tuple(v) for k, v in d["paths"].items()}, d.get("strikes")), indent=1))
