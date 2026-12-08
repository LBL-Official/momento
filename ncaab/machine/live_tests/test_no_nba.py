"""The live methods must not import NBA code or carry NBA structure: this fails if any l<N>/ or lcommon module does."""
import ast, pathlib, re
import l1, l2, l3, l4, l5, l6, l7, l8      # noqa: F401
from lcommon.interface import METHODS
from helpers import *

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = [p for d in ["lcommon", "l1", "l2", "l3", "l4", "l5", "l6", "l7", "l8", "live_poller"] for p in (ROOT / d).rglob("*.py")]
STD = set(__import__("sys").stdlib_module_names)
ALLOWED = STD | {"numpy", "duckdb", "pandas", "scipy", "lcommon", "ldirect", "sim", "l1", "l2", "l3", "l4", "l5", "l6", "l7", "l8", "live_poller", "ncaab_machine", "ncaab", "common", "helpers", "pytest"}
FORBIDDEN_NAMES = ("machine_live", "mcs2", "mxl", "ltensor", "timeoutflow", "ingame_chain", "momento-nba", "nba_")


def test_no_foreign_imports():
    bad = []
    for p in FILES:
        for n in ast.walk(ast.parse(p.read_text())):
            roots = [a.name.split(".")[0] for a in n.names] if isinstance(n, ast.Import) else ([n.module.split(".")[0]] if isinstance(n, ast.ImportFrom) and n.module and not n.level else [])
            bad += [(p.name, r) for r in roots if r not in ALLOWED]
    assert not bad, bad


def test_no_nba_identifiers_or_structure_literals():
    bad = []
    for p in FILES:
        for ln, line in enumerate(p.read_text().splitlines(), 1):
            code = line.split("#")[0]
            if re.search(r"\b(2880|720\.0|2160|1440)\b", code) or any(t in code for t in FORBIDDEN_NAMES) or re.search(r"quarter|\bq[1-4]_", code, re.I):
                bad.append((p.name, ln, code.strip()[:80]))
    assert not bad, bad


def test_every_forecast_names_its_ncaab_training_data():
    from lcommon.deadline import Budget
    for lid in ("L2", "L3", "L4", "L8"):
        f = METHODS[lid]().forecast(snap(), Budget())
        td = f.extra["training_data"]
        assert td["league"] == "ncaab-m" and td["season"] == "2026-27" and td["foreign_league_data"] is False
        assert td["constants"]["train_through"] <= "2026-11-17"
    assert METHODS["L8"]().forecast(snap(), Budget()).extra["training_data"]["method_fit"]["train_through"] == "2026-11-10"
