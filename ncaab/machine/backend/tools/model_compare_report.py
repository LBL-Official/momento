"""Build docs/V1_MODEL_COMPARISON.{md,json} from the backfill and the Kalshi quotes.
  python tools/model_compare_report.py --forecasts .../forecasts.jsonl --kalshi .../kalshi_quotes.jsonl --out-dir ncaab/machine/docs"""
import argparse, json, sys  # noqa: E401
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ncaab_machine import model_compare as MC  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--forecasts", required=True)
ap.add_argument("--kalshi")
ap.add_argument("--out-dir", required=True)
ap.add_argument("--meta", default="{}")
a = ap.parse_args()
rows, k = MC.load(Path(a.forecasts), Path(a.kalshi) if a.kalshi else None)
rep = MC.build(rows, k, json.loads(a.meta))
out = Path(a.out_dir)
(out / "V1_MODEL_COMPARISON.json").write_text(json.dumps(rep, indent=1, default=float))
(out / "V1_MODEL_COMPARISON.md").write_text(MC.to_markdown(rep))
print("wrote", out / "V1_MODEL_COMPARISON.md", len(rows), "forecast rows")
