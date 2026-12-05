"""Wild monsters (Step 4a): a crowd tier of beasts, and the tribes that rise out of it.

Each province holds a count per monster species (``Province.wild``). Once a year, in the month
after the harvest, three things happen, every roll recorded in the events so replay needs no RNG:

* ``monster.culled`` (at most one per province): the lord's people drive some of them back;
* ``wild.year_tallied`` (bookkeeping): growth, decline and spill into neighbouring provinces;
* ``monster.promoted`` -> ``house.raised`` -> ``character.appeared`` -> ``tribe.settled`` ->
  ``title.passed`` (reason ``tribe``): when a species is numerous in a province whose lord is
  weak, a chief may rise and take the Hold. The tribe is an ordinary house in the title tree.

Genesis seeds the wild (``wild.seeded``) and plants a few tribes (``tribe.settled``, origin
``genesis``). Spirit, the ambient field, lives in ``engine/spirit.py``.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import EventType, TurnContext, register
from livingworld.engine.people import ops
from livingworld.engine.people.names import new_house_name
from livingworld.engine.people.species import get_species, species_table
from livingworld.engine.reducers import ReducerError
from livingworld.engine.rng import rng_for
from livingworld.engine.spirit import spirit_field
from livingworld.engine.state import World
from livingworld.engine.systems.harvest import HARVEST_MONTH

NAME = "wildlife"
MONTH = HARVEST_MONTH + 1

GROWTH = 0.25  # logistic rate per year
OFF_HABITAT = 0.15
CULL_BASE = 0.05  # fraction culled per year, plus CULL_DEV per development point
CULL_DEV = 0.02
SPILL_FROM = 0.7  # a province sends monsters out above this share of its capacity
POP_REF = 6000.0  # population at which civilisation has pushed the wild back to its floor
WEAK_UNREST = 0.2  # a lord is weak when the hold is restless or burned
WEAK_DEVASTATION = 0.05
MAX_TRIBES = 24  # living monster chiefs who hold land
PROMOTE_RATE = 0.012  # yearly chance per province at exactly ``promote_at``; scales with count
PROMOTE_MAX = 0.12
CHIEF_OPINION = -45
CULL_EVENT_MIN = 20  # smaller culls are folded into the yearly tally
STABLE_BELOW = 4  # species this rare neither grow nor shrink on their own (the great wyrm)


# ---- reducers --------------------------------------------------------------------------------


def _sub(p: Any, species: str, n: int) -> None:
    left = p.wild.get(species, 0) - n
    if left > 0:
        p.wild[species] = left
    else:
        p.wild.pop(species, None)


def _province(world: World, record: Any, pid: Any) -> Any:
    if type(pid) is not int or not 0 <= pid < len(world.provinces):
        raise ReducerError(f"event {record.id} ({record.type}): bad province {pid!r}")
    return world.provinces[pid]


def wild_seeded(world: World, record: Any) -> None:
    for key, counts in record.details["wild"].items():
        p = _province(world, record, int(key))
        p.wild = {str(s): int(n) for s, n in sorted(counts.items()) if int(n) > 0}


def wild_year_tallied(world: World, record: Any) -> None:
    for pid, species, delta in record.details["changes"]:
        p = _province(world, record, pid)
        get_species(species)
        if delta >= 0:
            p.wild[species] = p.wild.get(species, 0) + delta
            if p.wild[species] <= 0:
                p.wild.pop(species, None)
        else:
            _sub(p, species, -delta)


def monster_culled(world: World, record: Any) -> None:
    p = _province(world, record, record.details["province"])
    for species, n in sorted(record.details["culls"].items()):
        _sub(p, species, int(n))


def monster_promoted(world: World, record: Any) -> None:
    p = _province(world, record, record.details["province"])
    species = record.details["species"]
    if p.wild.get(species, 0) < 1:
        raise ReducerError(f"event {record.id}: no wild {species} in province {p.id}")
    _sub(p, species, 1)


def tribe_settled(world: World, record: Any) -> None:
    _province(world, record, record.details["province"])  # a record only


register(
    EventType(
        "wild.seeded", "genesis", wild_seeded,
        description="The wild lands were seeded with beasts and monsters.",
    )
)  # fmt: skip
register(
    EventType(
        "wild.year_tallied", NAME, wild_year_tallied, bookkeeping=True,
        description="The wild populations grew, shrank and spread.",
    )
)  # fmt: skip
register(
    EventType(
        "monster.culled", NAME, monster_culled,
        description="A province's people drove back some of the wild monsters.",
    )
)  # fmt: skip
register(
    EventType(
        "monster.promoted", NAME, monster_promoted,
        description="A chief rose out of the monsters of the wild.",
    )
)  # fmt: skip
register(
    EventType(
        "tribe.settled", NAME, tribe_settled, also=("genesis",),
        description="A monster tribe settled a Hold.",
    )
)  # fmt: skip


# ---- helpers ---------------------------------------------------------------------------------


def monster_species() -> list[str]:
    return sorted(s for s, sp in species_table().items() if sp.kind == "monster")


def habitat_factor(species: str, terrain: str) -> float:
    return 1.0 if terrain in species_table()[species].habitat else OFF_HABITAT


def capacity(world: World, pid: int, species: str, spirit: list[float]) -> float:
    """How many of ``species`` the province can feed (more in spirit-rich, thinly peopled land)."""
    p = world.provinces[pid]
    sp = species_table()[species]
    civ = min(1.0, max(0.15, 1.25 - p.population / POP_REF))
    return float(sp.wild * (0.4 + 1.2 * spirit[pid]) * habitat_factor(species, p.terrain) * civ)


def seed_wild(ctx: TurnContext) -> int:
    """Genesis: plant the wild populations (``wild.seeded``)."""
    world = ctx.world
    rng = rng_for(world.config.seed, "genesis.wild", 0)
    spirit = spirit_field(world)
    out: dict[str, dict[str, int]] = {}
    total = 0
    for p in world.provinces:
        counts: dict[str, int] = {}
        for sid in monster_species():
            sp = species_table()[sid]
            hab = habitat_factor(sid, p.terrain)
            present = rng.random() < min(1.0, 0.55 * hab)
            amount = round(sp.wild * hab * (0.4 + 1.2 * spirit[p.id]) * (0.5 + rng.random()))
            if present and amount > 0:
                counts[sid] = int(amount)
                total += int(amount)
        if counts:
            out[str(p.id)] = counts
    for sid in monster_species():  # the rare ones (great wyrms) get a home in the richest habitat
        sp = species_table()[sid]
        if sp.wild >= STABLE_BELOW:
            continue
        homes = sorted(
            (p.id for p in world.provinces if p.terrain in sp.habitat),
            key=lambda i: (-spirit[i], i),
        )[:2]
        for pid in homes:
            out.setdefault(str(pid), {})[sid] = max(sp.wild, 1)
            total += max(sp.wild, 1)
    return ctx.emit(
        "wild.seeded",
        details={"wild": out},
        summary_params={"provinces": len(out), "total": total},
    )


def hold_is_takeable(world: World, pid: int) -> bool:
    """A plain Hold with a civilised, landed-only lord (not a march or Crown holder)."""
    ps = world.people
    t = ps.titles[pid]
    if t.tier != 0 or t.holder is None:
        return False
    holder = ps.characters[t.holder]
    if not holder.living or get_species(holder.species).kind == "monster":
        return False
    return all(ps.titles[x].tier == 0 for x in holder.titles)


def emit_tribe_settled(
    ctx: TurnContext,
    *,
    province: int,
    species: str,
    chief: int,
    house: int,
    title: int,
    displaced: int | None,
    origin: str,
    caused_by: list[int] | None = None,
) -> int:
    world = ctx.world
    ps = world.people
    actors = [
        ActorRef(kind="character", id=chief, role="chief"),
        ActorRef(kind="house", id=house, role="house"),
        ActorRef(kind="title", id=title, role="title"),
    ]
    if displaced is not None:
        actors.extend(ops.char_actors(ps, displaced, "displaced", "displaced_house"))
    return ctx.emit(
        "tribe.settled",
        actors=actors,
        place=EntityRef(kind="province", id=province),
        details={
            "province": province, "species": species, "chief": chief, "house": house,
            "title": title, "displaced": displaced, "origin": origin,
            "wild_count": world.provinces[province].wild.get(species, 0),
        },
        caused_by=caused_by or [],
        summary_params={"species": species, "origin": origin},
        summary_key=f"tribe.settled.{origin}",
    )  # fmt: skip


# ---- the yearly system -----------------------------------------------------------------------


def _holder_of(world: World, pid: int) -> int | None:
    ps = world.people
    if pid >= len(ps.titles) or ps.titles[pid].province != pid:
        return None
    return ps.titles[pid].holder


def _culls(ctx: TurnContext, rng: np.random.Generator) -> list[list[Any]]:
    """Roll each province's cull; big ones become events, small ones return as tally rows."""
    folded: list[list[Any]] = []
    world = ctx.world
    ps = world.people
    for p in world.provinces:
        if not p.wild:
            continue
        holder = _holder_of(world, p.id)
        frac = CULL_BASE + CULL_DEV * p.development
        culls: dict[str, int] = {}
        for sid in sorted(p.wild):
            u = float(rng.random())
            if species_table()[sid].wild < STABLE_BELOW:
                continue  # no levy hunts a great wyrm
            if holder is None or get_species(ps.characters[holder].species).kind == "monster":
                continue  # a monster lord does not hunt its own kind
            n = min(p.wild[sid], int(p.wild[sid] * frac + u))
            if n > 0:
                culls[sid] = n
        if not culls:
            continue
        if sum(culls.values()) < CULL_EVENT_MIN:
            folded.extend([p.id, sid, -n] for sid, n in sorted(culls.items()))
            continue
        by = "garrison" if p.development >= 6 else "levy" if p.development >= 3 else "hunters"
        biggest = max(sorted(culls), key=lambda s: culls[s])
        h = ps.characters[holder] if holder is not None else None
        actors = [] if p.owner is None else [ActorRef(kind="realm", id=p.owner, role="realm")]
        if h is not None:
            actors.append(ActorRef(kind="character", id=h.id, role="holder"))
        ctx.emit(
            "monster.culled",
            actors=actors,
            place=EntityRef(kind="province", id=p.id),
            details={"province": p.id, "culls": culls, "total": sum(culls.values()), "by": by},
            summary_params={"total": sum(culls.values()), "species": biggest, "by": by},
        )
    return folded


