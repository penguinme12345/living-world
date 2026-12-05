"""Succession and regency: what happens to a dead holder's titles (D-24).

Mechanics: the heir order and the law are the simulation's rules (read from the truth). Whom to
appoint as regent is a decision and goes through ``livingworld.minds`` and the Knowledge accessor.
Everything here emits events; the reducers change the state.

Order of an estate: titles by tier (Crown, March, hold) then id.

* eldest law: every title goes to the heir;
* partition law: the primary title goes to the heir; the other titles go to the other children
  of the dead holder in birth order (a hold follows its de jure March when that March is in the
  estate); leftovers go to the heir. Children who receive titles and are not the heir found an
  offshoot house;
* no heir: a hold or March escheats to the nearest living holder up the liege chain; a Crown
  passes to its strongest vassal (``vassal_elevated``); a Crown with no vassals is raised to a
  new house (``court``-style fallback).
"""

from __future__ import annotations

from livingworld.contracts import ActorRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import kin, ops
from livingworld.engine.people.names import new_house_name
from livingworld.engine.people.species import demography, get_species
from livingworld.engine.people.state import CROWN, Character, PeopleState, Title
from livingworld.minds import scripted

PASSED_OVER_VALUE = -40
PASSED_OVER_HALF_LIFE = 25.0
GRANTED_VALUE = 25
GRANTED_HALF_LIFE = 20.0
DISPOSSESSED_VALUE = -30
DISPOSSESSED_HALF_LIFE = 20.0


def sex_pref(ctx: TurnContext, c: Character) -> str | None:
    cfg = ctx.world.config
    cultures = ctx.world.cultures
    group = cultures.index(c.culture) if c.culture in cultures else 0
    return cfg.sex_preference.get(str(group))


def is_minor(ctx: TurnContext, c: Character) -> bool:
    return c.age(ctx.turn) < get_species(c.species).maturity_age


def estate(ctx: TurnContext, dead: Character) -> list[Title]:
    ps = ctx.world.people
    return sorted((ps.titles[t] for t in dead.titles), key=lambda t: (-t.tier, t.id))


def _liege_holder(ctx: TurnContext, t: Title, dead_id: int) -> int | None:
    """The nearest living holder up the liege chain of ``t`` (not the dead holder)."""
    ps = ctx.world.people
    cur = t.liege
    for _ in range(8):
        if cur is None:
            return None
        lt = ps.titles[cur]
        h = lt.holder
        if h is not None and h != dead_id and ps.characters[h].living:
            return h
        cur = lt.liege
    return None


def _strongest_vassal(ctx: TurnContext, crown: Title, dead_id: int) -> int | None:
    ps = ctx.world.people
    realm = crown.realm
    counts: dict[int, int] = {}
    for t in ps.titles:
        if t.tier == CROWN or t.holder is None or t.holder == dead_id:
            continue
        if ps.realm_of(t.id) == realm and ps.characters[t.holder].living:
            counts[t.holder] = counts.get(t.holder, 0) + 1
    if not counts:
        return None
    return max(sorted(counts), key=lambda h: (counts[h], -h))


KEPT_CROWNS = 3  # an heir keeps at most this many Crowns of a union when vassals can take the rest
UNION_CROWNS = 4  # a union of this many Crowns is divided among the children at death


