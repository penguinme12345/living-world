"""Provinces: seed placement, region growth, merging, adjacency and per-province facts."""

from __future__ import annotations

import heapq
from collections import deque
from dataclasses import dataclass

import numpy as np

from livingworld.engine.worldgen.climate import TERRAIN_LEGEND, T
from livingworld.engine.worldgen.hydrology import LAKE, LAND, SEA, label_components, neighbours4

NONE = 65535  # "no province" in the uint16 raster


@dataclass(frozen=True)
class ProvinceFacts:
    id: int
    terrain: str
    fertility: float
    elevation: float
    coastal: bool
    river: bool
    lake: bool
    area_cells: int
    seat: tuple[int, int]  # (x, y) cell
    centroid: tuple[float, float]  # (x, y), cell centres at +0.5
    neighbours: tuple[int, ...]
    island: bool  # not on the mainland


@dataclass(frozen=True)
class BorderFacts:
    a: int
    b: int
    length: int
    river_crossing: bool


def _eligible_land(water: np.ndarray, min_cells: int) -> tuple[np.ndarray, np.ndarray, int]:
    """Land cells that can hold provinces: the mainland and islands of at least min_cells."""
    land = water == LAND
    labels, n = label_components(land)
    sizes = np.bincount(labels[labels >= 0], minlength=n)
    mainland = int(np.argmax(sizes))  # first largest
    keep = sizes >= min_cells
    eligible = land & keep[np.where(labels >= 0, labels, 0)]
    return eligible, labels, mainland


def _seed_cells(
    rng: np.random.Generator,
    eligible: np.ndarray,
    labels: np.ndarray,
    fertility: np.ndarray,
    count: int,
) -> list[int]:
    """Farthest-point sampling, distances scaled up on fertile land (denser provinces there)."""
    w = eligible.shape[1]
    cells = np.flatnonzero(eligible.ravel())
    ys, xs = np.divmod(cells, w)
    weight = 0.6 + 0.8 * fertility.ravel()[cells]
    first = int(cells[rng.integers(len(cells))])
    seeds = [first]
    fy, fx = divmod(first, w)
    best = np.hypot(ys - fy, xs - fx) * weight
    for _ in range(count - 1):
        k = int(np.argmax(best))
        seeds.append(int(cells[k]))
        sy, sx = ys[k], xs[k]
        best = np.minimum(best, np.hypot(ys - sy, xs - sx) * weight)
    # Every eligible island gets at least one seed (it is unreachable from the others).
    seeded = {int(labels.ravel()[s]) for s in seeds}
    flat_labels = labels.ravel()
    flat_fert = fertility.ravel()
    for comp in np.unique(flat_labels[cells]):
        if int(comp) not in seeded:
            members = cells[flat_labels[cells] == comp]
            seeds.append(int(members[np.argmax(flat_fert[members])]))
    return seeds


def _grow(
    seeds: list[int],
    eligible: np.ndarray,
    elevation: np.ndarray,
    river: np.ndarray,
    terrain_codes: np.ndarray,
) -> np.ndarray:
    """Multi-source Dijkstra; borders settle along ridges and rivers."""
    h, w = eligible.shape
    flat_ok = eligible.ravel()
    elev = elevation.ravel()
    riv = river.ravel()
    mountain = (terrain_codes.ravel() == T["mountains"]).astype(np.float64)
    owner = np.full(h * w, -1, dtype=np.int64)
    heap: list[tuple[float, int, int, int]] = []
    counter = 0
    for pid, cell in enumerate(seeds):
        heap.append((0.0, counter, cell, pid))
        counter += 1
    heapq.heapify(heap)
    while heap:
        cost, _, cell, pid = heapq.heappop(heap)
        if owner[cell] != -1:
            continue
        owner[cell] = pid
        for j in neighbours4(cell, w, h):
            if flat_ok[j] and owner[j] == -1:
                step = 1.0 + 8.0 * abs(elev[j] - elev[cell]) + 3.0 * riv[j] + 2.0 * mountain[j]
                heapq.heappush(heap, (cost + step, counter, j, pid))
                counter += 1
    return owner.reshape(h, w)


