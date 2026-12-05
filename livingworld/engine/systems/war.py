"""War (Step 3b): who attacks whom, and when wars end. Armies and battles are the military
system's; this one decides (``livingworld.minds.war``) and emits the declaration, the peace and
its terms: conquered holds, tribute, prisoners.

A realm's side in a war is every Crown its ruler holds (one polity). Peace terms are limited so
no single war swallows a realm: at most ``peace_cap_share`` of the loser's provinces change hands.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people.succession import DISPOSSESSED_HALF_LIFE, DISPOSSESSED_VALUE
from livingworld.engine.politics import rules
from livingworld.engine.politics.state import War
from livingworld.minds import war as mind

NAME = "war"


def _leader(world, titles: list[int]) -> int | None:  # type: ignore[no-untyped-def]
    for t in titles:
        h = world.people.titles[t].holder
        if h is not None:
            return h
    return None


def _war_actors(world, w_id: int, attackers, defenders) -> list[ActorRef]:  # type: ignore[no-untyped-def]
    ps = world.people
    actors = [ActorRef(kind="war", id=w_id, role="war")]
    for role, titles in (("attacker", attackers), ("defender", defenders)):
        actors.append(ActorRef(kind="title", id=titles[0], role=role))
        realm = ps.titles[titles[0]].realm
        if realm is not None:
            actors.append(ActorRef(kind="realm", id=realm, role=f"{role}_realm"))
        lead = _leader(world, list(titles))
        if lead is not None:
            actors.append(ActorRef(kind="character", id=lead, role=f"{role}_leader"))
            actors.extend(ops.house_actor(ps.characters[lead].house, f"{role}_house"))
    return actors


def war_name(world, goal: list[int]) -> str:  # type: ignore[no-untyped-def]
    base = world.provinces[goal[0]].name if goal else "the Border"
    n = sum(1 for w in world.politics.wars if w.name.endswith(f"War of {base}"))
    prefix = ("", "Second ", "Third ", "Fourth ")[min(n, 3)]
    return f"{prefix}War of {base}"


def _opportunism_goal(world, attackers: list[int], target: int) -> list[int]:  # type: ignore[no-untyped-def]
    mine = {world.people.titles[t].realm for t in attackers}
    theirs = world.people.titles[target].realm
    out = []
    for p in world.provinces:
        if p.owner == theirs and any(world.provinces[n].owner in mine for n in p.neighbours):
            out.append(p.id)
    out.sort(key=lambda h: (-world.provinces[h].development, h))
    return out[:3]


def declarations(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    cfg = rules.tuning()["war"]
    if len(pol.active_wars) >= cfg["max_active_wars"]:
        return
    crowns = [t for t in ps.titles if t.tier == 2]
    rolls = ctx.rng.random(len(crowns))
    for t, roll in zip(crowns, rolls, strict=True):
        if len(pol.active_wars) >= cfg["max_active_wars"]:
            break
        if (ctx.turn + t.id) % cfg["decision_period"] != 0 or t.holder is None:
            continue
        ruler = ps.characters[t.holder]
        polity = rules.crowns_of(world, t.holder)
        if polity[0] != t.id or not ruler.living or ruler.captor is not None:
            continue
        if ruler.regent is not None or ruler.age(ctx.turn) < 16:
            continue
        if any(pol.wars_of(c) for c in polity):
            continue
        k = ctx.knowledge(t.holder)
        last = k.last_war_end(t.id)
        if last is not None and ctx.turn - last < cfg["cooldown_years"] * 12:
            continue
        lo = k.last_opportunism(t.id)
        ok = lo is None or ctx.turn - lo >= cfg["opportunism_cooldown_years"] * 12
        intent = mind.choose_war(k, t.holder, t.id, act_roll=float(roll), opportunism_ok=ok)
        if intent is None:
            continue
        target_holder = ps.titles[intent.target].holder
        if target_holder is None:
            continue
        defenders = rules.crowns_of(world, target_holder)
        if any(pol.wars_of(c) for c in defenders) or set(defenders) & set(polity):
            continue
        goal = list(intent.goal) or _opportunism_goal(world, polity, intent.target)
        if not goal:
            continue
        kind = {"claim": "claim", "debt": "debt", "none": "opportunism"}[intent.pretext]
        broken = None
        if intent.target in pol.allies_of(t.id):
            for aid in pol.active_alliances:
                al = pol.alliances[aid]
                if {al.a, al.b} == {t.id, intent.target}:
                    broken = ctx.emit(
                        "alliance.broken",
                        actors=[
                            ActorRef(kind="alliance", id=aid, role="alliance"),
                            ActorRef(kind="title", id=t.id, role="breaker"),
                            ActorRef(kind="title", id=intent.target, role="victim"),
                            *ops.char_actors(ps, t.holder, "breaker_leader", "breaker_house"),
                            *ops.char_actors(ps, target_holder, "victim_leader", "victim_house"),
                        ],
                        details={"alliance": aid, "reason": "betrayal", "breaker": t.id},
                        summary_params={"reason": "betrayal"},
                    )
                    ctx.emit(
                        "opinion.formed",
                        actors=[
                            *ops.char_actors(ps, target_holder, "character", "house"),
                            ActorRef(kind="character", id=t.holder, role="target"),
                        ],
                        details={"character": target_holder, "target": t.holder, "value": -40,
                                 "reason": "betrayed", "half_life": 15.0},
                        caused_by=[broken],
                        summary_params={"reason": "betrayed", "value": -40},
                        summary_key="opinion.formed.betrayed",
                    )  # fmt: skip
                    break
        wid = len(pol.wars)
        name = war_name(world, goal)
        ev = ctx.emit(
            "war.declared",
            actors=_war_actors(world, wid, polity, defenders),
            place=EntityRef(kind="province", id=goal[0]),
            details={
                "war": wid, "name": name, "kind": kind, "pretext": intent.pretext,
                "attackers": polity, "defenders": defenders, "goal": goal,
                "why": list(intent.why), "score": intent.score,
            },
            caused_by=[] if broken is None else [broken],
            summary_params={"kind": kind, "pretext": intent.pretext, "name": name},
        )  # fmt: skip
        if kind == "opportunism":
            ctx.emit(
                "opinion.formed",
                actors=[
                    *ops.char_actors(ps, target_holder, "character", "house"),
                    ActorRef(kind="character", id=t.holder, role="target"),
                ],
                details={
                    "character": target_holder, "target": t.holder, "value": -30,
                    "reason": "aggression", "half_life": 10.0,
                },
                caused_by=[ev],
                summary_params={"reason": "aggression", "value": -30},
                summary_key="opinion.formed.aggression",
            )  # fmt: skip


def _conquer(
    ctx: TurnContext, w: War, pid: int, winner: int, cause: int, crown: int | None = None
) -> None:
    world = ctx.world
    ps = world.people
    t = ps.titles[pid]
    old = t.holder
    if old is None or old == winner:
        return
    prev_realm = world.provinces[pid].owner
    ev = ops.emit_title_passed(
        ctx, pid, winner, "conquest", [cause], extra={"province": pid, "war": w.id}
    )
    target = w.attackers[0] if crown is None else crown
    if t.liege != target:
        ops.emit_liege_changed(
            ctx, pid, target, [ev],
            extra={"from_realm": prev_realm, "to_realm": ps.titles[target].realm},
        )  # fmt: skip
    if ps.characters[old].living:
        ctx.emit(
            "claim.gained",
            actors=[
                ActorRef(kind="character", id=old, role="claimant"),
                ActorRef(kind="title", id=pid, role="title"),
                *ops.house_actor(ps.characters[old].house, "house"),
            ],
            place=EntityRef(kind="province", id=pid),
            details={"claimant": old, "title": pid, "reason": "conquered"},
            caused_by=[ev],
            summary_params={"reason": "conquered"},
        )
        ctx.emit(
            "opinion.formed",
            actors=[
                *ops.char_actors(ps, old, "character", "house"),
                ActorRef(kind="character", id=winner, role="target"),
            ],
            details={
                "character": old, "target": winner, "value": DISPOSSESSED_VALUE,
                "reason": "dispossessed", "half_life": DISPOSSESSED_HALF_LIFE,
            },
            caused_by=[ev],
            summary_params={"reason": "dispossessed", "value": DISPOSSESSED_VALUE},
            summary_key="opinion.formed.dispossessed",
        )  # fmt: skip


def resolve_peace(ctx: TurnContext, w: War, forced: bool) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    cfg = rules.tuning()["war"]
    atk_realms = {ps.titles[t].realm for t in w.attackers}
    def_realms = {ps.titles[t].realm for t in w.defenders}
    occupied_by_atk = [
        p.id for p in world.provinces if p.owner in def_realms and p.occupier in atk_realms
    ]
    occupied_by_def = [
        p.id for p in world.provinces if p.owner in atk_realms and p.occupier in def_realms
    ]
    if forced:
        outcome = "exhaustion"
    elif w.score >= 20 and occupied_by_atk:
        outcome = "attacker_victory"
    elif w.score <= -20:
        outcome = "defender_victory"
    else:
        outcome = "white_peace"
    if outcome == "defender_victory":
        win_titles, lose_titles, taken, loser_realms = (
            w.defenders, w.attackers, occupied_by_def, atk_realms,
        )  # fmt: skip
    else:
        win_titles, lose_titles, taken, loser_realms = (
            w.attackers, w.defenders, occupied_by_atk, def_realms,
        )  # fmt: skip
    crushed_revolt = w.kind == "independence" and outcome == "defender_victory"
    if crushed_revolt:
        taken = [p.id for p in world.provinces if p.owner in atk_realms]
    ceded: list[int] = []
    if crushed_revolt:
        ceded = sorted(taken)
    elif outcome in ("attacker_victory", "defender_victory"):
        total = sum(1 for p in world.provinces if p.owner in loser_realms)
        cap = max(1, int(cfg["peace_cap_share"] * total))
        order = sorted(
            taken,
            key=lambda h: (h not in w.goal, -world.provinces[h].development, h),
        )
        ceded = order[:cap]
    winner = _leader(world, win_titles)
    loser = _leader(world, lose_titles)
    tribute = 0
    payer = payee = None
    if (
        outcome in ("attacker_victory", "defender_victory")
        and winner is not None
        and loser is not None
    ):
        payer, payee = loser, winner
    if payer is not None and payer != payee:
        c = ps.characters[payer]
        tribute = min(max(0, c.gold), max(100, c.income))
    years = (ctx.turn - w.started_turn) // 12
    captors = {
        pol.armies[a.id].commander for a in pol.armies if a.war == w.id and a.commander is not None
    }
    captors |= {winner, loser}
    prisoners = [cid for cid in ps.living if ps.characters[cid].captor in captors]
    ended = ctx.emit(
        "war.ended",
        actors=_war_actors(world, w.id, w.attackers, w.defenders),
        details={
            "war": w.id, "outcome": outcome, "score": w.score, "years": years,
            "ceded": ceded, "tribute": tribute, "prisoners": prisoners,
        },
        summary_params={"outcome": outcome, "years": years},
    )  # fmt: skip
    if tribute > 0 and payer is not None and payee is not None and payer != payee:
        ctx.emit(
            "treasury.transferred",
            actors=[
                *ops.char_actors(ps, payer, "payer", "payer_house"),
                *ops.char_actors(ps, payee, "payee", "payee_house"),
                ActorRef(kind="war", id=w.id, role="war"),
            ],
            details={"from": payer, "to": payee, "amount": tribute, "reason": "tribute"},
            caused_by=[ended],
            summary_params={"amount": tribute, "reason": "tribute"},
        )
    if winner is not None:
        for pid in ceded:
            _conquer(ctx, w, pid, winner, ended, crown=win_titles[0])
        for d in lose_titles:
            realm = ps.titles[d].realm
            holder = ps.titles[d].holder
            if holder is None or holder == winner:
                continue
            if not any(p.owner == realm for p in world.provinces) and ceded:
                ev = ops.emit_title_passed(ctx, d, winner, "conquest", [ended], extra={"war": w.id})
                if ps.characters[holder].living:
                    ctx.emit(
                        "claim.gained",
                        actors=[
                            ActorRef(kind="character", id=holder, role="claimant"),
                            ActorRef(kind="title", id=d, role="title"),
                            *ops.house_actor(ps.characters[holder].house, "house"),
                        ],
                        details={"claimant": holder, "title": d, "reason": "conquered"},
                        caused_by=[ev],
                        summary_params={"reason": "conquered"},
                    )
    if crushed_revolt and winner is not None:
        for t in ps.titles:
            if t.tier == 1 and t.liege in w.attackers:
                ops.emit_liege_changed(ctx, t.id, win_titles[0], [ended])
    for p in world.provinces:
        if p.occupier in atk_realms | def_realms and p.owner in atk_realms | def_realms:
            ctx.emit(
                "province.liberated",
                actors=[
                    ActorRef(kind="war", id=w.id, role="war"),
                    *(
                        []
                        if p.owner is None
                        else [ActorRef(kind="realm", id=p.owner, role="realm")]
                    ),
                ],
                place=EntityRef(kind="province", id=p.id),
                details={"province": p.id, "war": w.id},
                caused_by=[ended],
            )
    for cid in prisoners:
        c = ps.characters[cid]
        ctx.emit(
            "prisoner.released",
            actors=[
                *ops.char_actors(ps, cid, "prisoner", "house"),
                ActorRef(kind="war", id=w.id, role="war"),
            ],
            details={"prisoner": cid, "captor": c.captor, "reason": "peace", "war": w.id},
            caused_by=[ended],
            summary_params={"reason": "peace"},
        )


def peace(ctx: TurnContext) -> None:
    world = ctx.world
    pol = world.politics
    cfg = rules.tuning()["war"]
    for wid in list(pol.active_wars):
        w = pol.wars[wid]
        months = ctx.turn - w.started_turn
        forced = months >= cfg["max_war_months"]
        if not forced and (months < cfg["min_war_months"] or (ctx.turn + wid) % 3 != 0):
            continue
        want = forced
        if not forced:
            for side, titles in enumerate((w.attackers, w.defenders)):
                lead = _leader(world, titles)
                k = ctx.knowledge(lead)
                if mind.wants_peace(k, lead, wid, side):
                    want = True
                    break
        if want:
            resolve_peace(ctx, w, forced)


def run(ctx: TurnContext) -> None:
    peace(ctx)
    declarations(ctx)
