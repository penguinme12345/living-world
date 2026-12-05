"""Court: marriages, leaving court, grants of excess land and household men raised to lands.

Decisions (whom to marry, who gets a grant) are made by ``livingworld.minds.scripted`` through
the Knowledge accessor; this module builds the candidate lists (mechanics), validates the
choice by emitting events, and handles the bookkeeping that follows.

Court membership bounds the population: a character who reaches the species' court-exit age
(25 for a human) with no title, no live claim, no landed parent or child and no anchored spouse
leaves court (``character.left_court``) and is no longer simulated.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import kin, ops, succession
from livingworld.engine.people.names import new_house_name
from livingworld.engine.people.species import demography, get_species
from livingworld.engine.people.state import Character, Title
from livingworld.minds import scripted

NAME = "court"
WEIGHT = (1, 3, 5)  # demesne weight of a hold, a March, a Crown
CAP_BY_TIER = ("hold", "march", "crown")
CANDIDATES = 10


# ---- anchoring -------------------------------------------------------------------------------


def anchored(ctx: TurnContext, c: Character) -> bool:
    """Landed, claimant, or tied to landed kin: has a reason to be at court."""
    ps = ctx.world.people
    if c.titles:
        return True
    sp = get_species(c.species)
    if c.claims and c.age(ctx.turn) < demography()["court"]["claimant_stay_until"] * sp.scale:
        return True
    for p in (c.father, c.mother):
        if p is not None and ps.characters[p].living and ps.characters[p].titles:
            return True
    return any(ps.characters[k].living and ps.characters[k].titles for k in c.children)


def stays(ctx: TurnContext, c: Character) -> bool:
    if anchored(ctx, c):
        return True
    ps = ctx.world.people
    return (
        c.spouse is not None
        and ps.characters[c.spouse].living
        and anchored(ctx, ps.characters[c.spouse])
    )


# ---- leaving court ---------------------------------------------------------------------------


def leave_court(ctx: TurnContext) -> None:
    ps = ctx.world.people
    cfg = demography()["court"]
    for cid in list(ps.living):
        c = ps.characters[cid]
        if (ctx.turn - c.birth_turn) % 12 != 0:
            continue
        if c.age(ctx.turn) < get_species(c.species).court_exit_age(cfg["exit_after_years"]):
            continue
        if not c.living or stays(ctx, c):
            continue
        house = c.house
        if house is not None and (
            ps.houses[house].head == cid or len(ps.houses[house].members) <= 1
        ):
            continue  # a house's head and its last member stay
        pol = ctx.world.politics
        if any(cid in (pol.loans[i].borrower, pol.loans[i].lender) for i in pol.open_loans):
            continue  # a man with an open loan stays at court until it is settled
        if any(
            ps.characters[k].living
            and ps.characters[k].age(ctx.turn) < get_species(ps.characters[k].species).maturity_age
            for k in c.children
        ):
            continue  # a parent with young children stays
        ev = ctx.emit(
            "character.left_court",
            actors=ops.char_actors(ps, cid),
            place=ops.seat_place(ctx.world, house),
            details={"character": cid, "age": c.age(ctx.turn)},
            summary_params={"age": c.age(ctx.turn)},
        )
        ops.maybe_extinct(ctx, house, cid, "left_court", ev)


# ---- grants ----------------------------------------------------------------------------------


def raise_to_title(ctx: TurnContext, t: Title, granter: int | None, cause: int | None) -> int:
    """A household man is raised to ``t`` and founds a house (keep rare: only when no kin or
    claimant can take it)."""
    world = ctx.world
    ps = world.people
    rng = ctx.rng
    if granter is not None and not ps.characters[granter].living:
        granter = None
    g = None if granter is None else ps.characters[granter]
    species_of = (
        g.species
        if g is not None
        else (ps.characters[t.holder].species if t.holder is not None else "human")
    )
    seat = t.province if t.province is not None else (t.holds[0] if t.holds else None)
    seat_prov = world.provinces[seat if seat is not None else 0]
    name = seat_prov.name if seat_prov.name.lower() not in ps.house_names else new_house_name(
        ps, world.config.seed, world.cultures, seat_prov.culture, rng
    )  # fmt: skip
    founder_id = len(ps.characters)
    hid = len(ps.houses)
    actors = [
        ActorRef(kind="house", id=hid, role="house"),
        ActorRef(kind="character", id=founder_id, role="founder"),
    ]
    if g is not None:
        actors.append(ActorRef(kind="character", id=g.id, role="granter"))
        actors.extend(ops.house_actor(g.house, "granter_house"))
    ev = ctx.emit(
        "house.raised",
        actors=actors,
        place=None if seat is None else EntityRef(kind="province", id=seat),
        details={
            "house": hid, "name": name, "founder": founder_id, "seat": seat, "title": t.id,
            "granter": granter,
        },
        caused_by=[] if cause is None else [cause],
    )  # fmt: skip
    species = species_of
    age = round(
        get_species(species).maturity_age + (9 + 14 * rng.random()) * get_species(species).scale
    )
    ops.emit_appeared(
        ctx, rng, sex="male" if rng.random() < 0.5 else "female", species=species,
        culture=seat_prov.culture, house=hid, origin="raised", age_years=age, caused_by=[ev],
    )  # fmt: skip
    return ops.emit_title_passed(ctx, t.id, founder_id, "grant", [ev])


def grant_candidates(ctx: TurnContext, x: Character, t: Title) -> list[int]:
    """Close kin only: children, siblings, then nephews and nieces; landless and living."""
    ps = ctx.world.people
    seen: set[int] = {x.id}
    out: list[int] = []

    def add(cid: int) -> None:
        c = ps.characters[cid]
        if cid not in seen and c.living and not c.titles:
            seen.add(cid)
            out.append(cid)

    for k in sorted(x.children, key=lambda i: (ps.characters[i].birth_turn, i)):
        add(k)
    sibs = kin.siblings(ps, x)
    for s in sibs:
        add(s)
    for s in sibs:
        for n in sorted(ps.characters[s].children):
            add(n)
    return out


def grant_title(ctx: TurnContext, x: Character, t: Title) -> None:
    """Pass a surplus title to close kin. With nobody suitable the lord simply keeps it."""
    ps = ctx.world.people
    cands = grant_candidates(ctx, x, t)
    k = ctx.knowledge(x.id)
    pick = scripted.choose_grantee(k, x.id, t.id, cands) if cands else None
    if pick is None:
        return
    r = ps.characters[pick]
    child_lines, others = kin.heir_candidates(ps, x.id, succession.sex_pref(ctx, x))
    order = child_lines + others
    heir = order[0] if order else None
    ev = ops.emit_title_passed(ctx, t.id, pick, "grant")
    if t.tier >= 1 and r.house is not None and r.house == x.house and pick != heir:
        succession.offshoot_for(ctx, r, t, ev)
    succession._opinion(
        ctx, pick, x.id, succession.GRANTED_VALUE, "granted", succession.GRANTED_HALF_LIFE, ev
    )


def grants(ctx: TurnContext) -> None:
    ps = ctx.world.people
    caps = demography()["court"]["demesne_cap"]
    for cid in list(ps.living):
        c = ps.characters[cid]
        if len(c.titles) < 2 or not c.living:
            continue
        prim = ps.primary_title(c)
        assert prim is not None
        cap = caps[CAP_BY_TIER[prim.tier]]
        extras = sorted(
            (ps.titles[t] for t in c.titles if t != prim.id), key=lambda t: (t.tier, -t.id)
        )
        total = sum(WEIGHT[t.tier] for t in extras)
        if total <= cap:
            continue
        shed: list[Title] = []
        for t in extras:
            if total <= cap:
                break
            shed.append(t)
            total -= WEIGHT[t.tier]
        for t in shed:
            grant_title(ctx, c, t)


# ---- marriage --------------------------------------------------------------------------------


def _lowborn_spouse(ctx: TurnContext, seeker: Character) -> None:
    ps = ctx.world.people
    rng = ctx.rng
    sp = get_species(seeker.species)
    sex = "female" if seeker.sex == "male" else "male"
    gap = (int(rng.integers(-3, 4))) * sp.scale
    age = max(sp.maturity_age, round(seeker.age(ctx.turn) + gap))
    cid = ops.emit_appeared(
        ctx, rng, sex=sex, species=seeker.species, culture=seeker.culture, house=None,
        origin="lowborn_spouse", age_years=age, place=ops.seat_place(ctx.world, seeker.house),
    )  # fmt: skip
    ops.emit_married(ctx, seeker.id, cid)
    del ps


def matchmaking(ctx: TurnContext) -> None:
    ps = ctx.world.people
    chars = ps.characters
    cfg = demography()["court"]
    pool_m: list[Character] = []
    pool_f: list[Character] = []
    for cid in ps.living:
        c = chars[cid]
        if c.spouse is not None:
            continue
        sp = get_species(c.species)
        age = (ctx.turn - c.birth_turn) / 12.0
        first = sp.maturity_age + cfg["marry_min_offset"][c.sex] * sp.scale
        if age < first or age > sp.maturity_age + cfg["marry_span_years"] * sp.scale:
            continue
        (pool_m if c.sex == "male" else pool_f).append(c)
    pool = pool_m + pool_f
    if not pool:
        return
    rng = ctx.rng
    rolls = rng.random(len(pool))
    seekers = [c for c, r in zip(pool, rolls, strict=True) if r < cfg["seek_monthly"]]
    for seeker in seekers:
        if seeker.spouse is not None:
            continue
        opp = pool_f if seeker.sex == "male" else pool_m
        cand: list[int] = []
        if opp:
            for i in rng.integers(0, len(opp), size=min(CANDIDATES, len(opp))):
                o = opp[int(i)]
                if o.spouse is None and o.id not in cand:
                    cand.append(o.id)
        k = ctx.knowledge(seeker.id)
        choice = scripted.choose_spouse(k, seeker.id, cand)
        if choice is not None:
            ops.emit_married(ctx, seeker.id, choice)
            continue
        sp = get_species(seeker.species)
        waited = seeker.age(ctx.turn) >= sp.maturity_age + cfg["lowborn_after_years"] * sp.scale
        if (
            waited
            and anchored(ctx, seeker)
            and rng.random() < cfg["lowborn_monthly"]
            and scripted.wants_lowborn_match(k, seeker.id)
        ):
            _lowborn_spouse(ctx, seeker)


def run(ctx: TurnContext) -> None:
    leave_court(ctx)
    grants(ctx)
    matchmaking(ctx)
    ops.sweep_extinct(ctx)
