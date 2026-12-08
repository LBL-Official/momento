"""Freeze the two small artifacts the live checkpoint hook needs, from DEV rows only (games <= 2026-11-17; EVAL is never read):
  lcommon/artifacts/timeout_state_v2.json   the halftime -> first-2H-TV-timeout state model (ldirect.timeout_state.TimeoutState) refit on all DEV with the options
                                            frozen in ~/MomentoArchive/ncaab/machine/live/direct/timeout_state_eval.json (selected on the DEV hold-out before EVAL)
  lcommon/artifacts/halves_split.json       DEV first-half share of regulation points per team (lcommon.halves.SplitModel)
Each file gets a .sha256 sidecar (verified on load). Reads ~/MomentoArchive/ncaab/machine/live/direct/rows_dev.pkl (ldirect.run's cache).
    python -m lcommon.build_live_artifacts
"""
from __future__ import annotations
import hashlib, json, pathlib, pickle
import numpy as np
from .fit_constants import DEV_LAST

OUT = pathlib.Path(__file__).with_name("artifacts")
DIRECT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/live/direct"


def write(path: pathlib.Path, obj) -> str:
    path.write_text(json.dumps(obj, sort_keys=True, separators=(",", ":")))
    h = hashlib.sha256(path.read_bytes()).hexdigest()
    pathlib.Path(str(path) + ".sha256").write_text(h + "  " + path.name + "\n")
    return h


def main():
    from ldirect import timeout_state as T
    from .live_checkpoints import timeout_state_to_dict
    from .halves import SplitModel
    OUT.mkdir(exist_ok=True)
    dev = pickle.load(open(DIRECT / "rows_dev.pkl", "rb"))
    assert str(dev.date.max()) <= DEV_LAST, "rows_dev contains EVAL data"
    opts = json.loads((DIRECT / "timeout_state_eval.json").read_text())["frozen"]["options"]
    P = T.pairs(dev)
    m = T.TimeoutState.fit(P, **{k: opts[k] for k in ("clock_cond", "foul_cond", "beta_pace", "beta_ppp")})
    d = timeout_state_to_dict(m)
    d["frozen_options"] = opts
    d["source"] = "rows_dev.pkl (DEV <= %s), options from timeout_state_eval.json frozen.options" % DEV_LAST
    h1 = write(OUT / "timeout_state_v2.json", d)
    ht = dev[dev.kind == "HALFTIME"].sort_values("seq").drop_duplicates("game_id")
    sm = SplitModel.fit(ht.home, ht.away, ht.home + ht.home_rem, ht.away + ht.away_rem, train_through=str(ht.date.max()))
    h2 = write(OUT / "halves_split.json", sm.to_dict())
    print(json.dumps({"timeout_state_v2": {"sha256": h1, "n_pairs": m.meta["n_pairs"], "train_through": m.meta["train_through"], "options": opts},
                      "halves_split": {"sha256": h2, **sm.meta}}, indent=1, default=float))


if __name__ == "__main__":
    main()
