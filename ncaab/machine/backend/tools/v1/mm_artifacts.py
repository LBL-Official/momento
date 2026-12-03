"""Freeze the DEV selections into ncaab/machine/m{5,7,8}/artifacts/spec.json (+ manifest with sha256) after mm_eval.py. Re-run only with a new version."""
import hashlib, json, pickle, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
PRED, META = pickle.load(open(C.OUT / "preds.pkl", "rb"))
def put(m, name, obj):
    d = C.MACHINE / m / "artifacts"; d.mkdir(exist_ok=True)
    p = d / name; p.write_text(json.dumps(obj, indent=1, sort_keys=True, default=float))
    return hashlib.sha256(p.read_bytes()).hexdigest()
man = {}
man["m5/spec.json"] = put("m5", "spec.json", json.load(open(C.OUT / "m5_spec.json")))
man["m7/spec.json"] = put("m7", "spec.json", {"variant": META["m7_registered"]["variant"], "params": META["m7_registered"]["params"], "selection_best": META["m7_selection"]["best"],
                                              "selection_rows_scored": META["m7_selection"]["dev_scored_rows_each"], "dev_last": "2026-11-17"})
man["m8/spec.json"] = put("m8", "spec.json", {"policy": META["m8_registered"]["policy"], "intercept": META["m8_registered"]["intercept"], "selection": META["m8_selection"], "dev_last": "2026-11-17"})
from importlib import import_module
m6 = C.load_model_module("m6")
man["m6/spec.json"] = put("m6", "spec.json", {"hyperparameters": {k: (list(v) if isinstance(v, tuple) else v) for k, v in m6.HP.items()}, "features": m6.FEATURES_AVAIL, "window": list(m6.WINDOW), "search": "none (fixed provisional)"})
json.dump(man, open(C.MACHINE / "docs" / "models" / "ARTIFACT_MANIFEST.json", "w") if (C.MACHINE / "docs" / "models").exists() else open(C.OUT / "ARTIFACT_MANIFEST.json", "w"), indent=1)
print(man)
