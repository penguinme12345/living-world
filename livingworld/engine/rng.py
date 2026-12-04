"""Seeded random streams, one per (system, turn) (D-04).

``rng_for(seed, "development", 37)`` always yields the same Generator. Streams are keyed by a
stable hash of the system name (BLAKE2b, never Python's salted ``hash()``), so adding, removing
or reordering systems never changes another system's draws, and saves need no RNG state.
"""

from __future__ import annotations

import hashlib

import numpy as np


def stream_key(name: str) -> int:
    """Stable 64-bit key for a stream name."""
    return int.from_bytes(hashlib.blake2b(name.encode("utf-8"), digest_size=8).digest(), "little")


def rng_for(seed: int, name: str, turn: int = 0) -> np.random.Generator:
    if seed < 0 or turn < 0:
        raise ValueError("seed and turn must be non-negative")
    ss = np.random.SeedSequence(entropy=seed, spawn_key=(stream_key(name), turn))
    return np.random.Generator(np.random.PCG64(ss))
