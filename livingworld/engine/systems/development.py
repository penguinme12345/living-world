"""Development: reacts to notable harvests and drifts slowly toward what the land supports."""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import EventType, TurnContext, register
from livingworld.engine.reducers import development_changed

NAME = "development"
MIN_DEV, MAX_DEV = 1, 10
WAR_DAMAGE_MONTH = 10
DRIFT_CHANCE = 0.004  # per province per month
# harvest quality -> (change, probability, reason)
HARVEST_EFFECT = {
    "bountiful": (+1, 0.5, "bountiful_harvest"),
    "poor": (-1, 0.5, "poor_harvest"),
    "failed": (-1, 0.9, "failed_harvest"),
}

register(EventType("province.development_changed", NAME, development_changed, also=("economy",)))


def target_development(fertility: float, coastal: bool, river: bool) -> int:
    return max(MIN_DEV, min(MAX_DEV, 1 + int(6 * fertility + coastal + river + 0.5)))


def run(ctx: TurnContext) -> None:
    world = ctx.world
    rng = ctx.rng
    harvests = ctx.events_this_turn("province.harvest")
    harvest_rolls = rng.random(len(harvests))  # drawn first, in event-id order
    drift_rolls = rng.random(len(world.provinces))
    war_rolls = rng.random(len(world.provinces))  # drawn after the Step 2 draws: no reshuffle
    changed: set[int] = set()

    def change(pid: int, to: int, reason: str, cause: list[int]) -> None:
        p = world.provinces[pid]
        actors = [] if p.owner is None else [ActorRef(kind="realm", id=p.owner, role="owner")]
        ctx.emit(
            "province.development_changed",
            actors=actors,
            place=EntityRef(kind="province", id=pid),
            details={"from": p.development, "to": to, "reason": reason},
            caused_by=cause,
            summary_params={"from": p.development, "to": to, "reason": reason},
        )
        changed.add(pid)

    for event, roll in zip(harvests, harvest_rolls, strict=True):
        assert event.place is not None
        delta, chance, reason = HARVEST_EFFECT[event.details["quality"]]
        p = world.provinces[event.place.id]
        new = max(MIN_DEV, min(MAX_DEV, p.development + delta))
        if roll < chance and new != p.development:
            change(p.id, new, reason, [event.id])

    if ctx.date.month == WAR_DAMAGE_MONTH:
        for p in world.provinces:  # lasting damage from war (Step 3b)
            if p.devastation > 0.3 and p.development > MIN_DEV and war_rolls[p.id] < 0.3:
                change(p.id, p.development - 1, "devastation", [])

    for p in world.provinces:
        if p.id in changed or drift_rolls[p.id] >= DRIFT_CHANCE:
            continue
        target = target_development(p.fertility, p.coastal, p.river)
        if target != p.development:
            step = 1 if target > p.development else -1
            change(p.id, p.development + step, "drift", [])
