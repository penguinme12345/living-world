"""Health: illness and mortality, once a month over the living.

Mechanics read the truth directly. One vectorised draw per turn covers every living character;
only the few hits are handled in Python. An illness's whole outcome (length, whether it kills)
is decided when it begins and carried in ``character.fell_ill``, so replay needs no RNG and the
health system only has to look for illnesses that end this turn.
"""

from __future__ import annotations

import numpy as np

from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people.species import demography, species_table

NAME = "health"


def mortality_cause(mage: float, ill: bool, old_from: float, u: float, mishap: float) -> str:
    """Cause of a death from the background mortality. ``u`` is the death roll rescaled to
    [0, 1): only a small share of adult deaths are accidents, none for children."""
    if ill:
        return "illness"
    if mage < 5:
        return "infancy"
    if mage >= old_from:
        return "old_age"
    if mage >= 15 and u < mishap:
        return "mishap"
    return "illness"


def emit_death(
    ctx: TurnContext,
    cid: int,
    cause: str,
    caused_by: list[int] | None = None,
    apparent: str | None = None,
) -> int:
    world = ctx.world
    c = world.people.characters[cid]
    age = c.age(ctx.turn)
    house = c.house
    ps = world.people
    actors = ops.char_actors(ps, cid)
    if c.spouse is not None and ps.characters[c.spouse].house != c.house:
        actors.extend(ops.house_actor(ps.characters[c.spouse].house, "spouse_house"))
    ev = ctx.emit(
        "character.died",
        actors=actors,
        place=ops.seat_place(world, house),
        details={
            "character": cid,
            "cause": cause,
            "age": age,
            **({} if apparent is None else {"apparent_cause": apparent}),
        },
        caused_by=caused_by or [],
        summary_params={"cause": apparent or cause, "age": age},
    )
    ops.maybe_extinct(ctx, house, cid, "died", ev)
    return ev


def run(ctx: TurnContext) -> None:
    world = ctx.world
    ps = world.people
    turn = ctx.turn
    chars = ps.characters
    living = list(ps.living)
    n = len(living)
    if n == 0:
        return
    dem = demography()
    mort, ill_cfg = dem["mortality"], dem["illness"]
    rolls = ctx.rng.random((n, 2))
    table = species_table()
    scale = {sid: sp.scale for sid, sp in table.items()}

    # illnesses that end this turn
    for cid in sorted(ps.ill):
        c = chars[cid]
        name, severity, ends, fatal = c.illness  # type: ignore[misc]
        if ends > turn:
            continue
        fell: list[int] = []
        if fatal:
            emit_death(ctx, cid, "illness", fell)
        else:
            ctx.emit(
                "character.recovered",
                actors=ops.char_actors(ps, cid),
                place=ops.seat_place(world, c.house),
                details={"character": cid, "illness": name, "health": min(100, c.health + 15)},
                caused_by=fell,
                summary_params={"illness": name},
            )

    objs = [chars[i] for i in living]
    ages = np.array([(turn - c.birth_turn) / 12.0 for c in objs], dtype=float)
    mage = ages / np.array([scale[c.species] for c in objs])
    health = np.array([c.health for c in objs], dtype=float)
    risk = np.array(
        [
            mort["bold_risk"] if "bold" in c.traits else mort["wary_risk"] if "wary" in c.traits
            else 1.0
            for c in objs
        ]
    )  # fmt: skip
    adult = mort["adult_base"] * np.exp(mort["adult_slope"] * (mage - mort["adult_from"]))
    annual = np.where(
        mage < 1,
        mort["infant_annual"],
        np.where(
            mage < 5,
            mort["child_annual"],
            np.where(mage < 15, mort["youth_annual"], np.maximum(adult, mort["youth_annual"])),
        ),
    )
    hm = np.clip(1.0 + (mort["health_pivot"] - health) / 40.0, 0.5, 3.0)
    p_die = annual * hm * risk / 12.0
    p_ill = ill_cfg["onset_annual"] / 12.0 * np.where((mage < 3) | (mage > 55), 1.5, 1.0)

    dead_ids = set()
    for idx in np.flatnonzero(rolls[:, 0] < p_die):
        c = objs[int(idx)]
        if c.death_turn is not None or not c.in_court:
            continue
        cause = mortality_cause(
            float(mage[idx]), c.illness is not None, mort["old_age_from"],
            float(rolls[idx, 0] / p_die[idx]), mort["mishap_share"],
        )  # fmt: skip
        emit_death(ctx, c.id, cause)
        dead_ids.add(c.id)

    for idx in np.flatnonzero(rolls[:, 1] < p_ill):
        c = objs[int(idx)]
        if c.id in dead_ids or c.death_turn is not None or c.illness is not None:
            continue
        x = ctx.rng.random(4)
        severity = 3 if x[1] < ill_cfg["severity3_share"] else 2
        lo, hi = ill_cfg["duration_months"]
        duration = lo + int(x[2] * (hi - lo + 1))
        age_factor = 1.0 + max(0.0, float(mage[idx]) - 50.0) / 30.0
        fatal = bool(x[3] < ill_cfg["fatal_by_severity"][str(severity)] * age_factor)
        name = ill_cfg["names"][int(x[0] * len(ill_cfg["names"]))]
        new_health = max(5, c.health - ill_cfg["health_loss"][str(severity)])
        ctx.emit(
            "character.fell_ill",
            actors=ops.char_actors(ps, c.id),
            place=ops.seat_place(world, c.house),
            details={
                "character": c.id, "illness": name, "severity": severity, "health": new_health,
                "ends_turn": turn + duration, "fatal": fatal,
            },
            summary_params={"illness": name, "severity": severity},
        )  # fmt: skip


__all__ = ["NAME", "emit_death", "run"]
