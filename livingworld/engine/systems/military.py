"""Military (Step 3b): raising armies, marching, battles, sieges, desertion and disbanding.

Only the few armies that exist are touched each turn. An army's position between orders is
derived from its route (``Army.position``), so marching costs one event per order, not one per
month. Battle luck, siege length and commanders' fates are rolled here and recorded in the event
so replay needs no RNG. Where to march, whom to lead and how big a levy to raise are decided by
``livingworld.minds.war``.
"""

from __future__ import annotations

import math

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.politics import rules
from livingworld.engine.politics.state import Army
from livingworld.engine.systems.health import emit_death
from livingworld.minds import war as mind

NAME = "military"
QUARTER_MONTHS = (3, 6, 9, 12)
TERRAIN_DEFENCE = {"hills": 0.15, "mountains": 0.25, "forest": 0.05, "marsh": 0.05}
LUCK_SIGMA = 0.15


def _army_actors(world, a: Army, *, role: str = "army") -> list[ActorRef]:  # type: ignore[no-untyped-def]
    ps = world.people
    out = [ActorRef(kind="army", id=a.id, role=role), ActorRef(kind="war", id=a.war, role="war")]
    realm = ps.titles[a.party].realm
    if realm is not None:
        out.append(ActorRef(kind="realm", id=realm, role="realm"))
    if a.commander is not None:
        out.extend(ops.char_actors(ps, a.commander, "commander", "commander_house"))
    return out


def _disband(ctx: TurnContext, a: Army, reason: str, cause: list[int] | None = None) -> None:
    left = a.strength if reason in ("peace", "no_war") else 0
    ctx.emit(
        "army.disbanded",
        actors=_army_actors(ctx.world, a),
        place=EntityRef(kind="province", id=a.position(ctx.turn)),
        details={"army": a.id, "reason": reason, "strength_left": left, "war": a.war},
        caused_by=cause or [],
        summary_params={"reason": reason},
    )


