"""Value noise and smoothing (numpy only; arithmetic only, no transcendental functions)."""

from __future__ import annotations

import numpy as np


def value_noise(rng: np.random.Generator, width: int, height: int, spacing: int) -> np.ndarray:
    """One octave: random lattice values every ``spacing`` cells, smoothstep-interpolated."""
    gw = width // spacing + 2
    gh = height // spacing + 2
    lattice = rng.random((gh, gw))
    ys = np.arange(height, dtype=np.float64) / spacing
    xs = np.arange(width, dtype=np.float64) / spacing
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    fy = ys - y0
    fx = xs - x0
    sy = (fy * fy * (3.0 - 2.0 * fy))[:, None]
    sx = (fx * fx * (3.0 - 2.0 * fx))[None, :]
    a = lattice[np.ix_(y0, x0)]
    b = lattice[np.ix_(y0, x0 + 1)]
    c = lattice[np.ix_(y0 + 1, x0)]
    d = lattice[np.ix_(y0 + 1, x0 + 1)]
    top = a + (b - a) * sx
    bottom = c + (d - c) * sx
    return top + (bottom - top) * sy


def fractal_noise(
    rng: np.random.Generator,
    width: int,
    height: int,
    spacings: tuple[int, ...] = (64, 32, 16, 8, 4),
    persistence: float = 0.5,
) -> np.ndarray:
    """Sum of octaves, normalised to [0, 1]."""
    total = np.zeros((height, width), dtype=np.float64)
    amplitude = 1.0
    for spacing in spacings:
        total += amplitude * value_noise(rng, width, height, spacing)
        amplitude *= persistence
    return normalise(total)


def normalise(field: np.ndarray) -> np.ndarray:
    lo = float(field.min())
    hi = float(field.max())
    if hi - lo < 1e-12:
        return np.zeros_like(field)
    return (field - lo) / (hi - lo)


def box_blur(field: np.ndarray, passes: int = 1) -> np.ndarray:
    """3x3 mean with edge replication (the one idea kept from the old worldgen, D-17)."""
    out = field.astype(np.float64)
    h, w = out.shape
    for _ in range(passes):
        padded = np.pad(out, 1, mode="edge")
        acc = np.zeros_like(out)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                acc += padded[dy : dy + h, dx : dx + w]
        out = acc / 9.0
    return out