def plan_estate(
    ctx: TurnContext, dead: Character
) -> tuple[list[tuple[Title, int, str]], list[int]]:
    """``[(title, recipient, reason)]`` in emission order, plus the heir's passed-over
    competitors (children lines and siblings, eldest first)."""
    ps = ctx.world.people
    titles = estate(ctx, dead)
    primary = titles[0]
    pref = sex_pref(ctx, dead)
    child_lines, others = kin.heir_candidates(ps, dead.id, pref)
    order = child_lines + others
    out: list[tuple[Title, int, str]] = []
    if order:
        heir = order[0]
        union = sum(1 for t in titles if t.tier == CROWN) >= UNION_CROWNS
        if (primary.law == "eldest" and not union) or len(titles) == 1:
            out = [(t, heir, "inheritance") for t in titles]
        else:
            pool = [c for c in child_lines[1:]]
            holder_of: dict[int, int] = {primary.id: heir}
            out.append((primary, heir, "inheritance"))
            crowns_seen = 1 if primary.tier == CROWN else 0
            for t in titles[1:]:
                parent = t.de_jure_liege
                reason = None
                if t.tier == CROWN:
                    crowns_seen += 1
                if parent in holder_of and parent != primary.id:
                    recipient = holder_of[parent]
                elif pool:
                    recipient = pool.pop(0)
                else:
                    recipient = heir
                    if t.tier == CROWN and crowns_seen > KEPT_CROWNS:
                        # an empire is too big for one heir: the strongest vassal takes it
                        v = _strongest_vassal(ctx, t, dead.id)
                        if v is not None:
                            recipient, reason = v, "vassal_elevated"
                holder_of[t.id] = recipient
                if reason is None:
                    reason = "partition" if recipient != heir and not union else "inheritance"
                out.append((t, recipient, reason))
        return out, [c for c in order[1:]]
    # no heir
    if primary.tier == CROWN:
        elevated = _strongest_vassal(ctx, primary, dead.id)
        if elevated is not None:
            out.append((primary, elevated, "vassal_elevated"))
            out.extend((t, elevated, "escheat") for t in titles[1:])
            return out, []
        return [], []
    recipient = _liege_holder(ctx, primary, dead.id)
    if recipient is None:
        return [], []
    return [(t, recipient, "escheat") for t in titles], []


def _repoint(ctx: TurnContext, holder: int, caused_by: list[int]) -> None:
    """Lower titles held by ``holder`` answer to his primary title (de facto)."""
    ps = ctx.world.people
    h = ps.characters[holder]
    primary = ps.primary_title(h)
    if primary is None:
        return
    for tid in sorted(h.titles):
        t = ps.titles[tid]
        if t.tier < primary.tier and t.liege != primary.id:
            ops.emit_liege_changed(ctx, tid, primary.id, caused_by)


def line_members(ps: PeopleState, r: Character, hid: int | None) -> list[int]:
    """``r`` with his spouse and every living descendant (married or not) who sits in house
    ``hid`` (a spouse may also be houseless): the line that moves together."""
    out = {r.id}
    stack = [r.id]
    while stack:
        c = ps.characters[stack.pop()]
        sp = c.spouse
        if sp is not None and sp not in out:
            s = ps.characters[sp]
            if s.living and s.house in (hid, None):
                out.add(sp)
        for k in c.children:
            ch = ps.characters[k]
            if k not in out and ch.living and ch.house == hid:
                out.add(k)
                stack.append(k)
    return sorted(out)


def offshoot_for(ctx: TurnContext, r: Character, t: Title, cause: int | None = None) -> int | None:
    """Found an offshoot house for ``r`` and his whole line (spouse, children, grandchildren),
    named after the seat of ``t``. Never takes the last members of the parent house."""
    ps = ctx.world.people
    world = ctx.world
    cfg = world.config
    if r.house is None:
        return None
    members = line_members(ps, r, r.house)
    if len(members) < 2:
        return None  # a lone man does not found a house; he stays in his father's
    if not any(m not in members for m in ps.houses[r.house].members):
        return None
    seat = t.province if t.province is not None else (t.holds[0] if t.holds else None)
    base = world.provinces[seat].name if seat is not None else None
    name = base if base and base.lower() not in ps.house_names else new_house_name(
        ps, cfg.seed, world.cultures, r.culture, ctx.rng
    )  # fmt: skip
    return ops.emit_house_founded(
        ctx, name=name, founder=r.id, parent_house=r.house, seat=seat, origin="offshoot",
        members=members, caused_by=None if cause is None else [cause],
    )  # fmt: skip


