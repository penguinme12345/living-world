"""Crowd tier: each province's aggregate population and unrest (no individual commoners).

Once a year, in autumn right after the harvest, a bookkeeping ``crowd.year_tallied`` event
applies a deterministic formula (``people/reducers.tally``) over every province. The small random
shocks and the harvest outcomes it uses are listed in the event's details, so replay needs no
RNG. When a province's unrest first crosses 0.5 or 0.8, ``province.unrest_rose`` is emitted;
nothing reacts to it before Step 3d.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people.reducers import tally
from livingworld.engine.systems.harvest import HARVEST_MONTH

NAME = "crowd"
LEVELS = ((0.8, 2), (0.5, 1))
FAMINE_DROP = 0.92  # a yearly fall of 8% or more is a famine worth recording


def run(ctx: TurnContext) -> None:
    if ctx.date.month != HARVEST_MONTH:
        return
    world = ctx.world
    n = len(world.provinces)
    g = ctx.rng.normal(0.0, 0.004, n)
    u = ctx.rng.normal(0.0, 0.02, n)
    harvests = [
        [e.place.id, e.details["quality"]]
        for e in ctx.events_this_turn("province.harvest")
        if e.place is not None
    ]
    details = {
        "year": ctx.date.year,
        "shocks": [[round(float(g[i]), 4), round(float(u[i]), 4)] for i in range(n)],
        "harvests": harvests,
    }
    pops, _ = tally(world, details)
    before = [p.population for p in world.provinces]
    details["population"] = sum(pops)
    tally_id = ctx.emit(
        "crowd.year_tallied",
        details=details,
        summary_params={"year": ctx.date.year, "population": details["population"]},
    )
    ps = world.people
    for p, old in zip(world.provinces, before, strict=True):
        if p.population < old * FAMINE_DROP and old > 200:
            holder = ps.titles[p.id].holder if p.id < len(ps.titles) else None
            actors = [] if p.owner is None else [ActorRef(kind="realm", id=p.owner, role="realm")]
            if holder is not None:
                actors.append(ActorRef(kind="character", id=holder, role="holder"))
            cause = "war" if p.devastation > 0.1 else "harvest"
            ctx.emit(
                "province.famine",
                actors=actors,
                place=EntityRef(kind="province", id=p.id),
                details={
                    "population_before": old,
                    "population_after": p.population,
                    "cause": cause,
                },
                caused_by=[tally_id],
                summary_params={"cause": cause},
            )
    for p in world.provinces:
        for threshold, level in LEVELS:
            if p.unrest >= threshold:
                if level > p.unrest_level:
                    holder = ps.titles[p.id].holder if p.id < len(ps.titles) else None
                    actors: list[ActorRef] = []
                    if holder is not None:
                        actors.append(ActorRef(kind="character", id=holder, role="holder"))
                        hh = ps.characters[holder].house
                        if hh is not None:
                            actors.append(ActorRef(kind="house", id=hh, role="house"))
                    ctx.emit(
                        "province.unrest_rose",
                        actors=actors,
                        place=EntityRef(kind="province", id=p.id),
                        details={"level": threshold, "unrest": p.unrest},
                        caused_by=[tally_id],
                        summary_params={"level": threshold},
                    )
                break
