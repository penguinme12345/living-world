"""People genesis (part of ``genesis``): titles, houses, founders, spouses and children.

Runs after the Crowns are founded, on its own RNG stream ``genesis.people``. Layout:

* marches: each Crown's provinces are split into about ``len/5`` clusters by graph distance
  (multi-source BFS from farthest-point seeds);
* titles: one hold per province (title id = province id), then the marches, then the Crowns;
* houses: one per Crown, per March and per hold not kept in a demesne (a Crown keeps 3 holds, a
  March 2), each with a founder aged 25-55 (scaled by species), a spouse and 0-4 children.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people.names import new_house_name
from livingworld.engine.people.species import can_interbreed, get_species, species_table
from livingworld.engine.state import World

CROWN_DEMESNE = 3
MARCH_DEMESNE = 2
FIRST_HOLD_FOUNDER_MIN = 25


@dataclass
class MarchPlan:
    realm: int
    seed: int
    provinces: list[int]
    title: int = -1


@dataclass
class Plan:
    marches: list[MarchPlan] = field(default_factory=list)
    realm_members: list[list[int]] = field(default_factory=list)
    realm_order: list[list[int]] = field(default_factory=list)  # BFS order from the capital
    n_provinces: int = 0

    def crown_title(self, realm: int) -> int:
        return self.n_provinces + len(self.marches) + realm


def _bfs(
    world: World, members: set[int], seeds: list[int]
) -> tuple[dict[int, int], dict[int, int]]:
    dist: dict[int, int] = {}
    owner: dict[int, int] = {}
    queue: deque[int] = deque()
    for s in seeds:
        dist[s], owner[s] = 0, s
        queue.append(s)
    while queue:
        p = queue.popleft()
        for q in world.provinces[p].neighbours:
            if q in members and q not in dist:
                dist[q] = dist[p] + 1
                owner[q] = owner[p]
                queue.append(q)
    return dist, owner


def plan_titles(world: World, owner: list[int], capitals: list[int]) -> Plan:
    plan = Plan(n_provinces=len(world.provinces))
    for r, cap in enumerate(capitals):
        members = [p for p in range(len(owner)) if owner[p] == r]
        mset = set(members)
        plan.realm_members.append(members)
        dist, _ = _bfs(world, mset, [cap])
        plan.realm_order.append(sorted(members, key=lambda p: (dist.get(p, 10**6), p)))
        m = max(1, round(len(members) / 5))
        seeds = [cap]
        while len(seeds) < m:
            d, _ = _bfs(world, mset, seeds)
            pick = max((p for p in members if p in d and d[p] > 0), key=lambda p: (d[p], -p),
                       default=None)  # fmt: skip
            if pick is None:
                break
            seeds.append(pick)
        d, assign = _bfs(world, mset, seeds)
        clusters: dict[int, list[int]] = {s: [] for s in seeds}
        for p in members:
            if p in assign:
                clusters[assign[p]].append(p)
            else:  # unreachable inside the realm (islands): nearest seed by centroid
                cx, cy = world.provinces[p].centroid
                best = min(
                    seeds,
                    key=lambda s: (
                        (world.provinces[s].centroid[0] - cx) ** 2
                        + (world.provinces[s].centroid[1] - cy) ** 2,
                        s,
                    ),
                )
                clusters[best].append(p)
                d[p] = 10**5
        for s in seeds:
            ordered = sorted(clusters[s], key=lambda p: (d.get(p, 10**6), p))
            plan.marches.append(MarchPlan(realm=r, seed=s, provinces=ordered))
    for j, mp in enumerate(plan.marches):
        mp.title = plan.n_provinces + j
    return plan


def _realm_law(world: World, capital: int) -> str:
    culture = world.provinces[capital].culture
    group = world.cultures.index(culture) if culture in world.cultures else 0
    return world.config.law_for_group(group)


def emit_titles(ctx: TurnContext, plan: Plan, owner: list[int], capitals: list[int]) -> None:
    world = ctx.world
    cfg = world.config
    laws = [_realm_law(world, cap) for cap in capitals]
    march_of = {p: mp.title for mp in plan.marches for p in mp.provinces}
    tier_hold, tier_march, tier_crown = "hold", "march", "crown"
    for p in world.provinces:
        ctx.emit(
            "title.created",
            actors=[ActorRef(kind="title", id=p.id, role="title")],
            place=EntityRef(kind="province", id=p.id),
            details={
                "title": p.id, "tier": tier_hold, "name": p.name,
                "de_jure_liege": march_of[p.id], "law": laws[owner[p.id]], "province": p.id,
                "realm": None, "holds": [],
            },
            summary_params={"tier": tier_hold},
        )  # fmt: skip
    for mp in plan.marches:
        name = f"{cfg.vocabulary['march']} of {world.provinces[mp.seed].name}"
        ctx.emit(
            "title.created",
            actors=[ActorRef(kind="title", id=mp.title, role="title")],
            place=EntityRef(kind="province", id=mp.seed),
            details={
                "title": mp.title, "tier": tier_march, "name": name,
                "de_jure_liege": plan.crown_title(mp.realm), "law": laws[mp.realm],
                "province": None, "realm": None, "holds": list(mp.provinces),
            },
            summary_params={"tier": tier_march},
        )  # fmt: skip
    for r, realm in enumerate(world.realms):
        ctx.emit(
            "title.created",
            actors=[ActorRef(kind="title", id=plan.crown_title(r), role="title")],
            place=EntityRef(kind="province", id=realm.capital),
            details={
                "title": plan.crown_title(r), "tier": tier_crown, "name": realm.name,
                "de_jure_liege": None, "law": laws[r], "province": None, "realm": r,
                "holds": list(plan.realm_members[r]),
            },
            summary_params={"tier": tier_crown},
        )  # fmt: skip


def _pick_species(world: World, rng: np.random.Generator, terrain: str) -> str:
    mix = world.config.species_mix
    table = species_table()
    ids = sorted(mix)
    for sid in ids:
        if sid not in table:
            raise ValueError(f"species_mix names unknown species {sid!r}")
    if len(ids) == 1:
        return ids[0]
    weights = np.array(
        [mix[s] * (1.0 if terrain in table[s].habitat else 0.15) for s in ids], dtype=float
    )
    if weights.sum() <= 0:
        weights = np.ones(len(ids))
    return ids[int(rng.choice(len(ids), p=weights / weights.sum()))]


@dataclass
class HousePlan:
    kind: str  # crown | march | hold
    seat: int
    titles: list[int]
    realm: int = 0
    tribe: str | None = None  # a monster tribe of this species (Step 4a)


def plan_houses(world: World, plan: Plan) -> list[HousePlan]:
    taken: set[int] = set()
    crown_demesne: dict[int, list[int]] = {}
    for r, order in enumerate(plan.realm_order):
        d = order[:CROWN_DEMESNE]
        crown_demesne[r] = d
        taken.update(d)
    march_demesne: dict[int, list[int]] = {}
    for mp in plan.marches:
        free = [p for p in mp.provinces if p not in taken]
        d = free[:MARCH_DEMESNE]
        march_demesne[mp.title] = d
        taken.update(d)
    realm_of = {p: r for r, members in enumerate(plan.realm_members) for p in members}
    out: list[HousePlan] = []
    for r, realm in enumerate(world.realms):
        out.append(
            HousePlan("crown", realm.capital, [plan.crown_title(r), *crown_demesne[r]], realm=r)
        )
    for mp in plan.marches:
        out.append(
            HousePlan("march", mp.seed, [mp.title, *march_demesne[mp.title]], realm=mp.realm)
        )
    for p in world.provinces:
        if p.id not in taken:
            out.append(HousePlan("hold", p.id, [p.id], realm=realm_of.get(p.id, 0)))
    return out


# ---- peoples (Step 4a) -----------------------------------------------------------------------

#: How many realms each non-human people gets at 12 realms (scaled by realm_count / 12).
PEOPLE_REALMS = (("elder", 2), ("hillfolk", 2), ("fangfolk", 1), ("hornfolk", 1))
MIN_HABITAT_SHARE = 0.25  # a people only claims a realm whose land suits it this much
HOME_SHARE = 0.88  # houses of a realm that belong to its own people
TRIBE_CHANCE = 0.05  # per lone hold house
MAX_GENESIS_TRIBES = 6


def realm_peoples(world: World, plan: Plan) -> list[str] | None:
    """The people of each realm, or None for the older species-per-house genesis."""
    cfg = world.config
    if not cfg.peoples or cfg.species_mix != {"human": 1.0}:
        return None
    table = species_table()
    n = len(world.realms)
    peoples = ["human"] * n
    for sid, quota in PEOPLE_REALMS:
        sp = table[sid]
        scored = []
        for r in range(n):
            if peoples[r] != "human":
                continue
            members = plan.realm_members[r]
            share = sum(world.provinces[p].terrain in sp.habitat for p in members) / max(
                1, len(members)
            )
            scored.append((share, -r, r))
        scored.sort(reverse=True)
        for share, _, r in scored[: max(0, round(quota * n / 12))]:
            if share >= MIN_HABITAT_SHARE:
                peoples[r] = sid
    return peoples


def _minority(world: World, rng: np.random.Generator, terrain: str, home: str) -> str:
    table = species_table()
    ids = sorted(s for s, sp in table.items() if sp.kind != "monster" and s != home)
    weights = np.array(
        [table[s].realm_weight * (1.0 if terrain in table[s].habitat else 0.15) for s in ids]
    )
    return ids[int(rng.choice(len(ids), p=weights / weights.sum()))]


def _tribe_species(world: World, rng: np.random.Generator, terrain: str) -> str | None:
    table = species_table()
    ids = sorted(s for s, sp in table.items() if sp.kind == "monster" and terrain in sp.habitat)
    ids = [s for s in ids if table[s].promote_at > 2]  # the great wyrm never starts as a tribe
    if not ids:
        return None
    weights = np.array([table[s].wild for s in ids], dtype=float)
    return ids[int(rng.choice(len(ids), p=weights / weights.sum()))]


def populate_house(
    ctx: TurnContext, rng: np.random.Generator, hp: HousePlan, species: str | None = None
) -> None:
    world = ctx.world
    ps = world.people
    cfg = world.config
    seat = world.provinces[hp.seat]
    if species is None:
        species = _pick_species(world, rng, seat.terrain)
    sp = get_species(species)
    hname = seat.name if seat.name.lower() not in ps.house_names else new_house_name(
        ps, cfg.seed, world.cultures, seat.culture, rng
    )  # fmt: skip
    founder_id = len(ps.characters)
    ops.emit_house_founded(
        ctx, name=hname, founder=founder_id, parent_house=None, seat=seat.id, origin="genesis",
        members=[],
    )  # fmt: skip
    hid = len(ps.houses) - 1
    founder_sex = "male" if rng.random() < 0.5 else "female"
    founder_age = round(sp.maturity_age + (9 + 30 * rng.random()) * sp.scale)
    ops.emit_appeared(
        ctx, rng, sex=founder_sex, species=species, culture=seat.culture, house=hid,
        origin="genesis", age_years=founder_age,
    )  # fmt: skip
    # spouse: from an existing house half the time (same interbreeding group), else lowborn
    sp_house: int | None = None
    sp_species = species
    sp_culture = seat.culture
    others = [h for h in range(hid) if ps.houses[h].seat is not None]
    if others and rng.random() < 0.5:
        cand = others[int(rng.integers(len(others)))]
        cand_seat = ps.houses[cand].seat
        cand_species = ps.characters[ps.houses[cand].founder].species
        if cand_seat is not None and can_interbreed(species, cand_species):
            sp_house = cand
            sp_species = cand_species
            sp_culture = world.provinces[cand_seat].culture
    spouse_sex = "female" if founder_sex == "male" else "male"
    spouse_scale = get_species(sp_species).scale
    spouse_age = int(
        max(
            get_species(sp_species).maturity_age + 2,
            round(founder_age / sp.scale * spouse_scale + (rng.random() * 8 - 5) * spouse_scale),
        )
    )
    spouse_id = ops.emit_appeared(
        ctx, rng, sex=spouse_sex, species=sp_species, culture=sp_culture, house=sp_house,
        origin="genesis", age_years=spouse_age, place=EntityRef(kind="province", id=seat.id),
    )  # fmt: skip
    ops.emit_married(ctx, founder_id, spouse_id)
    mother_id, father_id = (
        (founder_id, spouse_id) if founder_sex == "female" else (spouse_id, founder_id)
    )
    mother = ps.characters[mother_id]
    m_scale = get_species(mother.species).scale
    mother_bio = mother.age(ctx.turn) / m_scale
    n_kids = int(rng.integers(0, 5))
    for i in range(n_kids):
        birth_bio = 17.0 + 2.5 * i + 2.0 * rng.random()
        child_age = round((mother_bio - birth_bio) * m_scale)
        if child_age < 0 or birth_bio > 42.0:
            break
        child_sp = ops.child_species(mother, ps.characters[father_id], rng)
        ops.emit_appeared(
            ctx, rng, sex="male" if rng.random() < 0.5 else "female", species=child_sp,
            culture=seat.culture, house=hid, origin="genesis", age_years=child_age,
            parents=(father_id, mother_id), place=EntityRef(kind="province", id=seat.id),
        )  # fmt: skip
    primary = hp.titles[0]
    for tid in hp.titles:
        ops.emit_title_passed(ctx, tid, founder_id, "genesis")
    for tid in hp.titles[1:]:
        if ps.titles[tid].liege != primary:
            ops.emit_liege_changed(ctx, tid, primary)
    if hp.tribe is not None:
        from livingworld.engine.systems import wildlife

        wildlife.emit_tribe_settled(
            ctx, province=seat.id, species=species, chief=founder_id, house=hid, title=primary,
            displaced=None, origin="genesis",
        )  # fmt: skip


def populate(ctx: TurnContext, plan: Plan, rng: np.random.Generator) -> None:
    world = ctx.world
    peoples = realm_peoples(world, plan)
    tribes = 0
    for hp in plan_houses(world, plan):
        if peoples is None:
            populate_house(ctx, rng, hp)
            continue
        terrain = world.provinces[hp.seat].terrain
        home = peoples[hp.realm]
        species = home
        if hp.kind == "hold":
            roll = rng.random()
            tribe = _tribe_species(world, rng, terrain) if roll < TRIBE_CHANCE else None
            if tribe is not None and tribes < MAX_GENESIS_TRIBES:
                hp.tribe = species = tribe
                tribes += 1
        if hp.tribe is None and hp.kind != "crown" and rng.random() >= HOME_SHARE:
            species = _minority(world, rng, terrain, home)
        populate_house(ctx, rng, hp, species)
