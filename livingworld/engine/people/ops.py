"""Shared helpers for systems that create people: trait and aptitude rolls, actor lists and
house-extinction bookkeeping. Rolls draw from the calling system's RNG stream."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import numpy as np

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.people.species import get_species
from livingworld.engine.people.state import Character, PeopleState

if TYPE_CHECKING:
    from livingworld.engine.events import TurnContext
    from livingworld.engine.state import World

TRAIT_PAIRS: tuple[tuple[str, str], ...] = (
    ("steadfast", "fickle"),
    ("open-handed", "grasping"),
    ("bold", "wary"),
    ("truthful", "guileful"),
    ("warm", "cold"),
    ("proud", "meek"),
    ("long-memoried", "forgetful"),
)
INHERIT_TRAIT = 0.35
#: poles from different pairs that still contradict each other (never held together)
CROSS_CONFLICTS: frozenset[frozenset[str]] = frozenset({frozenset({"bold", "meek"})})


def conflicts(trait: str, held: Iterable[str]) -> bool:
    return any(frozenset({trait, h}) in CROSS_CONFLICTS for h in held)


def coherent(traits: Iterable[str]) -> list[str]:
    """``traits`` without any pole that contradicts an earlier one."""
    out: list[str] = []
    for t in traits:
        if not conflicts(t, out):
            out.append(t)
    return out


def roll_traits(rng: np.random.Generator, parents: tuple[Character, ...] = ()) -> list[str]:
    """3 to 5 traits, at most one pole per pair; each parent's pole is inherited with
    probability 0.35, the rest is rolled."""
    want = 3 + int(rng.integers(0, 3))
    chosen: dict[int, str] = {}
    for pi, (lo, hi) in enumerate(TRAIT_PAIRS):
        for parent in parents:
            for pole in (lo, hi):
                if (
                    pole in parent.traits
                    and pi not in chosen
                    and rng.random() < INHERIT_TRAIT
                    and not conflicts(pole, chosen.values())
                ):
                    chosen[pi] = pole
    order = list(rng.permutation(len(TRAIT_PAIRS)))
    for pi in order:
        if len(chosen) >= want:
            break
        pi = int(pi)
        if pi not in chosen:
            pole = TRAIT_PAIRS[pi][int(rng.integers(0, 2))]
            if conflicts(pole, chosen.values()):
                pole = TRAIT_PAIRS[pi][1 - TRAIT_PAIRS[pi].index(pole)]
            chosen[pi] = pole
    keep = sorted(chosen)[:5]
    return [chosen[i] for i in keep]


def roll_aptitudes(rng: np.random.Generator, parents: tuple[Character, ...] = ()) -> list[int]:
    out = []
    for i in range(5):
        if parents:
            mean = sum(p.aptitudes[i] for p in parents) / len(parents)
            v = mean + rng.normal(0.0, 2.5)
        else:
            v = rng.normal(8.0, 4.0)
        out.append(int(min(20, max(0, round(v)))))
    return out


def roll_fertility(rng: np.random.Generator, parents: tuple[Character, ...] = ()) -> float:
    if parents:
        mean = sum(p.base_fertility for p in parents) / len(parents)
        return round(float(min(1.5, max(0.5, mean + rng.normal(0.0, 0.1)))), 3)
    return round(float(0.5 + rng.random()), 3)


def roll_health(rng: np.random.Generator) -> int:
    return int(min(100, max(40, round(rng.normal(78.0, 12.0)))))


def roll_essence(species: str, rng: np.random.Generator) -> float:
    return round(get_species(species).essence * float(0.9 + 0.2 * rng.random()), 2)


def child_species(mother: Character, father: Character, rng: np.random.Generator) -> str:
    if mother.species == father.species:
        return mother.species
    return mother.species if rng.random() < 0.5 else father.species


# ---- actors ----------------------------------------------------------------------------------


def house_actor(hid: int | None, role: str = "house") -> list[ActorRef]:
    return [] if hid is None else [ActorRef(kind="house", id=hid, role=role)]


def char_actors(
    ps: PeopleState, cid: int, role: str = "character", house_role: str = "house"
) -> list[ActorRef]:
    c = ps.characters[cid]
    return [ActorRef(kind="character", id=cid, role=role), *house_actor(c.house, house_role)]


def seat_place(world: World, hid: int | None) -> EntityRef | None:
    if hid is None:
        return None
    seat = world.people.houses[hid].seat
    return None if seat is None else EntityRef(kind="province", id=seat)


def title_place(world: World, tid: int) -> EntityRef | None:
    """The province a title is seated at: a hold's own, a march's or Crown's seat hold."""
    t = world.people.titles[tid]
    if t.province is not None:
        return EntityRef(kind="province", id=t.province)
    if t.tier == 2 and t.realm is not None:
        return EntityRef(kind="province", id=world.realms[t.realm].capital)
    if t.holds:
        return EntityRef(kind="province", id=t.holds[0])
    return None


