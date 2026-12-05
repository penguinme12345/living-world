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
        inherit_grudges(ctx, cid, ev.id)
    ops.sweep_extinct(ctx)


GRUDGE_REASONS = ("murdered_kin", "kin_executed", "betrayed", "exposed", "dispossessed")
GRUDGE_SHARE = 0.7
GRUDGE_FLOOR = 25


def inherit_grudges(ctx: TurnContext, cid: int, death: int) -> None:
    """A grudge for a slain kinsman passes to the dead man's living children (weaker)."""
    ps = ctx.world.people
    dead = ps.characters[cid]
    heirs = [k for k in dead.children if ps.characters[k].living][:2]
    if not heirs:
        return
    for o in list(dead.opinions):
        if o[2] not in GRUDGE_REASONS or o[1] > -GRUDGE_FLOOR:
            continue
        if not ps.characters[o[0]].living:
            continue
        for h in heirs:
            if h == o[0]:
                continue
            ctx.emit(
                "opinion.formed",
                actors=[
                    *ops.char_actors(ps, h, "character", "house"),
                    ActorRef(kind="character", id=o[0], role="target"),
                ],
                details={
                    "character": h,
                    "target": o[0],
                    "value": int(o[1] * GRUDGE_SHARE),
                    "reason": o[2],
                    "half_life": float(o[4]),
                    "inherited_from": cid,
                },
                caused_by=[death],
                visibility="secret" if o[2] == "murdered_kin" else "public",
                summary_params={"reason": o[2], "value": int(o[1] * GRUDGE_SHARE)},
                summary_key=f"opinion.formed.{o[2]}",
            )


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
