"""Essence (Step 4a): each being's held spiritual energy refills from the land it lives on.

A being's capacity is ``Character.essence`` (rolled at appearance). Once a year, in the last
month, ``essence.year_tallied`` (bookkeeping) lists every living character whose held energy
changed: it climbs by ``capacity * RATE * spirit * magic_affinity`` toward capacity, where
spirit is the ambient field (``engine/spirit.py``) at the character's home province. Nothing
spends essence yet; skills and naming (Step 4b) will.
"""

from __future__ import annotations

from typing import Any

from livingworld.engine.events import EventType, TurnContext, register
from livingworld.engine.people.species import get_species
from livingworld.engine.reducers import ReducerError
from livingworld.engine.spirit import spirit_field
from livingworld.engine.state import World

NAME = "essence"
MONTH = 12
RATE = 0.35


def essence_year_tallied(world: World, record: Any) -> None:
    ps = world.people
    for cid, value in record.details["values"]:
        if type(cid) is not int or not 0 <= cid < len(ps.characters):
            raise ReducerError(f"event {record.id}: no character {cid!r}")
        ps.characters[cid].essence_now = float(value)


register(
    EventType(
        "essence.year_tallied", NAME, essence_year_tallied, bookkeeping=True,
        description="Beings drew spiritual energy from the land.",
    )
)  # fmt: skip


def home_province(world: World, cid: int) -> int:
    ps = world.people
    c = ps.characters[cid]
    t = ps.primary_title(c)
    if t is not None:
        if t.province is not None:
            return t.province
        if t.tier == 2 and t.realm is not None:
            return world.realms[t.realm].capital
        if t.holds:
            return t.holds[0]
    if c.house is not None:
        seat = ps.houses[c.house].seat
        if seat is not None:
            return seat
    return 0


def run(ctx: TurnContext) -> None:
    if ctx.date.month != MONTH:
        return
    world = ctx.world
    ps = world.people
    spirit = spirit_field(world)
    values: list[list[float]] = []
    for cid in ps.living:
        c = ps.characters[cid]
        if c.essence_now >= c.essence:
            continue
        gain = (
            c.essence
            * RATE
            * spirit[home_province(world, cid)]
            * get_species(c.species).magic_affinity
        )
        new = round(min(c.essence, c.essence_now + gain), 2)
        if new != c.essence_now:
            values.append([cid, new])
    if values:
        ctx.emit(
            "essence.year_tallied",
            details={"year": ctx.date.year, "values": values},
            summary_params={"year": ctx.date.year},
        )
