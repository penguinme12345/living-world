"""Succession: resolves this turn's deaths of title holders, then keeps regencies honest.

Runs after health and family, so every death of the turn (illness, old age, childbirth) is
known. Regencies are checked first (a ward may have come of age, a regent may have died), then
each dead holder's estate is passed on (``people/succession.py``).
"""

from __future__ import annotations

from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people import succession as law

NAME = "succession"


def run(ctx: TurnContext) -> None:
    ps = ctx.world.people
    law.maintain_regencies(ctx)
    for ev in ctx.events_this_turn("character.died"):
        cid = ev.details["character"]
        if ps.characters[cid].titles:
            law.resolve_estate(ctx, cid, ev.id)
    ops.sweep_extinct(ctx)
