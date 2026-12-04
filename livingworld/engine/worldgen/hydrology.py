"""Sea level, seas and lakes, depression filling, downhill flow and rivers."""

from __future__ import annotations

import heapq
from collections import deque

import numpy as np

LAND, SEA, LAKE = 0, 1, 2

# 4-neighbourhood offsets (dy, dx), fixed order.
N4 = ((-1, 0), (0, -1), (0, 1), (1, 0))
# 8-neighbourhood for flow, fixed order (tie-break = first in this list).
N8 = ((-1, 0), (0, -1), (0, 1), (1, 0), (-1, -1), (-1, 1), (1, -1), (1, 1))


def neighbours4(index: int, width: int, height: int) -> list[int]:
    y, x = divmod(index, width)
    out = []
    if y > 0:
        out.append(index - width)
    if x > 0:
        out.append(index - 1)
    if x < width - 1:
        out.append(index + 1)
    if y < height - 1:
        out.append(index + width)
    return out


def label_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """4-connected components of ``mask``; labels 0..n-1 in scan order, -1 outside the mask."""
    h, w = mask.shape
    flat = mask.ravel()
    labels = np.full(h * w, -1, dtype=np.int64)
    n = 0
    for start in np.flatnonzero(flat):
        if labels[start] != -1:
            continue
        labels[start] = n
        queue = deque([int(start)])
        while queue:
            i = queue.popleft()
            for j in neighbours4(i, w, h):
                if flat[j] and labels[j] == -1:
                    labels[j] = n
                    queue.append(j)
        n += 1
    return labels.reshape(h, w), n


def classify_water(elevation: np.ndarray, land_fraction: float) -> tuple[np.ndarray, float]:
    """Return (water codes LAND/SEA/LAKE, sea level). Water touching the border is sea."""
    sea_level = float(np.quantile(elevation, 1.0 - land_fraction))
    wet = elevation < sea_level
    labels, n = label_components(wet)
    border = np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]])
    sea_labels = np.zeros(max(n, 1), dtype=bool)
    sea_labels[np.unique(border[border >= 0])] = True
    water = np.full(elevation.shape, LAND, dtype=np.uint8)
    water[wet] = LAKE
    is_sea = wet & sea_labels[np.where(labels >= 0, labels, 0)]
    water[is_sea] = SEA
    return water, sea_level


def priority_flood(elevation: np.ndarray, water: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """Fill depressions so every land cell drains to water (Barnes et al. 2014)."""
    h, w = elevation.shape
    elev = elevation.ravel().astype(np.float64)
    filled = elev.copy()
    done = (water.ravel() != LAND).copy()
    heap: list[tuple[float, int]] = [(float(elev[i]), int(i)) for i in np.flatnonzero(done)]
    heapq.heapify(heap)
    while heap:
        z, i = heapq.heappop(heap)
        for j in neighbours4(i, w, h):
            if not done[j]:
                done[j] = True
                filled[j] = max(elev[j], z + eps)
                heapq.heappush(heap, (float(filled[j]), j))
    return filled.reshape(h, w)


def flow_directions(filled: np.ndarray, water: np.ndarray) -> np.ndarray:
    """Flat index of each land cell's steepest-descent neighbour (D8); -1 for water."""
    h, w = filled.shape
    padded = np.pad(filled, 1, mode="constant", constant_values=np.inf)
    best_drop = np.full((h, w), -np.inf)
    best_dir = np.full((h, w), -1, dtype=np.int64)
    for k, (dy, dx) in enumerate(N8):
        nb = padded[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]
        dist = 1.4142135623730951 if dy and dx else 1.0
        drop = (filled - nb) / dist
        better = drop > best_drop
        best_drop = np.where(better, drop, best_drop)
        best_dir = np.where(better, k, best_dir)
    ys, xs = np.mgrid[0:h, 0:w]
    dys = np.array([d[0] for d in N8])[np.maximum(best_dir, 0)]
    dxs = np.array([d[1] for d in N8])[np.maximum(best_dir, 0)]
    target = (ys + dys) * w + (xs + dxs)
    downhill = (best_drop > 0) & (water == LAND)
    return np.where(downhill, target, -1)


def flow_accumulation(filled: np.ndarray, down: np.ndarray) -> np.ndarray:
    """Cells drained through each cell (each cell contributes 1), highest cells first."""
    acc = np.ones(filled.size, dtype=np.float64)
    order = np.argsort(filled.ravel(), kind="stable")[::-1]
    flat_down = down.ravel()
    for i in order:
        j = flat_down[i]
        if j >= 0:
            acc[j] += acc[i]
    return acc.reshape(filled.shape)


def rivers(acc: np.ndarray, water: np.ndarray, quantile: float) -> np.ndarray:
    land = water == LAND
    threshold = float(np.quantile(acc[land], quantile))
    return (land & (acc >= threshold)).astype(np.uint8)


def distance_from(sources: np.ndarray) -> np.ndarray:
    """4-neighbour BFS distance (in cells) from any True cell; large where unreachable."""
    h, w = sources.shape
    dist = np.full(h * w, h + w, dtype=np.int64)
    queue: deque[int] = deque()
    for i in np.flatnonzero(sources.ravel()):
        dist[i] = 0
        queue.append(int(i))
    while queue:
        i = queue.popleft()
        d = dist[i] + 1
        for j in neighbours4(i, w, h):
            if dist[j] > d:
                dist[j] = d
                queue.append(j)
    return dist.reshape(h, w)
