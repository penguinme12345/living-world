"""Reducers for the Step 2 event types: the only code that changes people, houses and titles.

Each reducer reads only the event record and the world (never RNG or the clock), validates the
whole record first and mutates afterwards, so a rejected event leaves no partial state.
"""

from __future__ import annotations

import bisect
from typing import TYPE_CHECKING, Any

from livingworld.contracts import APTITUDES, EventRecord
from livingworld.engine.people.species import get_species
from livingworld.engine.people.state import (
    TIERS,
    Character,
    House,
    PeopleState,
    Title,
)
from livingworld.engine.reducers import ReducerError, _field

if TYPE_CHECKING:
    from livingworld.engine.state import World

MAX_OPINIONS = 16
MAX_CLAIMS = 8
SEXES = ("female", "male")
POP_CAPACITY_PER_CELL = 60.0
GROWTH_BASE = 0.02
HARVEST_GROWTH = {"failed": -0.06, "poor": -0.02, "bountiful": 0.01}
MANPOWER_RATE = 0.03
HARVEST_UNREST = {"failed": 0.12, "poor": 0.05, "bountiful": 0.0}


def _err(record: EventRecord, msg: str) -> ReducerError:
    return ReducerError(f"event {record.id} ({record.type}): {msg}")


def _opt_int(record: EventRecord, key: str) -> int | None:
    v = record.details.get(key)
    if v is None:
        return None
    if type(v) is not int:
        raise _err(record, f"details.{key} has a bad type")
    return v


def _living(ps: PeopleState, record: EventRecord, key: str, cid: Any = None) -> Character:
    cid = _field(record, key, int) if cid is None else cid
    if type(cid) is not int or not 0 <= cid < len(ps.characters):
        raise _err(record, f"no character {cid!r}")
    c = ps.characters[cid]
    if not c.living:
        raise _err(record, f"character {cid} is not living in court")
    return c


def _house_id(ps: PeopleState, record: EventRecord, hid: Any, *, alive: bool = True) -> int:
    if type(hid) is not int or not 0 <= hid < len(ps.houses):
        raise _err(record, f"no house {hid!r}")
    if alive and ps.houses[hid].extinct_turn is not None:
        raise _err(record, f"house {hid} is extinct")
    return hid


def _title(ps: PeopleState, record: EventRecord, tid: Any) -> Title:
    if type(tid) is not int or not 0 <= tid < len(ps.titles):
        raise _err(record, f"no title {tid!r}")
    return ps.titles[tid]


# ---- indexes ---------------------------------------------------------------------------------


def refresh_head(ps: PeopleState, hid: int | None) -> None:
    """Head = highest-titled living member, then the eldest (lowest birth turn, then id)."""
    if hid is None:
        return
    h = ps.houses[hid]
    best: Character | None = None
    best_key: tuple[int, int, int] = (0, 0, 0)
    for mid in h.members:
        m = ps.characters[mid]
        key = (ps.rank(m), -m.birth_turn, -m.id)
        if best is None or key > best_key:
            best, best_key = m, key
    h.head = None if best is None else best.id


def _join_house(ps: PeopleState, c: Character, hid: int | None) -> None:
    c.house = hid
    if hid is not None and c.living:
        bisect.insort(ps.houses[hid].members, c.id)


def _leave_house_index(ps: PeopleState, c: Character) -> None:
    if c.house is not None:
        members = ps.houses[c.house].members
        i = bisect.bisect_left(members, c.id)
        if i < len(members) and members[i] == c.id:
            del members[i]


# ---- world and realms ------------------------------------------------------------------------


def capacity(p: Any) -> float:
    return max(
        50.0,
        p.area_cells * POP_CAPACITY_PER_CELL * (0.3 + p.fertility) * (0.5 + p.development / 10),
    )


def world_created(world: World, record: EventRecord) -> None:
    for p in world.provinces:
        p.population = int(0.6 * capacity(p))
        p.manpower = int(p.population * MANPOWER_RATE)


def realm_founded(world: World, record: EventRecord) -> None:
    from livingworld.engine.reducers import realm_founded as base

    base(world, record)
    title = _opt_int(record, "title")
    world.realms[-1].title = title


# ---- characters ------------------------------------------------------------------------------