def move_line_to_mother(ctx: TurnContext, mother: Character, cause: int) -> None:
    """A woman who inherits her house's title takes her children (and their lines) into it, but
    only where she outranks their father (D-24: the higher-ranked parent's house; a tie goes to
    the father)."""
    ps = ctx.world.people
    hid = mother.house
    if hid is None:
        return
    moving: set[int] = set()
    for k in mother.children:
        ch = ps.characters[k]
        if not (ch.living and ch.house is not None and ch.house != hid and k not in moving):
            continue
        father = None if ch.father is None else ps.characters[ch.father]
        if father is not None and ps.rank(father) >= ps.rank(mother):
            continue  # the child follows the higher-ranked parent; a tie goes to the father
        moving.update(line_members(ps, ch, ch.house))
    moving = {m for m in moving if ps.characters[m].house != hid}
    if not moving:
        return
    olds = sorted({ps.characters[m].house for m in moving if ps.characters[m].house is not None})  # type: ignore[type-var]
    ev = ctx.emit(
        "house.line_moved",
        actors=[
            ActorRef(kind="house", id=hid, role="house"),
            ActorRef(kind="character", id=mother.id, role="character"),
            *[ActorRef(kind="house", id=o, role="previous_house") for o in olds],  # type: ignore[arg-type]
        ],
        place=ops.seat_place(ctx.world, hid),
        details={"house": hid, "character": mother.id, "members": sorted(moving), "from": olds},
        caused_by=[cause],
        summary_params={"count": len(moving)},
    )
    for o in olds:
        ops.maybe_extinct(ctx, o, mother.id, "line_moved", ev, into=hid)


def _opinion(
    ctx: TurnContext, who: int, toward: int, value: int, reason: str, half: float, cause: int
) -> None:
    ps = ctx.world.people
    a, b = ps.characters[who], ps.characters[toward]
    if not a.living or who == toward:
        return
    ctx.emit(
        "opinion.formed",
        actors=[
            ActorRef(kind="character", id=who, role="character"),
            ActorRef(kind="character", id=toward, role="target"),
            *ops.house_actor(a.house, "house"),
            *ops.house_actor(b.house, "target_house"),
        ],
        details={
            "character": who, "target": toward, "value": value, "reason": reason,
            "half_life": half,
        },
        caused_by=[cause],
        summary_params={"reason": reason, "value": value},
        summary_key=f"opinion.formed.{reason}",
    )  # fmt: skip


def resolve_estate(ctx: TurnContext, dead_id: int, death_event: int) -> None:
    ps = ctx.world.people
    dead = ps.characters[dead_id]
    if not dead.titles:
        return
    plan, rivals = plan_estate(ctx, dead)
    if not plan:
        _raise_fallback(ctx, dead, death_event)
        return
    primary = plan[0][0]
    heir_id = plan[0][1]
    heir_first_reason = plan[0][2]
    passed: list[int] = []
    founded: set[int] = set()
    for t, recipient, reason in plan:
        r = ps.characters[recipient]
        if (
            reason == "partition"
            and t.tier >= 1
            and recipient not in founded
            and r.house is not None
            and r.house == dead.house
            and recipient != heir_id
        ):
            offshoot_for(ctx, r, t, death_event)
            founded.add(recipient)
        ev = ops.emit_title_passed(ctx, t.id, recipient, reason, [death_event])
        passed.append(ev)
    recipients = sorted({rec for _, rec, _ in plan})
    for rec in recipients:
        _repoint(ctx, rec, [passed[0]])
    heir = ps.characters[heir_id]
    if (
        heir_first_reason == "inheritance"
        and heir.house is not None
        and heir.house == dead.house
        and heir_id not in founded
    ):
        if heir.sex == "female":
            move_line_to_mother(ctx, heir, passed[0])
        elif heir_id in dead.children:
            # a landed cadet's land passes to his own line: that line becomes an offshoot
            line = line_members(ps, heir, heir.house)
            head = ps.houses[heir.house].head
            if head is not None and head not in line:
                offshoot_for(ctx, heir, plan[0][0], passed[0])
    # claims and grudges for those passed over (only when someone did inherit by blood)
    if heir_first_reason == "inheritance" and rivals:
        cap = demography()["court"]["claims_per_succession"]
        gained = 0
        for rv in rivals:
            if gained >= cap:
                break
            c = ps.characters[rv]
            if not c.living or rv in recipients or (c.house != dead.house and c.id not in (
                kin.siblings(ps, dead)
            )):  # fmt: skip
                continue
            ctx.emit(
                "claim.gained",
                actors=[
                    ActorRef(kind="character", id=rv, role="claimant"),
                    ActorRef(kind="title", id=primary.id, role="title"),
                    *ops.house_actor(c.house, "house"),
                ],
                place=ops.title_place(ctx.world, primary.id),
                details={"claimant": rv, "title": primary.id, "reason": "passed_over"},
                caused_by=[passed[0]],
                summary_params={"reason": "passed_over"},
            )
            _opinion(
                ctx, rv, heir_id, PASSED_OVER_VALUE, "passed_over", PASSED_OVER_HALF_LIFE, passed[0]
            )
            gained += 1
    elif (
        heir_first_reason in ("escheat", "vassal_elevated")
        and dead.spouse is not None
        and ps.characters[dead.spouse].living
    ):
        # escheat / elevation: the widow(er) resents the one who took the lands
        _opinion(
            ctx, dead.spouse, heir_id, DISPOSSESSED_VALUE, "dispossessed",
            DISPOSSESSED_HALF_LIFE, passed[0],
        )  # fmt: skip
    # minors take their titles under a regent
    for rec in recipients:
        if is_minor(ctx, ps.characters[rec]) and ps.characters[rec].regent is None:
            begin_regency(ctx, rec, passed[0])
    del heir


