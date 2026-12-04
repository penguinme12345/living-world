"""Worldgen invariants on the default config (240x160, target 200 provinces) over 8 seeds."""

from __future__ import annotations

from collections import deque
from functools import cache

import numpy as np
import pytest

from livingworld.engine import WorldConfig
from livingworld.engine.config import MAX_PROVINCES, MIN_PROVINCES
from livingworld.engine.state import World
from livingworld.engine.worldgen import TERRAIN_LEGEND, generate
from livingworld.engine.worldgen.hydrology import LAND
from livingworld.engine.worldgen.names import NAME_PATTERN, is_blocked

SEEDS = range(1, 9)
NONE = 65535


@cache
def world(seed: int) -> World:
    return generate(WorldConfig(seed=seed))


@pytest.mark.parametrize("seed", SEEDS)
def test_province_count_and_raster(seed: int) -> None:
    w = world(seed)
    n = len(w.provinces)
    assert MIN_PROVINCES <= n <= MAX_PROVINCES
    raster = w.grid.province
    ids = set(np.unique(raster[raster != NONE]).tolist())
    assert ids == set(range(n)), "every province owns cells and ids are contiguous"
    assert np.all(raster[w.grid.water != LAND] == NONE), "provinces are land only"
    for p in w.provinces:
        assert p.area_cells == int(np.count_nonzero(raster == p.id))
        sx, sy = p.seat
        assert raster[sy, sx] == p.id, "the seat lies inside its province"
        assert p.terrain in TERRAIN_LEGEND and p.terrain not in ("sea", "lake")
        assert 0.0 <= p.fertility <= 1.0 and 0.0 <= p.elevation <= 1.0


@pytest.mark.parametrize("seed", SEEDS)
def test_neighbours_symmetric_and_match_borders(seed: int) -> None:
    w = world(seed)
    pairs = {(b.a, b.b) for b in w.borders}
    assert all(a < b for a, b in pairs)
    for p in w.provinces:
        assert p.id not in p.neighbours
        for q in p.neighbours:
            assert p.id in w.provinces[q].neighbours
            assert (min(p.id, q), max(p.id, q)) in pairs
    mainland = [p for p in w.provinces if not p.island]
    assert len(mainland) >= len(w.provinces) * 0.8
    # mainland graph connected
    seen = {mainland[0].id}
    queue = deque([mainland[0].id])
    while queue:
        for q in w.provinces[queue.popleft()].neighbours:
            if q not in seen:
                seen.add(q)
                queue.append(q)
    assert {p.id for p in mainland} <= seen


@pytest.mark.parametrize("seed", SEEDS[:4])
def test_coastal_flag_matches_raster(seed: int) -> None:
    w = world(seed)
    sea = w.grid.water == 1
    near = np.zeros_like(sea)
    near[1:, :] |= sea[:-1, :]
    near[:-1, :] |= sea[1:, :]
    near[:, 1:] |= sea[:, :-1]
    near[:, :-1] |= sea[:, 1:]
    coastal_ids = set(np.unique(w.grid.province[near & (w.grid.province != NONE)]).tolist())
    assert {p.id for p in w.provinces if p.coastal} == coastal_ids
    assert coastal_ids, "a continent has a coast"


@pytest.mark.parametrize("seed", SEEDS[:4])
def test_rivers_reach_water(seed: int) -> None:
    """Every 8-connected river network touches the sea or a lake."""
    w = world(seed)
    river = w.grid.river.astype(bool) & (w.grid.water == LAND)
    water = w.grid.water != LAND
    h, wd = river.shape
    seen = np.zeros_like(river)
    assert river.any()
    for y0, x0 in zip(*np.nonzero(river), strict=True):
        if seen[y0, x0]:
            continue
        touches = False
        queue = deque([(int(y0), int(x0))])
        seen[y0, x0] = True
        while queue:
            y, x = queue.popleft()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    yy, xx = y + dy, x + dx
                    if not (0 <= yy < h and 0 <= xx < wd):
                        continue
                    if water[yy, xx]:
                        touches = True
                    elif river[yy, xx] and not seen[yy, xx]:
                        seen[yy, xx] = True
                        queue.append((yy, xx))
        assert touches, f"river network at ({x0}, {y0}) never reaches water"


@pytest.mark.parametrize("seed", SEEDS)
def test_names_valid_unique_not_blocked(seed: int) -> None:
    w = world(seed)
    names = [p.name for p in w.provinces]
    assert len(set(n.lower() for n in names)) == len(names)
    for n in names:
        assert NAME_PATTERN.match(n), n
        assert not is_blocked(n), n
    assert len(w.cultures) == w.config.culture_groups
    assert {p.culture for p in w.provinces} <= set(w.cultures)


def test_worldgen_is_deterministic_and_seed_sensitive() -> None:
    a = generate(WorldConfig(seed=1))
    assert a.map_hash == world(1).map_hash
    assert a.static_dict() == world(1).static_dict()
    assert a.map_hash != world(2).map_hash
    assert len({world(s).map_hash for s in SEEDS}) == len(SEEDS)


def test_blocklist() -> None:
    assert not is_blocked("Veialol")
    assert is_blocked("Gondor") and is_blocked("Mordor")
    assert is_blocked("Ashitmere"), "substring entries match anywhere"