def _new_character(world: World, record: EventRecord, *, born: bool) -> Character:
    ps = world.people
    cid = _field(record, "character", int)
    if cid != len(ps.characters):
        raise _err(record, f"character ids must be contiguous; expected {len(ps.characters)}")
    name = _field(record, "name", str)
    sex = _field(record, "sex", str)
    if sex not in SEXES:
        raise _err(record, f"bad sex {sex!r}")
    species = _field(record, "species", str)
    get_species(species)
    aptitudes = _field(record, "aptitudes", list)
    if len(aptitudes) != len(APTITUDES) or not all(type(a) is int for a in aptitudes):
        raise _err(record, "aptitudes must be five ints")
    traits = _field(record, "traits", list)
    if not all(isinstance(t, str) for t in traits):
        raise _err(record, "traits must be strings")
    house = _opt_int(record, "house")
    if house is not None:
        _house_id(ps, record, house)
    birth = record.turn if born else _field(record, "birth_turn", int)
    fertility = _field(record, "base_fertility", (int, float))
    return Character(
        id=cid,
        name=name,
        sex=sex,
        birth_turn=birth,
        culture=_field(record, "culture", str),
        father=None,
        mother=None,
        species=species,
        essence=float(_field(record, "essence", (int, float))),
        aptitudes=tuple(aptitudes),
        traits=tuple(traits),
        base_fertility=float(fertility),
        origin="born" if born else _field(record, "origin", str),
        house=house,
        health=_field(record, "health", int),
        appeared_event=record.id,
    )


def _admit(ps: PeopleState, c: Character) -> None:
    ps.characters.append(c)
    ps.add_living(c.id)
    if c.house is not None:
        h = ps.houses[c.house]
        bisect.insort(h.members, c.id)
        h.total_members += 1
        refresh_head(ps, c.house)


