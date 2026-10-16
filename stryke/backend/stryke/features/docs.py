"""Generate the feature dictionary and registry chapters of docs/intelligence from the central registry, so the
documentation cannot drift from the code. Run: .venv/bin/python -m stryke.features.docs [docs_dir]"""
from __future__ import annotations

import sys
from pathlib import Path

from . import registry as R


def feature_dictionary() -> str:
    L = [f"# 4. Feature Dictionary\n", f"Generated from `stryke/backend/stryke/features/registry.py` ({R.FEATURE_VERSION}, schema {R.SCHEMA_VERSION}). The same registry drives the API (`/api/features/definitions`), the info icons in the Advanced Stats interface and the methodology page. Provenance classes: **observed** (counted from the feed), **reconstructed** (deterministic from events: possessions, lineups, stints), **inferred** (model or shrinkage estimate).\n"]
    for fam, fname in R.FAMILIES.items():
        feats = [f for f in R.FEATURES if f["family"] == fam]
        if not feats:
            continue
        L.append(f"\n## Family {fam} — {fname}\n")
        for f in feats:
            L.append(f"### {f.get('n', '')}. {f['name']} ({f['abbr']}) — `{f['id']}`\n")
            L.append(f"**Provenance:** {f['provenance']} · **Unit:** {f['unit']} · **Representations:** {', '.join(f.get('representations', []))} · **Status:** {f.get('status')}\n")
            L.append(f"{f['definition']}\n")
            L.append(f"- **Equation:** `{f['equation']}`")
            L.append(f"- **Numerator:** {f['numerator']}")
            L.append(f"- **Denominator / exposure:** {f['denominator']}")
            if f.get("contexts"):
                L.append(f"- **Conditioning contexts:** {', '.join(f['contexts'])}")
            L.append(f"- **Inputs:** {', '.join(f.get('sources', []))}")
            L.append(f"- **Historical availability:** {f.get('historical_from')}")
            L.append(f"- **Limitations:** {f['limitations']}")
            L.append(f"- **Implementation:** `{f['impl']}`\n")
    return "\n".join(L)


def registry_chapter() -> str:
    L = ["# 16. Feature Research Registry\n", "Searchable index of every registered feature (id, family, provenance, unit, implementation). Validation results live in the `feature_validation` store table (`GET /api/features/validation`), discovered interactions in `discovered_features` (`GET /api/features/discoveries`), and model histories in the learning registry (`GET /api/learning/registry`).\n",
         "| # | id | name | abbr | family | provenance | unit | impl |", "|---|---|---|---|---|---|---|---|"]
    for f in R.FEATURES:
        L.append(f"| {f.get('n', '')} | `{f['id']}` | {f['name']} | {f['abbr']} | {f['family']} | {f['provenance']} | {f['unit']} | `{f['impl']}` |")
    L.append("\n## How a feature is added\n1. Register it in `features/registry.py` (equation, numerator, denominator, provenance, limitations, impl).\n2. Implement `impl` on the point-in-time frames (`features/frames.py`), with shrinkage and uncertainty from `features/stats.py`.\n3. Add it to `features/service.compute` and, if it is a persisted estimate, to `_persist_estimates`.\n4. Add a chronological validation task in `features/validation.py` with a simple baseline.\n5. Surface it in the Advanced Stats interface with an `<Info id=…>` icon; the tooltip reads the registry.\n6. `tests/test_features.py::test_registry_has_24_mandatory_features_and_impls_exist` enforces that the implementation exists.\n")
    return "\n".join(L)


def main(out_dir: str | None = None) -> None:
    d = Path(out_dir or Path(__file__).resolve().parents[3] / "docs" / "intelligence")
    d.mkdir(parents=True, exist_ok=True)
    (d / "04_feature_dictionary.md").write_text(feature_dictionary())
    (d / "16_feature_registry.md").write_text(registry_chapter())
    print(d / "04_feature_dictionary.md", d / "16_feature_registry.md")


if __name__ == "__main__":
    main(*(sys.argv[1:2]))
