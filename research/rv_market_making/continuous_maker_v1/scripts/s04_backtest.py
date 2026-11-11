"""Run every quoting policy on every game, three fill scenarios. One JSON line per (game, policy, mode).

Baselines and treatments quote the SAME contracts at the SAME times with the SAME size and inventory caps; a treatment
differs only in the switch named. Placebos reuse the treatment with a sign-randomised or 20-minute-old residual.
Usage: s04_backtest.py [--workers 6] [--games ...] [--coarse]      (JD_FORWARD=1 -> the forward root)
Output: ~/MomentoArchive/rv_mm/cm1/bt/<game>.jsonl   (bt5/ with --coarse, the 5 s clock)
"""
import argparse, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from cm.mm import Game, Policy, run  # noqa: E402

FORWARD = os.environ.get("JD_FORWARD") == "1"
CM = os.path.join(os.path.expanduser("~/MomentoArchive/rv_mm/cm1"), "forward" if FORWARD else "")
COARSE = "--coarse" in sys.argv
SHARE = "--share" in sys.argv
PROBE = "--probe" in sys.argv
EXTRA = "--extra" in sys.argv
SUB = "bt_extra" if EXTRA else "bt5" if COARSE else "bt_share" if SHARE else "bt_probe" if PROBE else "bt"
PROBE_POLS = ("PROBE_JOIN", "PROBE_IMP", "FULL", "INV_SHOCK", "ONE_SIDED", "FIX_JOIN", "FULL_HEDGE")
SHARE_POLS = ("FIX_JOIN", "FIX_IMP", "INV_SHOCK", "CANCEL_INV", "FULL", "ONE_SIDED", "FV_c3", "FULL_HEDGE", "COMBINED_HEDGE", "FULL~randsign", "FULL~flip", "FULL~lagged",
              "INV_SHOCK_ATM", "FULL_ATM", "PROBE_JOIN")
MODES = ("CONS", "BASE", "OPT")
N0 = dict(signal_mode="none")
F = dict(skew=True, cancel=True, inv=True, shock=True)
POLICIES = [
    # ---- baselines without any cross-market input -------------------------------------------------------------
    Policy("FIX_JOIN", **N0), Policy("FIX_IMP", improve=True, **N0),
    Policy("INV", inv=True, **N0), Policy("INV_SHOCK", inv=True, shock=True, **N0),                      # S0 = INV_SHOCK
    Policy("INV_REFRESH10", inv=True, refresh_s=10, **N0), Policy("INV_BACK1", inv=True, back_all=1, **N0),
    Policy("INV_SHOCK_ATM", inv=True, shock=True, lo=35, hi=65, **N0), Policy("INV_SHOCK_WINGS", inv=True, shock=True, excl=(35, 65), **N0),
    # ---- residual-aware ---------------------------------------------------------------------------------------
    Policy("SKEW", skew=True), Policy("SKEW_INV", skew=True, inv=True),
    Policy("CANCEL_INV", cancel=True, inv=True), Policy("SKEW_CANCEL_INV", skew=True, cancel=True, inv=True),
    Policy("FULL", **F),                                                                                # S1
    Policy("FULL_IMP", improve=True, **F), Policy("ONE_SIDED", one_sided=True, inv=True, shock=True),
    Policy("FULL_ATM", lo=35, hi=65, **F), Policy("FULL_WINGS", excl=(35, 65), **F),
    Policy("FULL_theta1.0", theta=1.0, **F), Policy("FULL_theta2.5", theta=2.5, **F), Policy("FULL_normal_est", estimator="dnorm", **F),
    # ---- fair-value quoting (S2) and its matched no-signal control -------------------------------------------
    Policy("FV_c3", fv=True, shock=True, comp=3.0), Policy("FV_c2", fv=True, shock=True, comp=2.0),
    Policy("FV_c3_fullconv", fv=True, shock=True, comp=3.0, fv_k=1.0), Policy("FV_c3~nosignal", fv=True, shock=True, comp=3.0, **N0),
    # ---- inventory / portfolio (S3) and combined (S4) --------------------------------------------------------
    Policy("FULL_HEDGE", hedge=True, **F),
    Policy("COMBINED", fv=True, shock=True, cancel=True, comp=3.0), Policy("COMBINED_HEDGE", fv=True, shock=True, cancel=True, comp=3.0, hedge=True),
    # ---- placebos --------------------------------------------------------------------------------------------
    Policy("FULL~randsign", signal_mode="randsign", **F), Policy("FULL~flip", signal_mode="flip", **F), Policy("FULL~lagged", signal_mode="lagged", **F),
    Policy("ONE_SIDED~randsign", one_sided=True, inv=True, shock=True, signal_mode="randsign"), Policy("ONE_SIDED~lagged", one_sided=True, inv=True, shock=True, signal_mode="lagged"),
    Policy("FV_c3~randsign", fv=True, shock=True, comp=3.0, signal_mode="randsign"),
    # ---- probes: quote both sides all the time with no inventory limit, to map fill hazard and fill-conditioned markout
    # registered after the state map (Q7): quote only when the residual is strongly favourable (exploratory, same games)
    Policy("ONE_SIDED_theta3", one_sided=True, inv=True, shock=True, theta=3.0),
    Policy("ONE_SIDED_theta3~randsign", one_sided=True, inv=True, shock=True, theta=3.0, signal_mode="randsign"),
    Policy("PROBE_JOIN", inv_cap=1e6, **N0), Policy("PROBE_IMP", improve=True, inv_cap=1e6, **N0), Policy("PROBE_BACK1", back_all=1, inv_cap=1e6, **N0),
]


def do(gk):
    out = f"{CM}/{SUB}/{gk}.jsonl"
    if os.path.exists(out):
        return gk, "cached"
    t0 = time.time()
    G = Game(f"{CM}/prep/{gk}.npz", fine=not COARSE)
    with open(out + ".part", "w") as fh:
        for p in POLICIES:
            if SHARE and p.name not in SHARE_POLS:
                continue
            if PROBE and p.name not in PROBE_POLS:
                continue
            if EXTRA != p.name.startswith("ONE_SIDED_theta3"):
                continue
            for m in (("SHARE",) if SHARE else ("CONS", "SHARE") if PROBE else MODES if not COARSE else ("CONS", "BASE")):
                if COARSE and p.name not in ("FIX_JOIN", "INV", "INV_SHOCK", "FULL", "ONE_SIDED", "FV_c3"):
                    continue
                fh.write(json.dumps(run(G, p, m)) + "\n")
    os.replace(out + ".part", out)
    return gk, f"{time.time() - t0:.0f}s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--games", default="")
    ap.add_argument("--coarse", action="store_true")
    ap.add_argument("--share", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--extra", action="store_true")
    a = ap.parse_args()
    os.makedirs(f"{CM}/{SUB}", exist_ok=True)
    src = "prep" if COARSE else "prep1"
    keys = a.games.split(",") if a.games else sorted(f[:-4] for f in os.listdir(f"{CM}/{src}") if f.endswith(".npz") and ".part" not in f)
    with ProcessPoolExecutor(a.workers) as ex:
        for i, (gk, msg) in enumerate(ex.map(do, keys)):
            print(i + 1, gk, msg, flush=True)


if __name__ == "__main__":
    main()