def _tally(
    ctx: TurnContext, rng: np.random.Generator, folded: list[list[Any]]
) -> tuple[int, dict[tuple[int, str], float]]:
    """Growth and spill deltas for every province; returns the tally event and the promotion
    rolls (drawn here so the stream order is fixed)."""
    world = ctx.world
    spirit = spirit_field(world)
    changes: list[list[Any]] = list(folded)
    rolls: dict[tuple[int, str], float] = {}
    for p in world.provinces:
        for sid in sorted(p.wild):
            w = p.wild[sid]
            cap = capacity(world, p.id, sid, spirit)
            z = float(rng.normal())
            spill, promo, which = (float(x) for x in rng.random(3))
            rolls[(p.id, sid)] = promo
            small = species_table()[sid].wild < STABLE_BELOW
            delta = (
                0
                if small
                else round(GROWTH * w * (1.0 - w / max(cap, 0.5)) + z * 0.5 * (w + 1) ** 0.5)
            )
            delta = max(delta, -w)
            if delta:
                changes.append([p.id, sid, int(delta)])
            if w >= SPILL_FROM * max(cap, 1.0) and w >= 2 and p.neighbours and spill < 0.5:
                q = p.neighbours[int(which * len(p.neighbours)) % len(p.neighbours)]
                if capacity(world, q, sid, spirit) >= 1.5:
                    k = max(1, w // 10)
                    changes.append([p.id, sid, -k])
                    changes.append([q, sid, k])
    after = {(p.id, s): n for p in world.provinces for s, n in p.wild.items()}
    for pid, sid, d in changes:
        after[(pid, sid)] = max(0, after.get((pid, sid), 0) + d)
    total = sum(after.values())
    ev = ctx.emit(
        "wild.year_tallied",
        details={"year": ctx.date.year, "changes": changes, "total": total},
        summary_params={"year": ctx.date.year, "total": total},
    )
    return ev, rolls


def _active_chiefs(world: World) -> int:
    ps = world.people
    n = 0
    for cid in ps.living:
        c = ps.characters[cid]
        if c.titles and get_species(c.species).kind == "monster":
            n += 1
    return n


def _promote(ctx: TurnContext, rolls: dict[tuple[int, str], float], cause: int) -> None:
    world = ctx.world
    table = species_table()
    chiefs = -1  # counted lazily
    for p in world.provinces:
        for sid in sorted(p.wild):
            sp = table[sid]
            w = p.wild.get(sid, 0)
            if sp.promote_at <= 0 or w < sp.promote_at or (p.id, sid) not in rolls:
                continue
            chance = min(PROMOTE_MAX, PROMOTE_RATE * w / sp.promote_at)
            if rolls[(p.id, sid)] >= chance:
                continue
            if p.unrest < WEAK_UNREST and p.devastation < WEAK_DEVASTATION:
                continue
            if not hold_is_takeable(world, p.id):
                continue
            if chiefs < 0:
                chiefs = _active_chiefs(world)
            if chiefs >= MAX_TRIBES:
                return
            _rise(ctx, p.id, sid, chance, cause)
            chiefs += 1


def _rise(ctx: TurnContext, pid: int, species: str, chance: float, cause: int) -> None:
    world = ctx.world
    ps = world.people
    rng = ctx.rng
    p = world.provinces[pid]
    t = ps.titles[pid]
    displaced = t.holder
    assert displaced is not None
    chief_id = len(ps.characters)
    hid = len(ps.houses)
    name = p.name if p.name.lower() not in ps.house_names else new_house_name(
        ps, world.config.seed, world.cultures, p.culture, rng
    )  # fmt: skip
    promoted = ctx.emit(
        "monster.promoted",
        actors=[
            ActorRef(kind="character", id=chief_id, role="chief"),
            ActorRef(kind="house", id=hid, role="house"),
        ],
        place=EntityRef(kind="province", id=pid),
        details={
            "province": pid, "species": species, "chief": chief_id, "house": hid,
            "wild_before": p.wild.get(species, 0), "chance": round(chance, 4),
        },
        caused_by=[cause],
        summary_params={"species": species},
    )  # fmt: skip
    raised = ctx.emit(
        "house.raised",
        actors=[
            ActorRef(kind="house", id=hid, role="house"),
            ActorRef(kind="character", id=chief_id, role="founder"),
        ],
        place=EntityRef(kind="province", id=pid),
        details={
            "house": hid, "name": name, "founder": chief_id, "seat": pid, "title": t.id,
            "granter": None,
        },
        caused_by=[promoted],
    )  # fmt: skip
    sp = get_species(species)
    age = round(sp.maturity_age + (9 + 14 * rng.random()) * sp.scale)
    ops.emit_appeared(
        ctx, rng, sex="male" if rng.random() < 0.5 else "female", species=species,
        culture=p.culture, house=hid, origin="wild", age_years=age, caused_by=[raised],
    )  # fmt: skip
    settled = emit_tribe_settled(
        ctx, province=pid, species=species, chief=chief_id, house=hid, title=t.id,
        displaced=displaced, origin="wild", caused_by=[promoted],
    )  # fmt: skip
    passed = ops.emit_title_passed(ctx, t.id, chief_id, "tribe", [settled])
    ctx.emit(
        "claim.gained",
        actors=[
            *ops.char_actors(ps, displaced, "claimant"),
            ActorRef(kind="title", id=t.id, role="title"),
        ],
        details={"claimant": displaced, "title": t.id, "reason": "tribe_seized"},
        caused_by=[passed],
        summary_params={"reason": "tribe_seized"},
    )
    ctx.emit(
        "opinion.formed",
        actors=[
            *ops.char_actors(ps, displaced, "character"),
            ActorRef(kind="character", id=chief_id, role="target"),
            *ops.house_actor(hid, "target_house"),
        ],
        details={
            "character": displaced, "target": chief_id, "value": CHIEF_OPINION,
            "reason": "dispossessed", "half_life": 25.0,
        },
        caused_by=[passed],
        summary_params={"reason": "dispossessed", "value": CHIEF_OPINION},
        summary_key="opinion.formed.dispossessed",
    )  # fmt: skip


def run(ctx: TurnContext) -> None:
    if ctx.date.month != MONTH:
        return
    rng = ctx.rng
    folded = _culls(ctx, rng)
    cause, rolls = _tally(ctx, rng, folded)
    _promote(ctx, rolls, cause)
