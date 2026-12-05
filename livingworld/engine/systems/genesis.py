"""Genesis (runs once, at world creation, turn 0): records the world and founds the Crowns.

Step 1 realms are ruler-less Crowns: named regions that own provinces so the map has owners.
Rulers arrive in Step 2.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import EventType, TurnContext, register
from livingworld.engine.people import reducers as people_reducers
from livingworld.engine.rng import rng_for

NAME = "genesis"

register(
    EventType(
        "world.created", NAME, people_reducers.world_created,
        description="The world was generated.",
    )
)  # fmt: skip
register(
    EventType(
        "realm.founded", NAME, people_reducers.realm_founded, description="A Crown was founded.",
        also=("instability",)
    )
)  # fmt: skip


def _partition(ctx: TurnContext, count: int) -> tuple[list[int], list[int]]:
    """Capitals by farthest-point sampling over mainland centroids, regions by graph BFS."""
    provinces = ctx.world.provinces
    mainland = [p.id for p in provinces if not p.island]
    count = min(count, len(mainland))
    cx = np.array([p.centroid[0] for p in provinces])
    cy = np.array([p.centroid[1] for p in provinces])
    candidates = np.array(mainland)
    first = int(candidates[ctx.rng.integers(len(candidates))])
    capitals = [first]
    dist = np.hypot(cx[candidates] - cx[first], cy[candidates] - cy[first])
    for _ in range(count - 1):
        k = int(candidates[int(np.argmax(dist))])
        capitals.append(k)
        dist = np.minimum(dist, np.hypot(cx[candidates] - cx[k], cy[candidates] - cy[k]))
    owner = [-1] * len(provinces)
    queue: deque[int] = deque()
    for r, cap in enumerate(capitals):
        owner[cap] = r
        queue.append(cap)
    while queue:
        p = queue.popleft()
        for q in provinces[p].neighbours:
            if owner[q] == -1:
                owner[q] = owner[p]
                queue.append(q)
    for p in range(len(provinces)):  # islands: the Crown with the nearest capital
        if owner[p] == -1:
            d = [np.hypot(cx[p] - cx[c], cy[p] - cy[c]) for c in capitals]
            owner[p] = int(np.argmin(d))
    return capitals, owner


def run(ctx: TurnContext) -> None:
    world = ctx.world
    cfg = world.config
    created = ctx.emit(
        "world.created",
        details={
            "seed": cfg.seed,
            "generator_version": _generator_version(),
            "config_hash": cfg.config_hash(),
            "map_hash": world.map_hash,
            "width": cfg.width,
            "height": cfg.height,
            "provinces": len(world.provinces),
        },
    )
    capitals, owner = _partition(ctx, cfg.realm_count)
    crown = cfg.vocabulary["crown"]
    from livingworld.engine.systems import genesis_people

    plan = genesis_people.plan_titles(world, owner, capitals)
    for r, cap in enumerate(capitals):
        members = [p for p in range(len(owner)) if owner[p] == r]
        ctx.emit(
            "realm.founded",
            actors=[ActorRef(kind="realm", id=r, role="subject")],
            place=EntityRef(kind="province", id=cap),
            details={
                "realm": r,
                "title": plan.crown_title(r),
                "name": f"{crown} of {world.provinces[cap].name}",
                "tier": "crown",
                "capital": cap,
                "provinces": members,
            },
            caused_by=[created],
        )
    genesis_people.emit_titles(ctx, plan, owner, capitals)
    if cfg.peoples:
        from livingworld.engine.systems import wildlife

        wildlife.seed_wild(ctx)
    genesis_people.populate(ctx, plan, rng_for(cfg.seed, "genesis.people", 0))


def _generator_version() -> int:
    from livingworld.engine.worldgen import GENERATOR_VERSION

    return GENERATOR_VERSION
