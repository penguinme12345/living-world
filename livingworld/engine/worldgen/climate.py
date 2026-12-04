"""Moisture, temperature, terrain classes and fertility."""

from __future__ import annotations

from typing import Final

import numpy as np

from livingworld.engine.worldgen.hydrology import LAKE, LAND, SEA

TERRAIN_LEGEND: Final = (
    "sea",
    "lake",
    "plains",
    "forest",
    "hills",
    "mountains",
    "marsh",
    "saltflat",
    "steppe",
)
T = {name: i for i, name in enumerate(TERRAIN_LEGEND)}

TERRAIN_FERTILITY: Final = {
    "plains": 1.0,
    "forest": 0.8,
    "hills": 0.7,
    "mountains": 0.2,
    "marsh": 0.6,
    "saltflat": 0.3,
    "steppe": 0.6,
}


def moisture(dist_sea: np.ndarray, dist_river: np.ndarray, noise: np.ndarray) -> np.ndarray:
    m = 0.55 / (1.0 + dist_sea / 12.0) + 0.35 / (1.0 + dist_river / 3.0) + 0.2 * noise
    return np.clip(m, 0.0, 1.0)


def temperature(elevation: np.ndarray, sea_level: float) -> np.ndarray:
    h, _ = elevation.shape
    lat = np.abs((np.arange(h, dtype=np.float64) + 0.5) / h - 0.5)[:, None]
    t = 1.0 - lat * 1.2 - 0.5 * np.maximum(0.0, elevation - sea_level)
    return np.clip(t, 0.0, 1.0)


def terrain(
    elevation: np.ndarray,
    water: np.ndarray,
    wet: np.ndarray,
    dist_sea: np.ndarray,
    dist_river: np.ndarray,
) -> np.ndarray:
    land = water == LAND
    land_e = elevation[land]
    mountain = float(np.quantile(land_e, 0.92))
    hill = float(np.quantile(land_e, 0.77))
    low = float(np.quantile(land_e, 0.25))
    out = np.full(elevation.shape, T["plains"], dtype=np.uint8)
    out[wet < 0.3] = T["steppe"]
    out[wet > 0.6] = T["forest"]
    lowland = elevation < low
    out[lowland & (wet < 0.45) & (dist_sea <= 3)] = T["saltflat"]
    out[lowland & (wet > 0.65) & ((dist_river <= 1) | (dist_sea <= 2))] = T["marsh"]
    out[elevation >= hill] = T["hills"]
    out[elevation >= mountain] = T["mountains"]
    out[water == SEA] = T["sea"]
    out[water == LAKE] = T["lake"]
    return out


def slope(elevation: np.ndarray) -> np.ndarray:
    padded = np.pad(elevation, 1, mode="edge")
    h, w = elevation.shape
    centre = padded[1:-1, 1:-1]
    s = np.zeros_like(elevation)
    for dy, dx in ((0, 1), (2, 1), (1, 0), (1, 2)):
        s = np.maximum(s, np.abs(centre - padded[dy : dy + h, dx : dx + w]))
    return s


def fertility(
    wet: np.ndarray,
    temp: np.ndarray,
    elevation: np.ndarray,
    terrain_codes: np.ndarray,
    dist_river: np.ndarray,
    water: np.ndarray,
) -> np.ndarray:
    s = slope(elevation)
    s_max = float(s.max()) or 1.0
    flat = 1.0 - s / s_max
    river_adj = (dist_river <= 1).astype(np.float64)
    base = 0.5 * wet + 0.2 * flat + 0.2 * river_adj + 0.1 * temp
    factor = np.zeros(elevation.shape, dtype=np.float64)
    for name, f in TERRAIN_FERTILITY.items():
        factor[terrain_codes == T[name]] = f
    out = np.clip(base * factor, 0.0, 1.0)
    out[water != LAND] = 0.0
    return out
