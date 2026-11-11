"""Write out/frozen_manifest.json: sha256 of the frozen specification and of every file the forward run executes."""
import datetime as dt, hashlib, json, os

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.join(HERE, "..")
FILES = ["cm/mm.py", "cm/flex.py", "scripts/s02_prep.py", "scripts/s04_backtest.py", "scripts/s05_report.py", "scripts/s06_micro.py", "scripts/s06b_real_fill_checks.py",
         "out/frozen_spec.json", "out/signal_model.json", "FORWARD_PROTOCOL.md",
         "../joint_distribution_v1/jd/common.py", "../joint_distribution_v1/jd/dist.py", "../joint_distribution_v1/jd/payoff.py", "../joint_distribution_v1/scripts/s03_fit.py"]
sha = lambda p: hashlib.sha256(open(os.path.join(ROOT, p), "rb").read()).hexdigest()
m = dict(frozen_utc=dt.datetime.now(dt.timezone.utc).isoformat()[:19] + "Z", eligible_games="NBA games tipping after 2026-11-11T12:00:00Z",
         excluded="133 development games and the six games of 2026-11-10", files={p: sha(p) for p in FILES})
json.dump(m, open(os.path.join(ROOT, "out", "frozen_manifest.json"), "w"), indent=1)
print(json.dumps(m, indent=1))