def raise_armies(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for wid in list(pol.active_wars):
        w = pol.wars[wid]
        declared = next(iter(ctx.events_this_turn("war.declared")), None)
        for side, side_titles in enumerate((w.attackers, w.defenders)):
            polities: list[list[int]] = []
            for t0 in side_titles:
                h = ps.titles[t0].holder
                grp = (
                    [t0]
                    if h is None
                    else [c for c in rules.crowns_of(world, h) if c in side_titles]
                )
                if (
                    grp
                    and grp[0] not in [p[0] for p in polities]
                    and not any(t0 in p for p in polities)
                ):
                    polities.append(grp)
            for titles in polities:
                _raise_polity(ctx, w, wid, side, titles, declared)


def _raise_polity(ctx, w, wid: int, side: int, titles: list[int], declared) -> None:  # type: ignore[no-untyped-def]
    world = ctx.world
    ps, pol = world.people, world.politics
    cfg = rules.tuning()["war"]
    mine = [pol.armies[a] for a in pol.active_armies if pol.armies[a].war == wid
            and pol.armies[a].party in titles]  # fmt: skip
    if mine:
        return
    ended = [
        a.ended_turn for a in pol.armies
        if a.war == wid and a.ended_turn is not None and a.party in titles
    ]  # fmt: skip
    if len(ended) >= cfg["max_armies_per_side"] + 1:
        return
    if ended and ctx.turn - max(ended) < cfg["reraise_cooldown"]:
        return
    lead = None
    for t in titles:
        lead = ps.titles[t].holder
        if lead is not None:
            break
    if lead is None:
        return
    k = ctx.knowledge(lead)
    frac = mind.choose_levy_fraction(k, lead)
    realms = {ps.titles[t].realm for t in titles}
    sources = []
    for p in world.provinces:
        if p.owner in realms and p.occupier is None:
            n = int(p.manpower * frac)
            if n > 0:
                sources.append([p.id, n])
    total = sum(n for _, n in sources)
    if total < cfg["min_army"]:
        return
    busy = {pol.armies[a].commander for a in pol.active_armies}
    cmd = mind.choose_commander(k, titles[0], list(k.capable_commanders(titles[0])), busy)
    cap = world.realms[ps.titles[titles[0]].realm or 0].capital
    muster = cap if world.provinces[cap].occupier is None else sources[0][0]
    aid = len(pol.armies)
    a_actors: list[ActorRef] = [
        ActorRef(kind="army", id=aid, role="army"),
        ActorRef(kind="war", id=wid, role="war"),
    ]
    if ps.titles[titles[0]].realm is not None:
        a_actors.append(ActorRef(kind="realm", id=ps.titles[titles[0]].realm, role="realm"))
    if cmd is not None:
        a_actors.extend(ops.char_actors(ps, cmd, "commander", "commander_house"))
    if lead != cmd:
        a_actors.append(ActorRef(kind="character", id=lead, role="owner"))
    ctx.emit(
        "army.raised",
        actors=a_actors,
        place=EntityRef(kind="province", id=muster),
        details={
            "army": aid, "war": wid, "party": titles[0], "owner": lead,
            "commander": cmd, "strength": total, "sources": sources, "muster": muster,
        },
        caused_by=[declared.id] if declared is not None and ctx.turn == w.started_turn
        else [],
        summary_params={"strength": total},
    )  # fmt: skip


def unpaid(ctx: TurnContext) -> None:
    if ctx.date.month not in QUARTER_MONTHS:
        return
    world = ctx.world
    ps, pol = world.people, world.politics
    cfg = rules.tuning()["war"]
    for aid in list(pol.active_armies):
        a = pol.armies[aid]
        payer = ps.titles[a.party].holder
        if payer is None or ps.characters[payer].gold >= 0:
            continue
        lost = max(1, int(a.strength * cfg["unpaid_loss"]))
        lost = min(lost, a.strength)
        ev = ctx.emit(
            "army.deserted",
            actors=_army_actors(world, a),
            place=EntityRef(kind="province", id=a.position(ctx.turn)),
            details={
                "army": aid,
                "lost": lost,
                "strength_left": a.strength - lost,
                "reason": "unpaid",
            },
            summary_params={"lost": lost},
        )
        if a.strength < cfg["min_army"] // 2:
            _disband(ctx, a, "unpaid", [ev])


def arrivals(ctx: TurnContext) -> None:
    pol = ctx.world.politics
    for aid in list(pol.active_armies):
        a = pol.armies[aid]
        if a.route and a.route[-1][1] <= ctx.turn:
            pid = a.route[-1][0]
            ctx.emit(
                "army.arrived",
                actors=_army_actors(ctx.world, a),
                place=EntityRef(kind="province", id=pid),
                details={"army": aid, "province": pid},
            )


def _steel(world, cid: int | None) -> int:  # type: ignore[no-untyped-def]
    return 8 if cid is None else world.people.characters[cid].aptitudes[1]


def _retreat(world, pid: int, side_titles: list[int], enemy_realms: set[int | None]) -> int | None:  # type: ignore[no-untyped-def]
    realms = {world.people.titles[t].realm for t in side_titles}
    nbrs = sorted(world.provinces[pid].neighbours)
    for n in nbrs:
        if world.provinces[n].owner in realms:
            return n
    for n in nbrs:
        if world.provinces[n].owner not in enemy_realms:
            return n
    return nbrs[0] if nbrs else None


def battles(ctx: TurnContext) -> None:
    world = ctx.world
    pol = world.politics
    turn = ctx.turn
    where: dict[int, list[Army]] = {}
    for aid in pol.active_armies:
        a = pol.armies[aid]
        where.setdefault(a.position(turn), []).append(a)
    for pid in sorted(where):
        group = where[pid]
        if len(group) < 2:
            continue
        for wid in sorted({a.war for a in group}):
            w = pol.wars[wid]
            sides: list[list[Army]] = [[], []]
            for a in group:
                if a.war == wid and a.ended_turn is None:
                    sides[rules.side_of_army(w, a)].append(a)
            if not sides[0] or not sides[1]:
                continue
            best = [max(s, key=lambda a: (a.strength, -a.id)) for s in sides]
            mover = [bool(b.route) for b in best]
            if mover[0] == mover[1]:
                att_side = 0 if best[0].id < best[1].id else 1
            else:
                att_side = 0 if mover[0] else 1
            att, dfn = best[att_side], best[1 - att_side]
            _fight(ctx, w, att, dfn, pid)


def _fight(ctx: TurnContext, w, att: Army, dfn: Army, pid: int) -> None:  # type: ignore[no-untyped-def]
    world = ctx.world
    ps = world.people
    p = world.provinces[pid]
    rng = ctx.rng
    z = rng.normal(0.0, 1.0, 2)
    r = rng.random(4)
    luck = [
        round(math.exp(LUCK_SIGMA * float(z[0])), 3),
        round(math.exp(LUCK_SIGMA * float(z[1])), 3),
    ]
    terrain = TERRAIN_DEFENCE.get(p.terrain, 0.0)
    fort = 0.0
    dside = rules.side_of_army(w, dfn)
    if rules.province_side(world, w, pid) == dside:
        fort = 0.15 * rules.fort_level(p)
    eff_a = att.strength * att.morale * (1 + 0.02 * (_steel(world, att.commander) - 8)) * luck[0]
    eff_d = (
        dfn.strength * dfn.morale * (1 + 0.02 * (_steel(world, dfn.commander) - 8))
        * (1 + terrain + fort) * luck[1]
    )  # fmt: skip
    att_wins = eff_a >= eff_d
    won, lost = (att, dfn) if att_wins else (dfn, att)
    e_w, e_l = (eff_a, eff_d) if att_wins else (eff_d, eff_a)
    q = min(1.0, e_l / max(1e-9, e_w))
    f_w = 0.04 + 0.14 * q
    f_l = min(0.7, 0.12 + 0.35 * (1 - q))
    loss_w = min(won.strength, max(1, int(won.strength * f_w)))
    loss_l = min(lost.strength, max(1, int(lost.strength * f_l)))
    losses = [loss_w, loss_l] if att_wins else [loss_l, loss_w]
    lost_titles = (w.attackers, w.defenders)[rules.side_of_army(w, lost)]
    won_titles = (w.attackers, w.defenders)[rules.side_of_army(w, won)]
    enemy_realms = {ps.titles[t].realm for t in won_titles}
    retreat = _retreat(world, pid, lost_titles, enemy_realms)
    if retreat is None:
        retreat = pid
    fates: list[list] = []  # type: ignore[type-arg]
    cmd_l, cmd_w = lost.commander, won.commander
    if cmd_l is not None and ps.characters[cmd_l].living:
        fates.append(
            [cmd_l, "killed" if r[0] < 0.08 else "captured" if r[0] < 0.22 else "unharmed"]
        )
    if cmd_w is not None and ps.characters[cmd_w].living:
        fates.append([cmd_w, "killed" if r[1] < 0.02 else "unharmed"])
    ev = ctx.emit(
        "battle.fought",
        actors=[
            ActorRef(kind="army", id=att.id, role="attacker_army"),
            ActorRef(kind="army", id=dfn.id, role="defender_army"),
            ActorRef(kind="war", id=w.id, role="war"),
            *(
                ActorRef(kind="realm", id=ps.titles[a.party].realm, role=role)
                for a, role in ((att, "attacker_realm"), (dfn, "defender_realm"))
                if ps.titles[a.party].realm is not None
            ),
            *(
                ref
                for a, role in ((att, "attacker_commander"), (dfn, "defender_commander"))
                if a.commander is not None
                for ref in ops.char_actors(ps, a.commander, role, role + "_house")
            ),
        ],
        place=EntityRef(kind="province", id=pid),
        details={
            "war": w.id, "attacker_army": att.id, "defender_army": dfn.id, "province": pid,
            "strengths_before": [att.strength, dfn.strength], "losses": losses,
            "winner": won.id, "retreat_to": retreat, "terrain_mod": round(terrain + fort, 3),
            "luck": luck, "fates": fates,
        },
        summary_params={
            "losses_attacker": losses[0],
            "losses_defender": losses[1],
            "winner": {"kind": "army", "id": won.id},
        },
    )  # fmt: skip
    for cid, fate in fates:
        if fate == "killed":
            emit_death(ctx, cid, "battle", [ev])
        elif (
            fate == "captured"
            and cmd_w is not None
            and cmd_w != cid
            and ps.characters[cmd_w].living
            and ps.characters[cid].living
            and ps.characters[cid].captor is None
        ):
            ctx.emit(
                "prisoner.taken",
                actors=[
                    *ops.char_actors(ps, cid, "prisoner", "house"),
                    *ops.char_actors(ps, cmd_w, "captor", "captor_house"),
                    ActorRef(kind="war", id=w.id, role="war"),
                ],
                place=EntityRef(kind="province", id=pid),
                details={
                    "prisoner": cid,
                    "captor": cmd_w,
                    "war": w.id,
                    "reason": "battle",
                    "captor_side": rules.side_of_army(w, won),
                },
                caused_by=[ev],
                summary_params={"reason": "battle"},
            )
    for a in (att, dfn):
        if a.strength < 30 or a.strength < 0.2 * a.initial:
            _disband(ctx, a, "destroyed", [ev])


def sieges(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    cfg = rules.tuning()["war"]
    turn = ctx.turn
    for aid in list(pol.active_armies):
        a = pol.armies[aid]
        if a.ended_turn is not None or a.route:
            continue
        w = pol.wars[a.war]
        side = rules.side_of_army(w, a)
        pid = a.location
        p = world.provinces[pid]
        mine = {ps.titles[t].realm for t in (w.attackers, w.defenders)[side]}
        enemy_here = any(
            pol.armies[o].war == a.war and pol.armies[o].position(turn) == pid
            and rules.side_of_army(w, pol.armies[o]) != side
            for o in pol.active_armies
        )  # fmt: skip
        hostile = rules.province_side(world, w, pid) == 1 - side and p.occupier not in mine
        if a.siege_province is not None:
            if not hostile:
                ctx.emit(
                    "siege.lifted",
                    actors=_army_actors(world, a),
                    place=EntityRef(kind="province", id=pid),
                    details={"army": aid, "province": pid, "reason": "no_longer_hostile"},
                )
            elif a.siege_ends is not None and a.siege_ends <= turn and not enemy_here:
                ev = ctx.emit(
                    "siege.fell",
                    actors=[
                        *_army_actors(world, a),
                        *(
                            []
                            if p.owner is None
                            else [ActorRef(kind="realm", id=p.owner, role="defender_realm")]
                        ),
                    ],
                    place=EntityRef(kind="province", id=pid),
                    details={"army": aid, "province": pid, "war": a.war},
                    summary_params={},
                )
                del ev
        elif hostile and not enemy_here:
            fort = rules.fort_level(p)
            garrison = int(p.manpower * 0.5) + 20
            ratio = min(2.0, max(0.5, (garrison + 100) / (a.strength + 50)))
            months = max(1, round(cfg["siege_base_months"] * (1 + fort) * ratio))
            ctx.emit(
                "siege.began",
                actors=[
                    *_army_actors(world, a),
                    *(
                        []
                        if p.owner is None
                        else [ActorRef(kind="realm", id=p.owner, role="defender_realm")]
                    ),
                ],
                place=EntityRef(kind="province", id=pid),
                details={
                    "army": aid,
                    "province": pid,
                    "ends_turn": turn + months,
                    "fort": fort,
                    "garrison": garrison,
                },
                summary_params={"fort": fort, "months": months},
            )


def orders(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    turn = ctx.turn
    for aid in list(pol.active_armies):
        a = pol.armies[aid]
        if a.ended_turn is not None or a.route or a.siege_province is not None:
            continue
        w = pol.wars[a.war]
        lead = ps.titles[a.party].holder
        k = ctx.knowledge(lead)
        cmd = a.commander
        if cmd is None or not ps.characters[cmd].living or ps.characters[cmd].captor is not None:
            busy = {pol.armies[o].commander for o in pol.active_armies if o != aid}
            new = mind.choose_commander(k, a.party, list(k.capable_commanders(a.party)), busy)
            if new is not None:
                ctx.emit(
                    "army.commander_named",
                    actors=[
                        *_army_actors(world, a),
                        *ops.char_actors(ps, new, "new_commander", "new_commander_house"),
                    ],
                    place=EntityRef(kind="province", id=a.location),
                    details={"army": aid, "commander": new, "reason": "replacement"},
                )
                cmd = new
        target = mind.choose_orders(k, aid)
        if target is None or target == a.location:
            continue
        path = rules.route(world, a.location, target, turn)
        if not path:
            continue
        enemy_at = any(
            pol.armies[o].war == a.war
            and pol.armies[o].position(turn) == target
            and rules.side_of_army(w, pol.armies[o]) != rules.side_of_army(w, a)
            for o in pol.active_armies
        )
        ctx.emit(
            "army.marched",
            actors=_army_actors(world, a),
            place=EntityRef(kind="province", id=a.location),
            details={"army": aid, "route": path, "purpose": "intercept" if enemy_at else "attack"},
            summary_params={"purpose": "intercept" if enemy_at else "attack"},
        )


def run(ctx: TurnContext) -> None:
    pol = ctx.world.politics
    for aid in list(pol.active_armies):
        a = pol.armies[aid]
        if pol.wars[a.war].ended_turn is not None:
            _disband(ctx, a, "peace")
    if not pol.active_wars:
        return
    raise_armies(ctx)
    unpaid(ctx)
    arrivals(ctx)
    battles(ctx)
    sieges(ctx)
    orders(ctx)
