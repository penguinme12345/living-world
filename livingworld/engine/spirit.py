"""The ambient spiritual-energy field (Step 4): a static, derived value per province.

Spirit is a pure function of the seed and the map's static facts (terrain, rivers, relief, lakes),
so it needs no save file and no event: replay, save/continue and old worlds all recompute the
same numbers. Dense places lie along rivers and mountain ridges ("ley lines"), plus a seeded
local variation smoothed over each province's neighbours.
"""

from __future__ import annotations

import hashlib

from livingworld.engine.state import World

BASE = {
    "mountains": 0.55, "hills": 0.4, "forest": 0.38, "marsh": 0.42, "lake": 0.5, "plains": 0.25,
    "steppe": 0.22, "saltflat": 0.3, "sea": 0.1,
}  # fmt: skip
RIVER_BONUS = 0.18
LAKE_BONUS = 0.1
ELEVATION_BONUS = 0.25  # times the province's normalised elevation


def _jitter(seed: int, pid: int) -> float:
    h = hashlib.blake2b(f"spirit:{seed}:{pid}".encode(), digest_size=4).digest()
    return int.from_bytes(h, "little") / 2**32  # 0..1


def spirit_field(world: World) -> list[float]:
    """Spirit per province, 0..1 (cached on the world)."""
    cached = getattr(world, "_spirit", None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    provs = world.provinces
    top = max((p.elevation for p in provs), default=1.0) or 1.0
    raw = []
    for p in provs:
        v = BASE.get(p.terrain, 0.3)
        v += RIVER_BONUS if p.river else 0.0
        v += LAKE_BONUS if p.lake else 0.0
        v += ELEVATION_BONUS * max(0.0, p.elevation) / top
        v += 0.3 * (_jitter(world.config.seed, p.id) - 0.5)
        raw.append(v)
    out = []
    for p in provs:  # smooth: half own value, half the mean of the neighbours
        nb = [raw[q] for q in p.neighbours]
        mean = sum(nb) / len(nb) if nb else raw[p.id]
        out.append(round(min(1.0, max(0.0, 0.6 * raw[p.id] + 0.4 * mean)), 4))
    world._spirit = out  # type: ignore[attr-defined]
    return out
