"""Builds the registry's LiveForecast from a lcommon LiveForecast (import deferred so lcommon works without the backend on sys.path)."""
from __future__ import annotations
import time


def LiveForecastOut(live_id, model_id, gid, received_ns, f, snapshot_sha, trigger):
    from .providers import _backend
    _backend()
    from ncaab_machine.registry import LiveForecast
    q = lambda mean, sd: None if mean is None else {"mean": float(mean), "sd": None if sd is None else float(sd)}      # noqa: E731
    return LiveForecast(live_id=live_id, model_id=model_id, gid=gid, received_ns=received_ns, computed_ns=time.time_ns(), p_home=float(f.p_home),
                        margin=q(f.margin_mean, f.margin_sd), total=q(f.total_mean, f.total_sd),
                        uncertainty={"mc_se": f.mc_se, "p_ot": f.p_ot}, provenance={"label": f.label, "status": f.status, "flags": f.flags, "snapshot_sha256": snapshot_sha,
                                                                                    "trigger": trigger, "runtime_s": f.runtime_s, "deadline": f.deadline, "method_version": f.version, "training_data": f.extra.get("training_data")},
                        extras=f.extra)