def _raise_fallback(ctx: TurnContext, dead: Character, death_event: int) -> None:
    """No heir and no one to take the title: a household man is raised to the lands."""
    from livingworld.engine.systems import court

    for t in estate(ctx, dead):
        court.raise_to_title(ctx, t, granter=_liege_holder(ctx, t, dead.id), cause=death_event)


def regent_options(ctx: TurnContext, ward: Character) -> list[tuple[int, int]]:
    ps = ctx.world.people
    out: list[tuple[int, int]] = []
    seen = {ward.id}
    for pid in (ward.mother, ward.father):
        if pid is not None and pid not in seen and ps.characters[pid].living:
            seen.add(pid)
            out.append((pid, 0))
    if ward.house is not None:
        for mid in ps.houses[ward.house].members:
            if mid not in seen:
                seen.add(mid)
                out.append((mid, 1))
    prim = ps.primary_title(ward)
    if prim is not None:
        lh = _liege_holder(ctx, prim, ward.id)
        if lh is not None and lh not in seen:
            out.append((lh, 2))
    return out


def begin_regency(ctx: TurnContext, ward_id: int, cause: int) -> None:
    ps = ctx.world.people
    ward = ps.characters[ward_id]
    k = ctx.knowledge(ward_id)
    regent = scripted.choose_regent(k, ward_id, regent_options(ctx, ward))
    if regent is None:
        return
    r = ps.characters[regent]
    ctx.emit(
        "regency.began",
        actors=[
            ActorRef(kind="character", id=ward_id, role="ward"),
            ActorRef(kind="character", id=regent, role="regent"),
            *ops.house_actor(ward.house, "house"),
            *ops.house_actor(r.house, "regent_house"),
        ],
        place=ops.seat_place(ctx.world, ward.house),
        details={"ward": ward_id, "regent": regent, "titles": sorted(ward.titles)},
        caused_by=[cause],
        summary_params={"age": ward.age(ctx.turn)},
    )


def end_regency(ctx: TurnContext, ward_id: int, reason: str) -> int:
    ps = ctx.world.people
    ward = ps.characters[ward_id]
    regent = ward.regent
    assert regent is not None
    r = ps.characters[regent]
    return ctx.emit(
        "regency.ended",
        actors=[
            ActorRef(kind="character", id=ward_id, role="ward"),
            ActorRef(kind="character", id=regent, role="regent"),
            *ops.house_actor(ward.house, "house"),
            *ops.house_actor(r.house, "regent_house"),
        ],
        place=ops.seat_place(ctx.world, ward.house),
        details={"ward": ward_id, "regent": regent, "reason": reason},
        summary_params={"reason": reason},
    )


def maintain_regencies(ctx: TurnContext) -> None:
    ps = ctx.world.people
    for wid in sorted(ps.wards):
        ward = ps.characters[wid]
        if ward.regent is None:
            continue
        if not ward.living:
            end_regency(ctx, wid, "ward_died")
        elif not ps.characters[ward.regent].living:
            ev = end_regency(ctx, wid, "regent_died")
            if is_minor(ctx, ward) and ward.titles:
                begin_regency(ctx, wid, ev)
        elif not is_minor(ctx, ward):
            end_regency(ctx, wid, "came_of_age")