def appeared_details(
    cid: int,
    *,
    name: str,
    sex: str,
    birth_turn: int,
    culture: str,
    house: int | None,
    origin: str,
    species: str,
    essence: float,
    aptitudes: list[int],
    traits: list[str],
    fertility: float,
    health: int,
) -> dict[str, Any]:
    return {
        "character": cid,
        "name": name,
        "sex": sex,
        "birth_turn": birth_turn,
        "culture": culture,
        "house": house,
        "origin": origin,
        "species": species,
        "essence": essence,
        "aptitudes": aptitudes,
        "traits": traits,
        "base_fertility": fertility,
        "health": health,
    }


def maybe_extinct(
    ctx: TurnContext,
    hid: int | None,
    last: int,
    how: str,
    cause: int | None,
    into: int | None = None,
) -> None:
    """Note that house ``hid`` may have lost its last member. The ``house.extinct`` event is
    emitted by :func:`sweep_extinct` at the end of the turn, after any title has passed on."""
    if hid is None:
        return
    ps = ctx.world.people
    h = ps.houses[hid]
    if h.members or h.extinct_turn is not None or hid in ps.pending_extinct:
        return
    ps.pending_extinct[hid] = (last, how, cause, into)


def sweep_extinct(ctx: TurnContext) -> None:
    """Emit ``house.extinct`` for every noted house that is still without members."""
    ps = ctx.world.people
    pending = ps.pending_extinct
    if not pending:
        return
    for hid in sorted(pending):
        last, how, cause, into = pending[hid]
        h = ps.houses[hid]
        if h.members or h.extinct_turn is not None:
            continue
        actors = [
            ActorRef(kind="house", id=hid, role="house"),
            ActorRef(kind="character", id=last, role="last_member"),
        ]
        details: dict[str, int | str] = {"house": hid, "last_member": last, "how": how}
        if how == "line_moved" and into is not None:
            actors.append(ActorRef(kind="house", id=into, role="into_house"))
            details["into"] = into
        ctx.emit(
            "house.extinct",
            actors=actors,
            place=seat_place(ctx.world, hid),
            details=details,
            caused_by=[] if cause is None else [cause],
            summary_params={"how": how},
            summary_key=f"house.extinct.{how}" if how != "died" else None,
        )
    pending.clear()


def emit_appeared(
    ctx: TurnContext,
    rng: np.random.Generator,
    *,
    sex: str,
    species: str,
    culture: str,
    house: int | None,
    origin: str,
    age_years: int,
    parents: tuple[int, int] | None = None,
    caused_by: list[int] | None = None,
    place: EntityRef | None = None,
) -> int:
    """Create a character who was not born in the simulation (genesis people, lowborn spouses,
    raised household men). Draws names, aptitudes, traits and health from ``rng``."""
    from livingworld.engine.people.names import given_name

    world = ctx.world
    ps = world.people
    cid = len(ps.characters)
    mother = father = None
    parent_chars: tuple[Character, ...] = ()
    if parents is not None:
        father, mother = parents
        parent_chars = (ps.characters[father], ps.characters[mother])
    name = given_name(ps, world.config.seed, world.cultures, culture, sex, rng)
    birth_turn = ctx.turn - age_years * 12 - int(rng.integers(0, 12))
    details = appeared_details(
        cid,
        name=name,
        sex=sex,
        birth_turn=birth_turn,
        culture=culture,
        house=house,
        origin=origin,
        species=species,
        essence=roll_essence(species, rng),
        aptitudes=roll_aptitudes(rng, parent_chars),
        traits=roll_traits(rng, parent_chars),
        fertility=roll_fertility(rng, parent_chars),
        health=roll_health(rng),
    )
    if parents is not None:
        details["father"], details["mother"] = father, mother
    ctx.emit(
        "character.appeared",
        actors=[
            ActorRef(kind="character", id=cid, role="character"),
            *house_actor(house),
        ],
        place=place if place is not None else seat_place(world, house),
        details=details,
        caused_by=caused_by or [],
        summary_params={"age": age_years, "origin": origin, "species": species},
    )
    return cid