def _edge_pairs(owner: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """All 4-adjacent cell pairs with two different owners: (a, b, cell_i, cell_j) arrays."""
    h, w = owner.shape
    idx = np.arange(h * w).reshape(h, w)
    parts = []
    for a_, b_, ia, ib in (
        (owner[:, :-1], owner[:, 1:], idx[:, :-1], idx[:, 1:]),
        (owner[:-1, :], owner[1:, :], idx[:-1, :], idx[1:, :]),
    ):
        m = (a_ >= 0) & (b_ >= 0) & (a_ != b_)
        parts.append((a_[m], b_[m], ia[m], ib[m]))
    a = np.concatenate([p[0] for p in parts])
    b = np.concatenate([p[1] for p in parts])
    ci = np.concatenate([p[2] for p in parts])
    cj = np.concatenate([p[3] for p in parts])
    return np.minimum(a, b), np.maximum(a, b), ci, cj


def _merge_small(owner: np.ndarray, min_cells: int) -> np.ndarray:
    """Merge provinces below min_cells into the neighbour with the longest shared border."""
    owner = owner.copy()
    while True:
        valid = owner[owner >= 0]
        if valid.size == 0:
            return owner
        n = int(owner.max()) + 1
        sizes = np.bincount(valid, minlength=n)
        small = [p for p in range(n) if 0 < sizes[p] < min_cells]
        if not small:
            return owner
        pid = min(small, key=lambda p: (sizes[p], p))
        a, b, _, _ = _edge_pairs(owner)
        touching = (a == pid) | (b == pid)
        other = np.where(a[touching] == pid, b[touching], a[touching])
        if other.size == 0:
            owner[owner == pid] = -1  # a small isolated islet: no province
            continue
        counts = np.bincount(other, minlength=n)
        target = int(np.argmax(counts))  # longest border, lowest id on ties
        owner[owner == pid] = target


def _renumber(owner: np.ndarray) -> np.ndarray:
    ids = np.unique(owner[owner >= 0])
    lookup = np.full(int(owner.max()) + 2 if owner.max() >= 0 else 1, -1, dtype=np.int64)
    lookup[ids] = np.arange(len(ids))
    return np.where(owner >= 0, lookup[np.maximum(owner, 0)], -1)


def build_provinces(
    rng: np.random.Generator,
    *,
    target: int,
    min_cells: int,
    elevation: np.ndarray,
    sea_level: float,
    water: np.ndarray,
    river: np.ndarray,
    terrain_codes: np.ndarray,
    fertility: np.ndarray,
    min_count: int,
    max_count: int,
) -> tuple[np.ndarray, list[ProvinceFacts], list[BorderFacts]]:
    eligible, labels, mainland = _eligible_land(water, min_cells)
    seeds_wanted = target
    owner = None
    for _attempt in range(6):
        seeds = _seed_cells(rng, eligible, labels, fertility, seeds_wanted)
        owner = _renumber(_merge_small(_grow(seeds, eligible, elevation, river, terrain_codes),
                                       min_cells))  # fmt: skip
        n = int(owner.max()) + 1
        if min_count <= n <= max_count:
            break
        seeds_wanted += (target - n) if n < min_count else -(n - target)
    else:
        raise RuntimeError(f"could not produce {min_count}..{max_count} provinces")
    assert owner is not None
    raster = np.where(owner >= 0, owner, NONE).astype(np.uint16)
    facts, borders = _facts(owner, elevation, sea_level, water, river, terrain_codes, fertility,
                            labels, mainland)  # fmt: skip
    return raster, facts, borders


def _facts(
    owner: np.ndarray,
    elevation: np.ndarray,
    sea_level: float,
    water: np.ndarray,
    river: np.ndarray,
    terrain_codes: np.ndarray,
    fertility: np.ndarray,
    labels: np.ndarray,
    mainland: int,
) -> tuple[list[ProvinceFacts], list[BorderFacts]]:
    w = owner.shape[1]
    n = int(owner.max()) + 1
    flat = owner.ravel()
    inside = flat >= 0
    pid = flat[inside]
    cells = np.flatnonzero(inside)
    ys, xs = np.divmod(cells, w)

    area = np.bincount(pid, minlength=n)
    fert = np.bincount(pid, weights=fertility.ravel()[inside], minlength=n) / area
    land_elev = (elevation.ravel()[inside] - sea_level) / max(1e-9, 1.0 - sea_level)
    elev = np.bincount(pid, weights=np.clip(land_elev, 0, 1), minlength=n) / area
    cx = np.bincount(pid, weights=xs + 0.5, minlength=n) / area
    cy = np.bincount(pid, weights=ys + 0.5, minlength=n) / area
    has_river = np.bincount(pid, weights=river.ravel()[inside], minlength=n) > 0

    def touches(code: int) -> np.ndarray:
        mask = water == code
        near = np.zeros_like(mask)
        near[1:, :] |= mask[:-1, :]
        near[:-1, :] |= mask[1:, :]
        near[:, 1:] |= mask[:, :-1]
        near[:, :-1] |= mask[:, 1:]
        return np.bincount(pid, weights=near.ravel()[inside], minlength=n) > 0

    coastal = touches(SEA)
    lake = touches(LAKE)

    n_terrain = len(TERRAIN_LEGEND)
    tcount = np.bincount(pid * n_terrain + terrain_codes.ravel()[inside].astype(np.int64),
                         minlength=n * n_terrain).reshape(n, n_terrain)  # fmt: skip
    terrain_idx = np.argmax(tcount, axis=1)

    # Seat: the most fertile cell (lowest cell index on ties).
    f_cells = fertility.ravel()[inside]
    order = np.lexsort((cells, -f_cells, pid))
    first = np.ones(len(order), dtype=bool)
    first[1:] = pid[order][1:] != pid[order][:-1]
    seat_cells = cells[order][first]

    a, b, ci, cj = _edge_pairs(owner)
    key = a * 65536 + b
    uniq, counts = np.unique(key, return_counts=True)
    riv = river.ravel()
    crossing_keys = set(np.unique(key[(riv[ci] > 0) | (riv[cj] > 0)]).tolist())
    borders = [
        BorderFacts(int(k // 65536), int(k % 65536), int(c), int(k) in crossing_keys)
        for k, c in zip(uniq.tolist(), counts.tolist(), strict=True)
    ]
    neigh: list[list[int]] = [[] for _ in range(n)]
    for bd in borders:
        neigh[bd.a].append(bd.b)
        neigh[bd.b].append(bd.a)

    comp = labels.ravel()[seat_cells]
    facts = []
    for p in range(n):
        sy, sx = divmod(int(seat_cells[p]), w)
        facts.append(
            ProvinceFacts(
                id=p,
                terrain=TERRAIN_LEGEND[int(terrain_idx[p])],
                fertility=round(float(fert[p]), 4),
                elevation=round(float(elev[p]), 4),
                coastal=bool(coastal[p]),
                river=bool(has_river[p]),
                lake=bool(lake[p]),
                area_cells=int(area[p]),
                seat=(sx, sy),
                centroid=(round(float(cx[p]), 3), round(float(cy[p]), 3)),
                neighbours=tuple(sorted(neigh[p])),
                island=int(comp[p]) != mainland,
            )
        )
    _check_mainland_connected(facts)
    return facts, borders


def _check_mainland_connected(facts: list[ProvinceFacts]) -> None:
    main = [f.id for f in facts if not f.island]
    if not main:
        raise RuntimeError("no mainland provinces")
    seen = {main[0]}
    queue = deque([main[0]])
    while queue:
        p = queue.popleft()
        for q in facts[p].neighbours:
            if q not in seen:
                seen.add(q)
                queue.append(q)
    missing = [p for p in main if p not in seen]
    if missing:
        raise RuntimeError(f"mainland province graph is not connected: {missing[:5]}")
