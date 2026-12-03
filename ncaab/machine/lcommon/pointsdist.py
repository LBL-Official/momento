"""Points-per-possession distribution on {0,1,2,3,4+} (DEV-fitted league shape) tilted to a target mean; per-possession sampling helpers."""
from __future__ import annotations
import numpy as np

VALS = np.arange(5, dtype=float)


def tilt(p0, target) -> np.ndarray:
    """Exponentially tilt p0 to mean `target` (scalar or array); returns (..., 5). Vectorised bisection on the tilt parameter."""
    p0 = np.asarray(p0, float)
    tgt = np.atleast_1d(np.asarray(target, float))
    lo, hi = np.full(tgt.shape, -6.0), np.full(tgt.shape, 6.0)
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        w = p0 * np.exp(mid[..., None] * VALS)
        m = (w * VALS).sum(-1) / w.sum(-1)
        up = m < tgt
        lo, hi = np.where(up, mid, lo), np.where(up, hi, mid)
    w = p0 * np.exp(0.5 * (lo + hi)[..., None] * VALS)
    return w / w.sum(-1, keepdims=True)


def pmf_power(p, n: int, size: int = 1024) -> np.ndarray:
    """pmf of the sum of n iid draws from p on {0..4}, as an array over 0..size-1 (FFT; exact up to float error)."""
    f = np.fft.rfft(np.pad(p, (0, size - len(p))))
    out = np.fft.irfft(f ** n, size)
    return np.clip(out, 0.0, None)