def emit_married(ctx: TurnContext, a: int, b: int, caused_by: list[int] | None = None) -> int:
    ps = ctx.world.people
    ca, cb = ps.characters[a], ps.characters[b]
    actors = [
        ActorRef(kind="character", id=a, role="character"),
        ActorRef(kind="character", id=b, role="spouse"),
        *house_actor(ca.house, "house"),
        *house_actor(cb.house, "spouse_house"),
    ]
    place = seat_place(ctx.world, ca.house) or seat_place(ctx.world, cb.house)
    return ctx.emit(
        "character.married",
        actors=actors,
        place=place,
        details={"character": a, "spouse": b},
        caused_by=caused_by or [],
        summary_params={"age": ca.age(ctx.turn), "spouse_age": cb.age(ctx.turn)},
    )


def emit_title_passed(
    ctx: TurnContext,
    title_id: int,
    to: int,
    reason: str,
    caused_by: list[int] | None = None,
    extra: dict[str, int | None] | None = None,
) -> int:
    world = ctx.world
    ps = world.people
    t = ps.titles[title_id]
    prev = t.holder
    heir = ps.characters[to]
    actors = [
        ActorRef(kind="title", id=title_id, role="title"),
        ActorRef(kind="character", id=to, role="heir"),
        *house_actor(heir.house, "house"),
    ]
    if prev is not None:
        actors.append(ActorRef(kind="character", id=prev, role="previous"))
        actors.extend(house_actor(ps.characters[prev].house, "previous_house"))
        if reason == "grant":
            actors.append(ActorRef(kind="character", id=prev, role="granter"))
    return ctx.emit(
        "title.passed",
        actors=actors,
        place=title_place(world, title_id),
        details={
            "title": title_id,
            "from": prev,
            "to": to,
            "reason": reason,
            "law": t.law,
            **(extra or {}),
        },
        caused_by=caused_by or [],
        summary_params={"reason": reason, "law": t.law},
        summary_key=f"title.passed.{reason}",
    )


def emit_liege_changed(
    ctx: TurnContext,
    title_id: int,
    liege: int,
    caused_by: list[int] | None = None,
    extra: dict[str, int | None] | None = None,
) -> int:
    world = ctx.world
    ps = world.people
    t = ps.titles[title_id]
    actors = [
        ActorRef(kind="title", id=title_id, role="title"),
        ActorRef(kind="title", id=liege, role="liege"),
    ]
    if t.holder is not None:
        actors.append(ActorRef(kind="character", id=t.holder, role="holder"))
        actors.extend(house_actor(ps.characters[t.holder].house, "house"))
    return ctx.emit(
        "title.liege_changed",
        actors=actors,
        place=title_place(world, title_id),
        details={"title": title_id, "liege": liege, "previous": t.liege, **(extra or {})},
        caused_by=caused_by or [],
    )


def emit_house_founded(
    ctx: TurnContext,
    *,
    name: str,
    founder: int,
    parent_house: int | None,
    seat: int | None,
    origin: str,
    members: list[int],
    caused_by: list[int] | None = None,
) -> int:
    ps = ctx.world.people
    hid = len(ps.houses)
    actors = [ActorRef(kind="house", id=hid, role="house"),
              ActorRef(kind="character", id=founder, role="founder")]  # fmt: skip
    actors.extend(house_actor(parent_house, "parent_house"))
    place = None if seat is None else EntityRef(kind="province", id=seat)
    return ctx.emit(
        "house.founded",
        actors=actors,
        place=place,
        details={
            "house": hid, "name": name, "founder": founder, "parent_house": parent_house,
            "seat": seat, "origin": origin, "members": members,
        },
        caused_by=caused_by or [],
        summary_params={"origin": origin},
        summary_key=f"house.founded.{origin}",
    )  # fmt: skip
