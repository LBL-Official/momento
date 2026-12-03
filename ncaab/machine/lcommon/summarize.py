"""Turn simulated final scores into a LiveForecast body."""
from __future__ import annotations
import numpy as np


def from_samples(H, A, n_ot) -> dict:
    m = (H - A).astype(float)
    n = len(m)
    p = float((m > 0).mean())
    return {"p_home": p, "margin_mean": float(m.mean()), "margin_sd": float(m.std()), "total_mean": float((H + A).mean()), "total_sd": float((H + A).std()),
            "p_ot": float((n_ot > 0).mean()), "mc_se": float(np.sqrt(max(p * (1 - p), 1e-12) / n))}


def seed_of(snap, salt: str = "") -> int:
    return int((snap.sha256 + salt)[:12], 16) % (2 ** 32)
