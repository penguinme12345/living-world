"""Succession: resolves this turn's deaths of title holders, then keeps regencies honest.

Runs after health and family, so every death of the turn (illness, old age, childbirth) is
known. Regencies are checked first (a ward may have come of age, a regent may have died), then
each dead holder's estate is passed on (``people/succession.py``).
"""

from __future__ import annotations

from livingworld.contracts import ActorRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people import succession as law

NAME = "succession"
MIN_ESTATE = 40


def run(ctx: TurnContext) -> None:
    ps = ctx.world.people
    law.maintain_regencies(ctx)
    for ev in ctx.events_this_turn("character.died"):
        cid = ev.details["character"]
        dead = ps.characters[cid]
        prim = ps.primary_title(dead)
        prim_id = None if prim is None else prim.id
        if dead.titles:
            law.resolve_estate(ctx, cid, ev.id)
        inherit_gold(ctx, cid, prim_id, ev.id)
    ops.sweep_extinct(ctx)


def inherit_gold(ctx: TurnContext, cid: int, primary: int | None, death: int) -> None:
    """The dead's gold (or debt) and open loans go to the heir of his primary title; a landless
    man's go to his eldest living child; with nobody they dissolve (loans default or lapse)."""
    ps = ctx.world.people
    pol = ctx.world.politics
    dead = ps.characters[cid]
    loan_ids = [i for i in pol.open_loans if cid in (pol.loans[i].borrower, pol.loans[i].lender)]
    if abs(dead.gold) < MIN_ESTATE and not loan_ids:
        return  # a trifle is not worth an event
    heir: int | None = None
    if primary is not None:
        h = ps.titles[primary].holder
        if h is not None and h != cid and ps.characters[h].living:
            heir = h
    if heir is None:
        kids = sorted(
            (k for k in dead.children if ps.characters[k].living),
            key=lambda k: (ps.characters[k].birth_turn, k),
        )
        heir = kids[0] if kids else None
    actors = [ActorRef(kind="character", id=cid, role="dead")]
    if heir is not None:
        actors += ops.char_actors(ps, heir, "heir", "heir_house")
    if dead.house is not None:
        actors += ops.house_actor(dead.house, "house")
    reason = "inheritance" if heir is not None else "dissolved"
    ctx.emit(
        "treasury.inherited",
        actors=actors,
        place=ops.seat_place(ctx.world, dead.house),
        details={"from": cid, "to": heir, "gold": dead.gold, "loans": loan_ids, "reason": reason},
        caused_by=[death],
        summary_params={"gold": dead.gold, "reason": reason},
    )
