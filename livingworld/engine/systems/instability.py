"""Instability (Step 3d): vassal factions, independence revolts, claimant coups, succession
crises and uprisings.

Runs last, after ``succession``, so it sees this turn's ``title.passed``. Every roll (claimant
success, uprising outcome and length) is drawn here and recorded in the event that starts the
thing; the resolving event only reports it. Independence is a fixed event sequence:
``realm.founded``,
``title.created``, ``title.passed(independence)``, ``title.liege_changed`` for each seceding
March, then an ordinary ``war.declared`` (kind ``independence``) played by the 3b machinery.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people.reducers import _subtree_holds
from livingworld.engine.politics import rules
from livingworld.engine.systems.war import _war_actors, war_name
from livingworld.minds import instability as mind

NAME = "instability"
FACTION_COOLDOWN_YEARS = 16
STALE_YEARS = 15
MIN_FACTION_MONTHS = 6
CRISIS_MIN_MONTHS = 6
CRISIS_MAX_MONTHS = 24
CRISIS_COOLDOWN_YEARS = 10
UPRISING_MONTH = 10


# ---- helpers ---------------------------------------------------------------------------------


def _faction_actors(ctx: TurnContext, f) -> list[ActorRef]:  # type: ignore[no-untyped-def]
    ps = ctx.world.people
    out = [
        ActorRef(kind="faction", id=f.id, role="faction"),
        ActorRef(kind="title", id=f.target, role="target"),
        *ops.char_actors(ps, f.leader, "leader", "leader_house"),
    ]
    realm = ps.titles[f.target].realm
    if realm is not None:
        out.append(ActorRef(kind="realm", id=realm, role="realm"))
    holder = ps.titles[f.target].holder
    if holder is not None:
        out.extend(ops.char_actors(ps, holder, "liege", "liege_house"))
    return out


def _march_titles(ctx: TurnContext, cid: int, crown: int) -> list[int]:
    ps = ctx.world.people
    return sorted(
        t
        for t in ps.characters[cid].titles
        if ps.titles[t].tier == 1 and ps.titles[t].liege == crown
    )


def _men(ctx: TurnContext, members: list[int], crown: int) -> tuple[int, int]:
    world = ctx.world
    mine = 0
    for m in members:
        for t in _march_titles(ctx, m, crown):
            mine += sum(world.provinces[h].manpower for h in _subtree_holds(world.people, t))
    theirs = max(1, rules.levy_capacity(world, [crown]) - mine)
    return mine, theirs


def _strength(ctx: TurnContext, members: list[int], crown: int) -> float:
    mine, theirs = _men(ctx, members, crown)
    return round(min(2.0, mine / theirs), 3)


def _last_end(ctx: TurnContext, crown: int) -> int | None:
    best = None
    for f in ctx.world.politics.factions:
        if f.target == crown and f.ended_turn is not None:
            best = f.ended_turn if best is None else max(best, f.ended_turn)
    return best


# ---- independence factions -------------------------------------------------------------------


def scan_vassals(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    turn = ctx.turn
    for cid in ps.living:
        if (turn + cid) % 12 != 0:
            continue
        c = ps.characters[cid]
        if c.captor is not None or c.regent is not None:
            continue
        marches = [t for t in c.titles if ps.titles[t].tier == 1]
        if not marches:
            continue
        crown = ps.titles[marches[0]].liege
        if crown is None or ps.titles[crown].tier != 2:
            continue
        liege = ps.titles[crown].holder
        if liege is None or liege == cid:
            continue
        if any(
            f.target == crown and cid in f.members
            for f in map(pol.factions.__getitem__, pol.active_factions)
        ):
            continue
        k = ctx.knowledge(cid)
        noise = float(ctx.rng.uniform(-1.0, 1.0))
        existing = next(
            (
                pol.factions[i]
                for i in pol.active_factions
                if pol.factions[i].target == crown and pol.factions[i].kind == "independence"
            ),
            None,
        )
        if existing is not None:
            if mind.wants_faction(k, cid, liege, noise, founding=False):
                members = [*existing.members, cid]
                strength = _strength(ctx, members, crown)
                ctx.emit(
                    "faction.joined",
                    actors=[
                        *_faction_actors(ctx, existing),
                        *ops.char_actors(ps, cid, "member", "member_house"),
                    ],
                    details={"faction": existing.id, "member": cid, "strength": strength},
                    summary_params={"strength": strength},
                )
            continue
        last = _last_end(ctx, crown)
        if last is not None and turn - last < FACTION_COOLDOWN_YEARS * 12:
            continue
        if any(pol.wars_of(crown) or []):
            continue
        if not mind.wants_faction(k, cid, liege, noise, founding=True):
            continue
        fid = len(pol.factions)
        strength = _strength(ctx, [cid], crown)
        ctx.emit(
            "faction.formed",
            actors=[
                ActorRef(kind="faction", id=fid, role="faction"),
                ActorRef(kind="title", id=crown, role="target"),
                *ops.char_actors(ps, cid, "leader", "leader_house"),
                *(
                    [ActorRef(kind="realm", id=ps.titles[crown].realm, role="realm")]
                    if ps.titles[crown].realm is not None
                    else []
                ),
            ],
            details={
                "faction": fid,
                "kind": "independence",
                "target": crown,
                "leader": cid,
                "claimant": None,
                "strength": strength,
            },
            summary_params={"kind": "independence"},
        )


def _secede(ctx: TurnContext, f) -> bool:  # type: ignore[no-untyped-def]
    """Found the new Crown and go to war. Returns True when the war began."""
    world = ctx.world
    ps, pol = world.people, world.politics
    crown = f.target
    old_holder = ps.titles[crown].holder
    if old_holder is None or pol.wars_of(crown):
        return False
    defenders = rules.crowns_of(world, old_holder)
    if any(pol.wars_of(t) for t in defenders):
        return False
    marches: list[int] = []
    for m in f.members:
        if ps.characters[m].living:
            marches += _march_titles(ctx, m, crown)
    leader_marches = [t for t in marches if ps.titles[t].holder == f.leader]
    if not leader_marches:
        return False
    holds: list[int] = []
    for t in marches:
        holds += _subtree_holds(ps, t)
    d = ps.titles[crown]
    liege_capital = world.realms[d.realm].capital if d.realm is not None else None
    holds = sorted(set(holds) - {liege_capital})  # the liege keeps his own capital
    if not holds:
        return False
    seat = ps.titles[leader_marches[0]]
    capital = seat.holds[0] if seat.holds and seat.holds[0] in holds else holds[0]
    realm_id = len(world.realms)
    tid = len(ps.titles)
    taken = {t.name for t in ps.titles if t.tier == 2}
    crown_word = world.config.vocabulary["crown"]
    name = next(
        (
            f"{crown_word} of {world.provinces[h].name}"
            for h in [capital, *holds]
            if f"{crown_word} of {world.provinces[h].name}" not in taken
        ),
        f"{crown_word} of {world.provinces[capital].name} Reach",
    )
    realm_ev = ctx.emit(
        "realm.founded",
        actors=[ActorRef(kind="realm", id=realm_id, role="subject")],
        place=EntityRef(kind="province", id=capital),
        details={
            "realm": realm_id,
            "title": tid,
            "name": name,
            "tier": "crown",
            "capital": capital,
            "provinces": holds,
        },
    )
    created = ctx.emit(
        "title.created",
        actors=[ActorRef(kind="title", id=tid, role="title")],
        place=EntityRef(kind="province", id=capital),
        details={
            "title": tid,
            "tier": "crown",
            "name": name,
            "de_jure_liege": None,
            "law": d.law,
            "province": None,
            "realm": realm_id,
            "holds": holds,
        },
        caused_by=[realm_ev],
        summary_params={"tier": "crown"},
    )
    passed = ops.emit_title_passed(ctx, tid, f.leader, "independence", [created])
    for t in marches:
        ops.emit_liege_changed(
            ctx, t, tid, [passed], extra={"from_realm": d.realm, "to_realm": realm_id}
        )
    wid = len(pol.wars)
    goal = [world.realms[d.realm].capital] if d.realm is not None else [holds[0]]
    wname = war_name(world, goal)
    ctx.emit(
        "war.declared",
        actors=_war_actors(world, wid, [tid], defenders),
        place=EntityRef(kind="province", id=goal[0]),
        details={
            "war": wid,
            "name": wname,
            "kind": "independence",
            "pretext": "independence",
            "attackers": [tid],
            "defenders": defenders,
            "goal": goal,
            "why": ["independence"],
            "score": 0,
            "faction": f.id,
        },
        caused_by=[passed],
        summary_params={"kind": "independence", "pretext": "independence", "name": wname},
    )
    ctx.emit(
        "faction.dissolved",
        actors=_faction_actors(ctx, f),
        details={"faction": f.id, "reason": "independence", "war": wid},
        caused_by=[passed],
        summary_params={"reason": "independence"},
    )
    return True


def run_factions(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    turn = ctx.turn
    for fid in list(pol.active_factions):
        f = pol.factions[fid]
        if f.kind != "independence":
            continue
        crown = f.target
        liege = ps.titles[crown].holder
        if not ps.characters[f.leader].living or liege is None or liege == f.leader:
            why = (
                "leader_died" if not ps.characters[f.leader].living
                else "no_liege" if liege is None else "leader_crowned"
            )  # fmt: skip
            ctx.emit(
                "faction.dissolved",
                actors=_faction_actors(ctx, f),
                details={"faction": fid, "reason": why},
                summary_params={"reason": why},
            )
            continue
        if turn - f.formed_turn > STALE_YEARS * 12 or not _march_titles(ctx, f.leader, crown):
            ctx.emit(
                "faction.dissolved",
                actors=_faction_actors(ctx, f),
                details={"faction": fid, "reason": "stale"},
                summary_params={"reason": "stale"},
            )
            continue
        if (turn + fid) % 3 != 0 or turn - f.formed_turn < MIN_FACTION_MONTHS:
            continue
        members = [m for m in f.members if ps.characters[m].living]
        strength = _strength(ctx, members, crown)
        if strength < mind.ULTIMATUM_STRENGTH:
            continue
        if any(pol.wars_of(t) for t in rules.crowns_of(world, liege)):
            continue  # a Crown at war cannot be seceded from: wait, no new ultimatum
        k = ctx.knowledge(liege)
        noise = float(ctx.rng.uniform(-1.0, 1.0))
        ult = ctx.emit(
            "faction.ultimatum",
            actors=_faction_actors(ctx, f),
            details={"faction": fid, "demand": "independence", "strength": strength},
            summary_params={"strength": strength},
        )
        if mind.liege_concedes(k, liege, f.leader, strength, noise):
            gift = max(0, min(ps.characters[liege].gold // 4, 400))
            if gift > 0 and liege != f.leader:
                ctx.emit(
                    "treasury.transferred",
                    actors=[
                        *ops.char_actors(ps, liege, "payer", "payer_house"),
                        *ops.char_actors(ps, f.leader, "payee", "payee_house"),
                    ],
                    details={"from": liege, "to": f.leader, "amount": gift, "reason": "gift"},
                    caused_by=[ult],
                    summary_params={"amount": gift, "reason": "gift"},
                )
            conceded = ctx.emit(
                "faction.conceded",
                actors=_faction_actors(ctx, f),
                details={"faction": fid, "concession": "gift"},
                caused_by=[ult],
            )
            ctx.emit(
                "faction.dissolved",
                actors=_faction_actors(ctx, f),
                details={"faction": fid, "reason": "conceded"},
                caused_by=[conceded],
                summary_params={"reason": "conceded"},
            )
        else:
            _secede(ctx, f)


# ---- claimant coups and succession crises ----------------------------------------------------


def open_crises(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for ev in ctx.events_this_turn("title.passed"):
        if ev.details.get("reason") not in ("inheritance", "partition"):
            continue
        tid = int(ev.details["title"])
        t = ps.titles[tid]
        if t.tier == 0 or t.holder is None:
            continue
        if any(pol.crises[i].title == tid for i in pol.active_crises):
            continue
        if any(
            c.title == tid
            and c.ended_turn is not None
            and ctx.turn - c.ended_turn < CRISIS_COOLDOWN_YEARS * 12
            for c in pol.crises
        ):
            continue
        holder = t.holder
        hc = ps.characters[holder]
        k = ctx.knowledge(holder)
        best = None
        for cl in sorted(t.claimants):
            c = ps.characters[cl]
            if cl == holder or not c.living or c.captor is not None:
                continue
            if c.age(ctx.turn) < 16:
                continue
            if k.opinion(cl, holder) > -20:
                continue
            if best is None or k.opinion(cl, holder) < k.opinion(best, holder):
                best = cl
        if best is None:
            continue
        noise = float(ctx.rng.uniform(-1.0, 1.0))
        if not mind.wants_claim_pressed(ctx.knowledge(best), best, holder, noise):
            continue
        reason = (
            "minor_heir"
            if hc.age(ctx.turn) < 16
            else "partition"
            if ev.details["reason"] == "partition"
            else "passed_over"
        )
        months = int(ctx.rng.integers(CRISIS_MIN_MONTHS, CRISIS_MAX_MONTHS + 1))
        roll = float(ctx.rng.random())
        pct = (
            0.25 + 0.012 * (k.opinion(holder, best) * -1) + (0.2 if reason == "minor_heir" else 0.0)
        )
        pct += 0.04 * (ps.characters[best].aptitudes[3] - hc.aptitudes[3])  # shadow-handed
        success = roll < max(0.1, min(0.75, pct))
        fid = len(pol.factions)
        cid = len(pol.crises)
        fev = ctx.emit(
            "faction.formed",
            actors=[
                ActorRef(kind="faction", id=fid, role="faction"),
                ActorRef(kind="title", id=tid, role="target"),
                *ops.char_actors(ps, best, "leader", "leader_house"),
                ActorRef(kind="character", id=holder, role="incumbent"),
            ],
            details={
                "faction": fid,
                "kind": "claimant",
                "target": tid,
                "leader": best,
                "claimant": best,
                "strength": round(pct, 3),
                "due_turn": ctx.turn + months,
                "success": success,
            },
            caused_by=[ev.id],
            summary_params={"kind": "claimant"},
        )
        ctx.emit(
            "crisis.began",
            actors=[
                ActorRef(kind="crisis", id=cid, role="crisis"),
                ActorRef(kind="title", id=tid, role="title"),
                *ops.char_actors(ps, holder, "incumbent", "incumbent_house"),
                *ops.char_actors(ps, best, "claimant", "claimant_house"),
            ],
            details={
                "crisis": cid,
                "title": tid,
                "incumbent": holder,
                "claimant": best,
                "reason": reason,
                "faction": fid,
            },
            caused_by=[fev],
            summary_params={"reason": reason},
        )


def run_crises(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for cid in list(pol.active_crises):
        cr = pol.crises[cid]
        f = pol.factions[cr.faction] if cr.faction is not None else None
        if f is None or f.ended_turn is not None:
            continue
        t = ps.titles[cr.title]
        claimant = ps.characters[cr.claimant]
        actors = [
            ActorRef(kind="crisis", id=cid, role="crisis"),
            ActorRef(kind="title", id=cr.title, role="title"),
            *ops.char_actors(ps, cr.claimant, "claimant", "claimant_house"),
        ]
        if t.holder is None or t.holder != cr.incumbent or not claimant.living:
            outcome = "claimant_died" if not claimant.living else "endured"
            ev = ctx.emit(
                "faction.dissolved",
                actors=_faction_actors(ctx, f),
                details={
                    "faction": f.id,
                    "reason": "leader_died" if not claimant.living else "stale",
                },
                summary_params={"reason": "stale"},
            )
            ctx.emit(
                "crisis.settled",
                actors=actors,
                details={"crisis": cid, "outcome": outcome},
                caused_by=[ev],
                summary_params={"outcome": outcome},
            )
            continue
        if f.due_turn is None or ctx.turn < f.due_turn:
            continue
        if f.success and claimant.captor is None:
            passed = ops.emit_title_passed(ctx, cr.title, cr.claimant, "usurpation")
            ev = ctx.emit(
                "faction.dissolved",
                actors=_faction_actors(ctx, f),
                details={"faction": f.id, "reason": "usurped"},
                caused_by=[passed],
                summary_params={"reason": "usurped"},
            )
            ctx.emit(
                "crisis.settled",
                actors=actors,
                details={"crisis": cid, "outcome": "usurped"},
                caused_by=[ev],
                summary_params={"outcome": "usurped"},
            )
            old = ps.characters[cr.incumbent]
            if old.living:
                ctx.emit(
                    "claim.gained",
                    actors=[
                        ActorRef(kind="character", id=old.id, role="claimant"),
                        ActorRef(kind="title", id=cr.title, role="title"),
                        *ops.house_actor(old.house, "house"),
                    ],
                    details={"claimant": old.id, "title": cr.title, "reason": "usurped"},
                    caused_by=[passed],
                    summary_params={"reason": "usurped"},
                )
        else:
            ev = ctx.emit(
                "faction.dissolved",
                actors=_faction_actors(ctx, f),
                details={"faction": f.id, "reason": "crushed"},
                summary_params={"reason": "crushed"},
            )
            ctx.emit(
                "crisis.settled",
                actors=actors,
                details={"crisis": cid, "outcome": "endured"},
                caused_by=[ev],
                summary_params={"outcome": "endured"},
            )


# ---- uprisings -------------------------------------------------------------------------------


def start_uprisings(ctx: TurnContext) -> None:
    if ctx.date.month != UPRISING_MONTH:
        return
    world = ctx.world
    ps, pol = world.people, world.politics
    busy = {pol.uprisings[i].province for i in pol.active_uprisings}
    cands = [p for p in world.provinces if p.unrest >= 0.35 and p.id not in busy]
    if not cands:
        return
    rolls = ctx.rng.random((len(cands), 3))
    for p, r in zip(cands, rolls, strict=True):
        chance = 0.05 + 0.6 * max(0.0, p.unrest - 0.35) + 0.2 * p.devastation
        if r[0] > chance:
            continue
        months = 3 + int(r[1] * 7)
        success = bool(r[2] < 0.3 + 0.3 * (p.unrest - 0.35))
        strength = max(10, int(p.population * 0.05))
        uid = len(pol.uprisings)
        actors = [ActorRef(kind="uprising", id=uid, role="uprising")]
        holder = ps.titles[p.id].holder
        if holder is not None:
            actors += ops.char_actors(ps, holder, "holder", "holder_house")
        if p.owner is not None:
            actors.append(ActorRef(kind="realm", id=p.owner, role="realm"))
        ctx.emit(
            "uprising.began",
            actors=actors,
            place=EntityRef(kind="province", id=p.id),
            details={
                "uprising": uid,
                "province": p.id,
                "strength": strength,
                "ends_turn": ctx.turn + months,
                "success": success,
            },
            summary_params={"strength": strength},
        )


def run_uprisings(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for uid in list(pol.active_uprisings):
        u = pol.uprisings[uid]
        if ctx.turn < u.ends_turn:
            continue
        p = world.provinces[u.province]
        holder = ps.titles[u.province].holder
        actors = [ActorRef(kind="uprising", id=uid, role="uprising")]
        if holder is not None:
            actors += ops.char_actors(ps, holder, "holder", "holder_house")
        if p.owner is not None:
            actors.append(ActorRef(kind="realm", id=p.owner, role="realm"))
        place = EntityRef(kind="province", id=u.province)
        if not u.success:
            ctx.emit(
                "uprising.crushed",
                actors=actors,
                place=place,
                details={"uprising": uid, "province": u.province},
            )
            continue
        ev = ctx.emit(
            "uprising.succeeded",
            actors=actors,
            place=place,
            details={"uprising": uid, "province": u.province},
        )
        lord_title = ps.titles[u.province].liege
        new = None if lord_title is None else ps.titles[lord_title].holder
        if new is not None and holder is not None and new != holder and ps.characters[new].living:
            ops.emit_title_passed(ctx, u.province, new, "forfeit", [ev], extra={"uprising": uid})


def run(ctx: TurnContext) -> None:
    run_uprisings(ctx)
    start_uprisings(ctx)
    open_crises(ctx)
    run_crises(ctx)
    run_factions(ctx)
    scan_vassals(ctx)
