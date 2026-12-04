"""Family: births. Each month every married woman in court may bear a child.

The chance is the base rate times the couple's fertility, an age curve over the species'
fertile years, a decay with the number of living children and a gap since the last birth.
The child's house is the higher-ranked parent's (D-24 answer 1); on a tie, the father's, except that
a house down to two living members is carried on by the mother's children.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people.names import given_name
from livingworld.engine.people.species import demography, get_species
from livingworld.engine.people.state import Character
from livingworld.engine.systems.health import emit_death

NAME = "family"
ENDANGERED = 3  # a house with this few living members is dying out


def age_curve(f: float) -> float:
    """Birth-chance multiplier at fraction ``f`` of the fertile span."""
    if f < 0.0 or f >= 1.0:
        return 0.0
    if f < 0.15:
        return 0.7
    if f < 0.55:
        return 1.0
    if f < 0.8:
        return 0.6
    return 0.25


def birth_chance(ctx: TurnContext, mother: Character, father: Character) -> float:
    ps = ctx.world.people
    cfg = demography()["births"]
    sp = get_species(mother.species)
    age = (ctx.turn - mother.birth_turn) / 12.0
    span = cfg["fertile_span_years"] * sp.scale
    f = (age - sp.maturity_age) / span
    curve = age_curve(f)
    if curve == 0.0:
        return 0.0
    if mother.children:
        last = ps.characters[mother.children[-1]]
        if ctx.turn - last.birth_turn < cfg["min_gap_months"] * sp.scale:
            return 0.0
    living = sum(1 for k in mother.children if ps.characters[k].death_turn is None)
    fert = (mother.base_fertility + father.base_fertility) / 2.0 * sp.fertility
    fert *= get_species(father.species).fertility ** 0.5
    if mother.species != father.species:
        fert *= 0.5
    return float(cfg["monthly"] * fert * curve * cfg["per_child_decay"] ** living)


def run(ctx: TurnContext) -> None:
    world = ctx.world
    ps = world.people
    chars = ps.characters
    women = [
        chars[i]
        for i in ps.living
        if chars[i].sex == "female" and chars[i].spouse is not None
        and chars[chars[i].spouse].living  # type: ignore[index]
    ]  # fmt: skip
    if not women:
        return
    rolls = ctx.rng.random(len(women))
    cfg = demography()["births"]
    for w, roll in zip(women, rolls, strict=True):
        if roll >= 4 * cfg["monthly"]:  # no chance exceeds this; skips the rest cheaply
            continue
        h = chars[w.spouse]  # type: ignore[index]
        if not (w.living and h.living) or roll >= birth_chance(ctx, w, h):
            continue
        _birth(ctx, w, h, cfg["childbirth_death"])


def _birth(ctx: TurnContext, mother: Character, father: Character, death_chance: float) -> None:
    world = ctx.world
    ps = world.people
    rng = ctx.rng
    rm, rf = ps.rank(mother), ps.rank(father)
    house = mother.house if rm > rf else father.house
    if house is None:
        house = mother.house if father.house is None else father.house
    if (
        mother.house is not None
        and mother.house != house
        and len(ps.houses[mother.house].members) <= ENDANGERED
        and (father.house is None or len(ps.houses[father.house].members) > ENDANGERED)
    ):
        house = mother.house  # a child may carry on a house that is dying out
    species = ops.child_species(mother, father, rng)
    sex = "male" if rng.random() < 0.5 else "female"
    culture = father.culture
    cid = len(ps.characters)
    name = given_name(ps, world.config.seed, world.cultures, culture, sex, rng)
    parents = (mother, father)
    actors = [
        ActorRef(kind="character", id=cid, role="child"),
        ActorRef(kind="character", id=mother.id, role="mother"),
        ActorRef(kind="character", id=father.id, role="father"),
        *ops.house_actor(house, "house"),
    ]
    if mother.house is not None and mother.house != house:
        actors.extend(ops.house_actor(mother.house, "mother_house"))
    if father.house is not None and father.house != house:
        actors.extend(ops.house_actor(father.house, "father_house"))
    ev = ctx.emit(
        "character.born",
        actors=actors,
        place=ops.seat_place(world, house),
        details={
            "character": cid, "name": name, "sex": sex, "mother": mother.id,
            "father": father.id, "house": house, "culture": culture, "species": species,
            "essence": ops.roll_essence(species, rng),
            "aptitudes": ops.roll_aptitudes(rng, parents),
            "traits": ops.roll_traits(rng, parents),
            "base_fertility": ops.roll_fertility(rng, parents),
            "health": ops.roll_health(rng),
        },
        summary_params={"sex": sex, "species": species},
    )  # fmt: skip
    if rng.random() < death_chance:
        emit_death(ctx, mother.id, "childbirth", [ev])


__all__ = ["NAME", "run"]
