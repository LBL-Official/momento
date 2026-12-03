"""Seed streams for MACHINE-NCAAB.

Forked from machine/backend/machine/rng.py @ 5d8f2586 (claude/stoic-chaplygin-203b16), transfer-matrix row 1
(docs/research_lab/MACHINE_TRANSFER_MATRIX.md). Class 1: copied verbatim apart from this header and the added
"epistemic" aux stream (coefficient-uncertainty draws, matrix row 26).

Block b of a run uses SeedSequence(seed).spawn(n_blocks)[b], which equals SeedSequence(seed, spawn_key=(b,)). Auxiliary
streams use spawn keys from AUX_BASE upwards so they can never collide with a block index. Every random number is a PCG64
uniform from Generator.random(), whose stream is stable across numpy versions. A path's draws never depend on other blocks,
so re-running its block regenerates it exactly.
"""
from __future__ import annotations

import numpy as np

AUX_BASE = 1_000_000
AUX = {"rotation": AUX_BASE + 1, "bootstrap": AUX_BASE + 2, "pace_pilot": AUX_BASE + 3, "epistemic": AUX_BASE + 4}
PACE_BASE = 2_000_000          # per-block game-level pace shocks: spawn key PACE_BASE + block
EPI_BASE = 4_000_000           # per-block coefficient draws (epistemic sampling): spawn key EPI_BASE + block


def new_seed() -> int:
    return int(np.random.SeedSequence().entropy % (2**63))


def block_generator(seed: int, block: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(block,))))


def pace_shock_z(seed: int, block: int, n: int) -> np.ndarray:
    """Standard-normal game-level pace shocks of the n paths of block b (own stream: possession draws untouched)."""
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(PACE_BASE + block,)))).standard_normal(n)


def epistemic_generator(seed: int, block: int) -> np.random.Generator:
    """Coefficient-uncertainty stream of block b (own stream: adding/removing epistemic sampling never shifts path draws)."""
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(EPI_BASE + block,))))


def aux_generator(seed: int, name: str) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(AUX[name],))))
