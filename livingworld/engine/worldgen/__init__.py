"""World generator (D-17): elevation -> sea level/coast -> rivers -> climate -> provinces -> names.

Each stage draws from its own stream ``rng_for(seed, "worldgen.<stage>")``. numpy only.
"""

from __future__ import annotations

from typing import Final

import numpy as np

from livingworld.engine.config import WorldConfig, province_window
from livingworld.engine.rng import rng_for
from livingworld.engine.state import Border, Grid, Province, World, compute_map_hash, static_payload
from livingworld.engine.worldgen import climate, hydrology, names, noise, provinces
from livingworld.engine.worldgen.climate import TERRAIN_LEGEND

GENERATOR_VERSION: Final = 1

__all__ = ["GENERATOR_VERSION", "TERRAIN_LEGEND", "generate"]


def _rng(config: WorldConfig, stage: str) -> np.random.Generator:
    return rng_for(config.seed, f"worldgen.{stage}", 0)


def elevation_field(config: WorldConfig) -> np.ndarray:
    rng = _rng(config, "elevation")
    w, h = config.width, config.height
    base = noise.fractal_noise(rng, w, h)
    cx = w * (0.5 + rng.uniform(-0.08, 0.08))
    cy = h * (0.5 + rng.uniform(-0.08, 0.08))
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float64)
    dx = (xs + 0.5 - cx) / (w / 2)
    dy = (ys + 0.5 - cy) / (h / 2)
    falloff = dx * dx + dy * dy
    return noise.normalise(noise.box_blur(base - 0.55 * falloff, passes=1))


def generate(config: WorldConfig) -> World:
    """A fresh world at turn 0: map, provinces and names; no realms (genesis founds them)."""
    w, h = config.width, config.height
    elevation = elevation_field(config)
    water, sea_level = hydrology.classify_water(elevation, config.land_fraction)
    filled = hydrology.priority_flood(elevation, water)
    down = hydrology.flow_directions(filled, water)
    flow = hydrology.flow_accumulation(filled, down)
    river = hydrology.rivers(flow, water, config.river_quantile)
    dist_sea = hydrology.distance_from(water == hydrology.SEA)
    dist_river = hydrology.distance_from((river > 0) | (water == hydrology.LAKE))
    wet_noise = noise.fractal_noise(_rng(config, "moisture"), w, h, spacings=(32, 16, 8))
    wet = climate.moisture(dist_sea, dist_river, wet_noise)
    temp = climate.temperature(elevation, sea_level)
    terrain = climate.terrain(elevation, water, wet, dist_sea, dist_river)
    fert = climate.fertility(wet, temp, elevation, terrain, dist_river, water)

    raster, facts, border_facts = provinces.build_provinces(
        _rng(config, "provinces"),
        target=config.province_target,
        min_cells=config.min_province_cells,
        elevation=elevation,
        sea_level=sea_level,
        water=water,
        river=river,
        terrain_codes=terrain,
        fertility=fert,
        min_count=province_window(config.province_target)[0],
        max_count=province_window(config.province_target)[1],
    )
    prov_names, prov_cultures, cultures = names.name_world(
        _rng(config, "names"), facts, config.culture_groups
    )

    dev_rng = _rng(config, "development")
    jitter = dev_rng.integers(-1, 2, size=len(facts))
    province_list: list[Province] = []
    initial_dev: list[int] = []
    for f in facts:
        dev = 1 + int(np.floor(4 * f.fertility + f.coastal + f.river + 0.5)) + int(jitter[f.id])
        dev = max(1, min(10, dev))
        initial_dev.append(dev)
        province_list.append(
            Province(
                id=f.id,
                name=prov_names[f.id],
                culture=prov_cultures[f.id],
                terrain=f.terrain,
                fertility=f.fertility,
                elevation=f.elevation,
                coastal=f.coastal,
                river=f.river,
                lake=f.lake,
                area_cells=f.area_cells,
                seat=f.seat,
                centroid=f.centroid,
                neighbours=f.neighbours,
                island=f.island,
                development=dev,
            )
        )
    grid = Grid(
        width=w,
        height=h,
        sea_level=round(sea_level, 6),
        elevation=elevation.astype("<f4"),
        water=water.astype("u1"),
        river=river.astype("u1"),
        flow=flow.astype("<f4"),
        moisture=wet.astype("<f4"),
        fertility=fert.astype("<f4"),
        terrain=terrain.astype("u1"),
        province=raster.astype("<u2"),
    )
    border_list = [Border(b.a, b.b, b.length, b.river_crossing) for b in border_facts]
    static = static_payload(grid, province_list, border_list, cultures, initial_dev)
    return World(
        config=config,
        grid=grid,
        provinces=province_list,
        borders=border_list,
        cultures=cultures,
        initial_development=initial_dev,
        map_hash=compute_map_hash(grid, static),
    )
