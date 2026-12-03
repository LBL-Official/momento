"""Shared setup for the M5-M8 evaluation scripts: sys.path for the model dirs, history, layer, store, split dates, identity games."""
from __future__ import annotations
import importlib.util, pathlib, sys
import pandas as pd
BACKEND = pathlib.Path(__file__).resolve().parents[2]
MACHINE = BACKEND.parent
sys.path.insert(0, str(BACKEND))
from ncaab_machine.mm import hist, avail, dataset, stats as S   # noqa: E402
OUT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/mm"; OUT.mkdir(parents=True, exist_ok=True)
M1_EVAL = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/eval/eval_games_scored_1.1.0.parquet"


def load_model_module(m: str):
    name = f"ncaab_ext_{m}"
    if f"{name}.model" in sys.modules:
        return sys.modules[f"{name}.model"]
    d = MACHINE / m
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, d / "__init__.py", submodule_search_locations=[str(d)])
        pm = importlib.util.module_from_spec(spec); sys.modules[name] = pm; spec.loader.exec_module(pm)
    return importlib.import_module(f"{name}.model")


def setup(max_games=None):
    h = hist.History(max_games=max_games)
    layer = avail.AvailLayer(h)
    store = dataset.Store(h, layer)
    dates = h.dates()
    dev = [d for d in dates if d <= S.SPLIT["dev_last"]]
    ev = [d for d in dates if S.SPLIT["eval_first"] <= d <= S.SPLIT["eval_last"]]
    return h, layer, store, dev, ev


def identity_gids() -> list[str]:
    return [str(x) for x in pd.read_parquet(M1_EVAL)["game_id"]]