def character_appeared(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _new_character(world, record, born=False)
    father, mother = _opt_int(record, "father"), _opt_int(record, "mother")
    for pid in (father, mother):
        if pid is not None and not 0 <= pid < len(ps.characters):
            raise _err(record, f"no parent {pid}")
    c.father, c.mother = father, mother
    for pid in (father, mother):
        if pid is not None:
            ps.characters[pid].children.append(c.id)
    _admit(ps, c)


def character_born(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _new_character(world, record, born=True)
    mother = _living(ps, record, "mother")
    father = _living(ps, record, "father")
    if mother.sex != "female" or father.sex != "male" or mother.spouse != father.id:
        raise _err(record, "a child needs a living married mother and father")
    c.father, c.mother = father.id, mother.id
    mother.children.append(c.id)
    father.children.append(c.id)
    _admit(ps, c)


def character_married(world: World, record: EventRecord) -> None:
    ps = world.people
    a = _living(ps, record, "character")
    b = _living(ps, record, "spouse")
    if a.id == b.id or a.spouse is not None or b.spouse is not None or a.sex == b.sex:
        raise _err(record, "marriage needs two unmarried people of different sex")
    if get_species(a.species).interbreeding_group != get_species(b.species).interbreeding_group:
        raise _err(record, "species do not interbreed")
    a.spouse, b.spouse = b.id, a.id


def character_fell_ill(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _living(ps, record, "character")
    if c.illness is not None:
        raise _err(record, "already ill")
    name = _field(record, "illness", str)
    severity = _field(record, "severity", int)
    ends = _field(record, "ends_turn", int)
    health = _field(record, "health", int)
    fatal = _field(record, "fatal", bool)
    if ends <= record.turn or not 0 <= health <= 100:
        raise _err(record, "bad illness timing or health")
    c.illness = [name, severity, ends, fatal]
    c.health = health
    ps.ill.add(c.id)


def character_recovered(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _living(ps, record, "character")
    if c.illness is None:
        raise _err(record, "not ill")
    health = _field(record, "health", int)
    if not 0 <= health <= 100:
        raise _err(record, "bad health")
    c.illness = None
    c.health = health
    ps.ill.discard(c.id)


def character_died(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _living(ps, record, "character")
    cause = _field(record, "cause", str)
    c.death_turn = record.turn
    c.death_cause = cause
    ps.drop_living(c.id)
    _leave_house_index(ps, c)
    ps.ill.discard(c.id)
    if c.spouse is not None:
        s = ps.characters[c.spouse]
        if s.spouse == c.id:
            s.spouse = None
            s.former_spouses.append(c.id)
    refresh_head(ps, c.house)


def character_left_court(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _living(ps, record, "character")
    if c.titles or c.regent is not None:
        raise _err(record, "a title holder or ward cannot leave court")
    c.in_court = False
    if c.spouse is not None:
        s = ps.characters[c.spouse]
        if s.spouse == c.id:
            s.spouse = None
            s.former_spouses.append(c.id)
        c.spouse = None
        c.former_spouses.append(s.id)
    ps.drop_living(c.id)
    _leave_house_index(ps, c)
    ps.ill.discard(c.id)
    refresh_head(ps, c.house)


# ---- houses ----------------------------------------------------------------------------------


def _found(world: World, record: EventRecord, *, raised: bool) -> None:
    ps = world.people
    hid = _field(record, "house", int)
    if hid != len(ps.houses):
        raise _err(record, f"house ids must be contiguous; expected {len(ps.houses)}")
    name = _field(record, "name", str)
    founder = _field(record, "founder", int)
    seat = _opt_int(record, "seat")
    if seat is not None and not 0 <= seat < len(world.provinces):
        raise _err(record, f"no province {seat}")
    if raised:
        origin, parent, members = "raised", None, []
        granter = _opt_int(record, "granter")
        if granter is not None:
            _living(ps, record, "granter", granter)
        if founder != len(ps.characters):
            raise _err(record, "a raised house's founder is the next character")
    else:
        origin = _field(record, "origin", str)
        parent = _opt_int(record, "parent_house")
        members = _field(record, "members", list)
        if origin == "genesis":
            if founder != len(ps.characters) or members:
                raise _err(record, "a genesis house's founder is the next character")
        else:
            if parent is None:
                raise _err(record, "an offshoot needs a parent house")
            _house_id(ps, record, parent)
            if founder not in members or len(set(members)) != len(members):
                raise _err(record, "members must list the founder once")
            for m in members:
                if type(m) is not int:
                    raise _err(record, "bad member id")
                mc = _living(ps, record, "members", m)
                if mc.house not in (parent, None):
                    raise _err(record, f"member {m} is not in the parent house")
            left = [m for m in ps.houses[parent].members if m not in members]
            if not left:
                raise _err(record, "an offshoot cannot take the last members of its house")
    house = House(
        id=hid, name=name, founder=founder, parent_house=parent, seat=seat, origin=origin,
        founded_turn=record.turn, founding_event=record.id,
    )  # fmt: skip
    ps.houses.append(house)
    ps.house_names.add(name.lower())
    if parent is not None:
        ps.houses[parent].offshoots.append(hid)
    moved_from: set[int] = set()
    for m in sorted(members):
        mc = ps.characters[m]
        if mc.house is not None:
            moved_from.add(mc.house)
        _leave_house_index(ps, mc)
        _join_house(ps, mc, hid)
        house.total_members += 1
    for old in sorted(moved_from):
        refresh_head(ps, old)
    refresh_head(ps, hid)


def house_founded(world: World, record: EventRecord) -> None:
    _found(world, record, raised=False)


def house_raised(world: World, record: EventRecord) -> None:
    _found(world, record, raised=True)


def house_line_moved(world: World, record: EventRecord) -> None:
    ps = world.people
    hid = _house_id(ps, record, _field(record, "house", int))
    mother = _living(ps, record, "character")
    if mother.house != hid:
        raise _err(record, "the head of the line must belong to the receiving house")
    members = _field(record, "members", list)
    olds: set[int] = set()
    for m in members:
        mc = _living(ps, record, "members", m)
        if mc.house == hid:
            raise _err(record, f"member {m} is already in house {hid}")
        if mc.house is not None:
            olds.add(mc.house)
    for m in sorted(members):
        mc = ps.characters[m]
        _leave_house_index(ps, mc)
        _join_house(ps, mc, hid)
        ps.houses[hid].total_members += 1
    for old in sorted(olds):
        refresh_head(ps, old)
    refresh_head(ps, hid)


def house_extinct(world: World, record: EventRecord) -> None:
    ps = world.people
    hid = _house_id(ps, record, _field(record, "house", int))
    h = ps.houses[hid]
    if h.members:
        raise _err(record, "house still has living members")
    h.extinct_turn = record.turn
    h.head = None


# ---- titles ----------------------------------------------------------------------------------


def title_created(world: World, record: EventRecord) -> None:
    ps = world.people
    tid = _field(record, "title", int)
    if tid != len(ps.titles):
        raise _err(record, f"title ids must be contiguous; expected {len(ps.titles)}")
    tier_name = _field(record, "tier", str)
    if tier_name not in TIERS:
        raise _err(record, f"bad tier {tier_name!r}")
    tier = TIERS.index(tier_name)
    province = _opt_int(record, "province")
    if tier == 0 and (province != tid or not 0 <= tid < len(world.provinces)):
        raise _err(record, "a hold's title id is its province id")
    de_jure = _opt_int(record, "de_jure_liege")
    if de_jure is not None and not 0 <= de_jure <= tid + 1000:
        raise _err(record, "bad de_jure_liege")
    law = _field(record, "law", str)
    if law not in ("eldest", "partition"):
        raise _err(record, f"bad law {law!r}")
    realm = _opt_int(record, "realm")
    if tier == 2 and (realm is None or not 0 <= realm < len(world.realms)):
        raise _err(record, "a Crown names its realm")
    holds = _field(record, "holds", list)
    ps.titles.append(
        Title(
            id=tid, tier=tier, name=_field(record, "name", str), province=province,
            de_jure_liege=de_jure, law=law, liege=de_jure, realm=realm, holds=list(holds),
        )
    )  # fmt: skip


def title_passed(world: World, record: EventRecord) -> None:
    ps = world.people
    t = _title(ps, record, _field(record, "title", int))
    to = _living(ps, record, "to")
    frm = _opt_int(record, "from")
    if frm != t.holder:
        raise _err(record, f"title {t.id} is held by {t.holder}, event says {frm}")
    if _field(record, "reason", str) not in (
        "genesis", "inheritance", "partition", "escheat", "grant", "vassal_elevated", "conquest",
        "independence", "usurpation", "forfeit", "tribe",
    ):  # fmt: skip
        raise _err(record, "bad reason")
    old_house = None
    if frm is not None:
        prev = ps.characters[frm]
        prev.titles.remove(t.id)
        old_house = prev.house
    t.holder = to.id
    t.holder_since = record.turn
    to.titles.append(t.id)
    if t.id in to.claims:
        to.claims.remove(t.id)
    if to.id in t.claimants:
        t.claimants.remove(to.id)
    if t.tier == 0 and t.province is not None and record.turn > 0:
        world.provinces[t.province].pressure += 0.15
    refresh_head(ps, old_house)
    refresh_head(ps, to.house)


def _subtree_holds(ps: PeopleState, title_id: int) -> list[int]:
    out = []
    for t in ps.titles:
        if t.tier != 0:
            continue
        cur: Title | None = t
        steps = 0
        while cur is not None and steps < 8:
            if cur.id == title_id:
                out.append(t.id)
                break
            cur = None if cur.liege is None else ps.titles[cur.liege]
            steps += 1
    return out


def title_liege_changed(world: World, record: EventRecord) -> None:
    ps = world.people
    t = _title(ps, record, _field(record, "title", int))
    liege = _title(ps, record, _field(record, "liege", int))
    if liege.tier <= t.tier:
        raise _err(record, "a liege must outrank its vassal")
    prev = _opt_int(record, "previous")
    if prev != t.liege:
        raise _err(record, "previous liege does not match")
    cur: Title | None = liege
    for _ in range(8):
        if cur is None:
            break
        if cur.id == t.id:
            raise _err(record, "liege cycle")
        cur = None if cur.liege is None else ps.titles[cur.liege]
    t.liege = liege.id
    for hid in _subtree_holds(ps, t.id):
        world.provinces[hid].owner = ps.realm_of(hid)


# ---- regency, claims, opinions ---------------------------------------------------------------


def regency_began(world: World, record: EventRecord) -> None:
    ps = world.people
    ward = _living(ps, record, "ward")
    regent = _living(ps, record, "regent")
    if ward.regent is not None or ward.id == regent.id:
        raise _err(record, "bad regency")
    ward.regent = regent.id
    ps.wards.add(ward.id)


def regency_ended(world: World, record: EventRecord) -> None:
    ps = world.people
    wid = _field(record, "ward", int)
    if type(wid) is not int or not 0 <= wid < len(ps.characters):
        raise _err(record, "no such ward")
    ward = ps.characters[wid]
    if ward.regent is None or ward.regent != _field(record, "regent", int):
        raise _err(record, "no such regency")
    ward.regent = None
    ps.wards.discard(wid)


def claim_gained(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _living(ps, record, "claimant")
    t = _title(ps, record, _field(record, "title", int))
    if t.id in c.claims:
        return
    c.claims.append(t.id)
    if len(c.claims) > MAX_CLAIMS:
        dropped = c.claims.pop(0)
        old = ps.titles[dropped]
        if c.id in old.claimants:
            old.claimants.remove(c.id)
    bisect.insort(t.claimants, c.id)


def opinion_formed(world: World, record: EventRecord) -> None:
    ps = world.people
    c = _living(ps, record, "character")
    target = _field(record, "target", int)
    if type(target) is not int or not 0 <= target < len(ps.characters) or target == c.id:
        raise _err(record, "bad opinion target")
    value = _field(record, "value", int)
    reason = _field(record, "reason", str)
    half = _field(record, "half_life", (int, float))
    entry: list[Any] = [target, value, reason, record.turn, float(half), record.id]
    for i, o in enumerate(c.opinions):
        if o[0] == target and o[2] == reason:
            c.opinions[i] = entry
            return
    c.opinions.append(entry)
    if len(c.opinions) > MAX_OPINIONS:
        weakest = min(range(len(c.opinions)), key=lambda i: (abs(c.opinions[i][1]), i))
        del c.opinions[weakest]


# ---- the crowd tier --------------------------------------------------------------------------


def tally(world: World, details: dict[str, Any]) -> tuple[list[int], list[float]]:
    """New (population, unrest) per province from the current state and a tally's details."""
    shocks = details["shocks"]
    harvests = {int(p): q for p, q in details["harvests"]}
    ps = world.people
    pops: list[int] = []
    unrests: list[float] = []
    for p in world.provinces:
        g_shock, u_shock = shocks[p.id]
        quality = harvests.get(p.id)
        growth = GROWTH_BASE * (1.0 - p.population / capacity(p)) + g_shock
        unrest = 0.8 * p.unrest + p.pressure + u_shock
        if quality is not None:
            growth += HARVEST_GROWTH[quality]
            unrest += HARVEST_UNREST[quality]
        if p.devastation > 0.0:
            growth -= 0.08 * p.devastation
            unrest += 0.1 * p.devastation
        if p.buildings:
            growth += 0.01 * p.buildings.count("granary")
            unrest -= 0.05 * p.buildings.count("shrine")
        if p.development < p.dev_mark:
            unrest += 0.04
        holder = ps.titles[p.id].holder if p.id < len(ps.titles) else None
        if holder is not None and ps.characters[holder].regent is not None:
            unrest += 0.03
        pops.append(max(10, int(p.population * (1.0 + growth))))
        unrests.append(round(min(1.0, max(0.0, unrest)), 4))
    return pops, unrests


def crowd_year_tallied(world: World, record: EventRecord) -> None:
    shocks = _field(record, "shocks", list)
    harvests = _field(record, "harvests", list)
    if len(shocks) != len(world.provinces):
        raise _err(record, "one shock pair per province")
    pops, unrests = tally(world, {"shocks": shocks, "harvests": harvests})
    for p, pop, unrest in zip(world.provinces, pops, unrests, strict=True):
        p.population = pop
        p.unrest = unrest
        p.pressure = 0.0
        p.dev_mark = p.development
        p.devastation = 0.0 if p.devastation < 0.02 else round(p.devastation * 0.75, 4)
        if p.occupier is None:
            cap = int(pop * MANPOWER_RATE * (1.0 + 0.25 * p.buildings.count("barracks")))
            p.manpower = min(cap, p.manpower + int(0.25 * max(0, cap - p.manpower)))
        if unrest < 0.4:
            p.unrest_level = 0
        elif unrest < 0.7 and p.unrest_level == 2:
            p.unrest_level = 1


def province_unrest_rose(world: World, record: EventRecord) -> None:
    if record.place is None or record.place.kind != "province":
        raise _err(record, "needs a province place")
    p = world.provinces[record.place.id]
    level = _field(record, "level", (int, float))
    p.unrest_level = 2 if level >= 0.8 else 1
