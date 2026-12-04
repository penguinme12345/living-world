"""Harvest: in autumn (month 9) each province's harvest is good, ordinary or bad.

Only notable outcomes are recorded (bountiful / poor / failed). The event changes no state by
itself; the development system reacts to it in the same turn.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import EventType, TurnContext, register

NAME = "harvest"
HARVEST_MONTH = 9

register(EventType("province.harvest", NAME, None, description="A notable harvest."))


def quality(roll: float) -> str | None:
    if roll < 0.02:
        return "failed"
    if roll < 0.10:
        return "poor"
    if roll > 0.90:
        return "bountiful"
    return None


def run(ctx: TurnContext) -> None:
    if ctx.date.month != HARVEST_MONTH:
        return
    provinces = ctx.world.provinces
    rolls = ctx.rng.random(len(provinces))
    for p in provinces:
        q = quality(float(rolls[p.id]) + 0.3 * (p.fertility - 0.5))
        if q is None:
            continue
        actors = [] if p.owner is None else [ActorRef(kind="realm", id=p.owner, role="owner")]
        ctx.emit(
            "province.harvest",
            actors=actors,
            place=EntityRef(kind="province", id=p.id),
            details={"quality": q},
            summary_params={"quality": q},
        )
