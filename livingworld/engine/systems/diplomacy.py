"""Diplomacy (Step 3c): marriage alliances, calls to arms and the quarterly arranged marriages.

Runs after ``court`` so it sees this turn's ``character.married`` events, and after ``war`` so it
sees this turn's ``war.declared``. A war joined here gets the ally's army from ``military`` next
turn. Decisions come from ``minds.diplomacy`` through Knowledge; noise is drawn here.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.people.species import get_species
from livingworld.engine.politics import rules
from livingworld.minds import diplomacy as mind

NAME = "diplomacy"
ARRANGE_MONTHS = (2, 5, 8, 11)
DOWRY_SHARE = 0.15  # of the bride's father's gold, capped by his income
CANDIDATES = 12
ARRANGE_CHANCE = 0.35  # per Crown per quarter


def _crown_of(ctx: TurnContext, cid: int) -> int | None:
    return ctx.knowledge(cid).crown_of(cid)


def _ruler(ctx: TurnContext, crown: int) -> int | None:
    return ctx.world.people.titles[crown].holder


def _party_actors(ctx: TurnContext, crown_a: int, crown_b: int, ra: str, rb: str) -> list[ActorRef]:
    ps = ctx.world.people
    out = [
        ActorRef(kind="title", id=crown_a, role=ra),
        ActorRef(kind="title", id=crown_b, role=rb),
    ]
    for t, role in ((crown_a, ra), (crown_b, rb)):
        realm = ps.titles[t].realm
        if realm is not None:
            out.append(ActorRef(kind="realm", id=realm, role=f"{role}_realm"))
        holder = ps.titles[t].holder
        if holder is not None:
            out.extend(ops.char_actors(ps, holder, f"{role}_leader", f"{role}_house"))
    return out


def _dynastic(ps, cid: int, ruler: int) -> bool:  # type: ignore[no-untyped-def]
    """The ruler himself or his child (the house's heirs), not a distant cousin."""
    r = ps.characters[ruler]
    return cid == ruler or cid in r.children


def _link_ok(ctx: TurnContext, link: list[int]) -> bool:
    chars = ctx.world.people.characters
    a, b = chars[link[0]], chars[link[1]]
    return a.living and b.living and a.spouse == b.id and b.spouse == a.id


def _between(pol, a: int, b: int):  # type: ignore[no-untyped-def]
    for al in pol.active_alliances:
        x = pol.alliances[al]
        if {x.a, x.b} == {a, b}:
            return x
    return None


def from_marriages(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for ev in ctx.events_this_turn("character.married"):
        a, b = int(ev.details["character"]), int(ev.details["spouse"])
        if not (ps.characters[a].living and ps.characters[b].living):
            continue
        ca, cb = _crown_of(ctx, a), _crown_of(ctx, b)
        if ca is None or cb is None or ca == cb:
            continue
        ra, rb = _ruler(ctx, ca), _ruler(ctx, cb)
        if ra is None or rb is None or ra == rb:
            continue
        if not (_dynastic(ps, a, ra) or _dynastic(ps, b, rb)):
            continue  # a pact needs a marriage that touches a ruling house
        existing = _between(pol, ca, cb)
        if existing is not None:
            ctx.emit(
                "alliance.formed",
                actors=[
                    ActorRef(kind="alliance", id=existing.id, role="alliance"),
                    *_party_actors(ctx, ca, cb, "a", "b"),
                    ActorRef(kind="character", id=a, role="spouse_a"),
                    ActorRef(kind="character", id=b, role="spouse_b"),
                ],
                details={
                    "alliance": existing.id,
                    "a": existing.a,
                    "b": existing.b,
                    "kind": existing.kind,
                    "links": [[a, b]],
                    "marriage": ev.id,
                    "renewal": True,
                },
                caused_by=[ev.id],
                summary_params={"kind": existing.kind},
            )
            continue
        noise = float(ctx.rng.uniform(-1.0, 1.0))
        k = ctx.knowledge(ra)
        if not mind.wants_alliance(k, ra, rb, ca, cb, noise):
            continue
        if not mind.wants_alliance(ctx.knowledge(rb), rb, ra, cb, ca, noise):
            continue
        aid = len(pol.alliances)
        ctx.emit(
            "alliance.formed",
            actors=[
                ActorRef(kind="alliance", id=aid, role="alliance"),
                *_party_actors(ctx, ca, cb, "a", "b"),
                ActorRef(kind="character", id=a, role="spouse_a"),
                ActorRef(kind="character", id=b, role="spouse_b"),
            ],
            details={
                "alliance": aid,
                "a": ca,
                "b": cb,
                "kind": "marriage",
                "links": [[a, b]],
                "marriage": ev.id,
            },
            caused_by=[ev.id],
            summary_params={"kind": "marriage"},
        )


def upkeep(ctx: TurnContext) -> None:
    """End alliances whose marriages are gone, or whose parties went to war with each other."""
    world = ctx.world
    pol = world.politics
    for aid in list(pol.active_alliances):
        al = pol.alliances[aid]
        reason = None
        if not any(_link_ok(ctx, x) for x in al.links):
            reason = "death"
        else:
            for w in pol.wars_of(al.a):
                if w.side_of(al.b) is not None and w.side_of(al.b) != w.side_of(al.a):
                    reason = "war_between"
        if reason is None:
            continue
        ctx.emit(
            "alliance.ended",
            actors=[
                ActorRef(kind="alliance", id=aid, role="alliance"),
                *_party_actors(ctx, al.a, al.b, "a", "b"),
            ],
            details={"alliance": aid, "reason": reason},
            summary_params={"reason": reason},
            summary_key=f"alliance.ended.{reason}",
        )


def calls(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    for dec in list(ctx.events_this_turn("war.declared")):
        wid = int(dec.details["war"])
        w = pol.wars[wid]
        if w.ended_turn is not None:
            continue
        for side in (0, 1):
            caller = (w.attackers, w.defenders)[side][0]
            caller_ruler = _ruler(ctx, caller)
            if caller_ruler is None:
                continue
            for ally in pol.allies_of(caller):
                if w.side_of(ally) is not None:
                    continue
                ally_ruler = _ruler(ctx, ally)
                if ally_ruler is None or ally_ruler == caller_ruler:
                    continue
                al = _between(pol, caller, ally)
                actors = [
                    ActorRef(kind="war", id=wid, role="war"),
                    ActorRef(kind="alliance", id=al.id if al else 0, role="alliance"),
                    *_party_actors(ctx, caller, ally, "caller", "ally"),
                ]
                polity = [t for t in rules.crowns_of(world, ally_ruler)]
                other = (w.attackers, w.defenders)[1 - side]
                call = ctx.emit(
                    "war.call",
                    actors=actors,
                    details={"war": wid, "side": side, "caller": caller, "ally": ally},
                    caused_by=[dec.id],
                )
                reason = ""
                if any(pol.wars_of(t) for t in polity):
                    reason = "busy"
                elif any(o in pol.allies_of(ally) for o in other[:1]):
                    reason = "conflict"
                elif len((w.attackers, w.defenders)[side]) + len(polity) > 4:
                    reason = "crowded"
                else:
                    noise = float(ctx.rng.uniform(-1.0, 1.0))
                    joins, reason = mind.choose_call_answer(
                        ctx.knowledge(ally_ruler), ally_ruler, caller_ruler, noise
                    )
                    if joins:
                        reason = ""
                if not reason:
                    ctx.emit(
                        "war.joined",
                        actors=actors,
                        details={
                            "war": wid,
                            "side": side,
                            "titles": polity,
                            "caller": caller,
                            "ally": ally,
                        },
                        caused_by=[call],
                    )
                    continue
                refused = ctx.emit(
                    "war.call_refused",
                    actors=actors,
                    details={
                        "war": wid,
                        "side": side,
                        "caller": caller,
                        "ally": ally,
                        "reason": reason,
                    },
                    caused_by=[call],
                    summary_params={"reason": reason},
                )
                if reason in ("unwilling", "poor"):
                    ctx.emit(
                        "opinion.formed",
                        actors=[
                            *ops.char_actors(ps, caller_ruler, "character", "house"),
                            ActorRef(kind="character", id=ally_ruler, role="target"),
                        ],
                        details={
                            "character": caller_ruler,
                            "target": ally_ruler,
                            "value": -12,
                            "reason": "refused_call",
                            "half_life": 8.0,
                        },
                        caused_by=[refused],
                        summary_params={"reason": "refused_call", "value": -12},
                        summary_key="opinion.formed.refused_call",
                    )


def arrange(ctx: TurnContext) -> None:
    """Rulers with an unmarried adult child or sibling look for a spouse in a neighbouring
    Crown, to bind the realms."""
    world = ctx.world
    ps, pol = world.people, world.politics
    crowns = [t for t in ps.titles if t.tier == 2 and t.holder is not None]
    rolls = ctx.rng.random(len(crowns))
    for t, roll in zip(crowns, rolls, strict=True):
        if roll > ARRANGE_CHANCE:
            continue
        ruler = t.holder
        if ruler is None or rules.crowns_of(world, ruler)[0] != t.id:
            continue
        if len(pol.allies_of(t.id)) >= mind.MAX_ALLIES:
            continue
        seekers = [
            c
            for c in [*ps.characters[ruler].children, ruler]
            if ps.characters[c].living
            and ps.characters[c].spouse is None
            and ps.characters[c].age(ctx.turn) >= get_species(ps.characters[c].species).maturity_age
        ]
        if not seekers:
            continue
        seeker = seekers[int(ctx.rng.integers(0, len(seekers)))]
        k = ctx.knowledge(ruler)
        offers: list[tuple[int, int | None]] = []
        for nt in k.neighbour_titles(t.id):
            if nt in pol.allies_of(t.id) or k.wars_of(nt):
                continue
            nr = ps.titles[nt].holder
            if nr is None or nr == ruler:
                continue
            for c in [*ps.characters[nr].children, nr]:
                ch = ps.characters[c]
                if ch.living and ch.spouse is None and len(offers) < CANDIDATES:
                    offers.append((c, nr))
        choice = mind.choose_arranged_partner(k, seeker, offers)
        if choice is None:
            continue
        other = next(r for c, r in offers if c == choice)
        groom, bride = (seeker, choice) if ps.characters[seeker].sex == "male" else (choice, seeker)
        payer = ps.characters[bride].father
        payer = payer if payer is not None and ps.characters[payer].living else other
        dowry = 0
        if payer is not None and ps.characters[payer].gold > 0:
            dowry = int(
                min(ps.characters[payer].gold * DOWRY_SHARE, max(100, ps.characters[payer].income))
            )
        payee = groom if groom != payer else bride
        purpose = "alliance"
        arr = ctx.emit(
            "marriage.arranged",
            actors=[
                *ops.char_actors(ps, groom, "groom", "groom_house"),
                *ops.char_actors(ps, bride, "bride", "bride_house"),
                ActorRef(kind="title", id=t.id, role="realm_a"),
                *(
                    [ActorRef(kind="title", id=oc, role="realm_b")]
                    if (oc := k.crown_of(other)) is not None
                    else []
                ),
            ],
            details={
                "groom": groom,
                "bride": bride,
                "dowry": dowry,
                "purpose": purpose,
                "ruler_a": ruler,
                "ruler_b": other,
            },
            summary_params={"purpose": purpose, "dowry": dowry},
            summary_key=f"marriage.arranged.{purpose}",
        )
        if dowry > 0 and payer is not None and payer != payee:
            ctx.emit(
                "treasury.transferred",
                actors=[
                    *ops.char_actors(ps, payer, "payer", "payer_house"),
                    *ops.char_actors(ps, payee, "payee", "payee_house"),
                ],
                details={"from": payer, "to": payee, "amount": dowry, "reason": "dowry"},
                caused_by=[arr],
                summary_params={"amount": dowry, "reason": "dowry"},
            )
        ops.emit_married(ctx, groom, bride, [arr])


BETRAYAL_MONTH = 9
BETRAYAL_CHANCE = 0.12  # per year, of an ambitious ruler who sees a weak ally


def betrayals(ctx: TurnContext) -> None:
    """Yearly: an ambitious ruler may drop a pact with an ally that has grown weak (a betrayal
    without a war: the victim learns who his friends are). One roll per pact."""
    if ctx.date.month != BETRAYAL_MONTH:
        return
    world = ctx.world
    ps, pol = world.people, world.politics
    for aid in list(pol.active_alliances):
        al = pol.alliances[aid]
        roll = float(ctx.rng.random())
        order = [(al.a, al.b), (al.b, al.a)]
        if (ctx.turn // 12 + aid) % 2:
            order.reverse()
        for breaker, victim in order:
            ruler, other = _ruler(ctx, breaker), _ruler(ctx, victim)
            if ruler is None or other is None or ruler == other:
                continue
            k = ctx.knowledge(ruler)
            ratio = max(1, k.strength(breaker)) / max(1, k.strength(victim))
            if ratio < 1.4 or roll >= BETRAYAL_CHANCE:
                continue
            if _dynastic(ps, other, ruler) or any(
                ruler in link or other in link for link in al.links
            ):
                continue  # his own kin are not betrayed
            if not mind.consider_betrayal(k, ruler, other, ratio):
                continue
            broken = ctx.emit(
                "alliance.broken",
                actors=[
                    ActorRef(kind="alliance", id=aid, role="alliance"),
                    ActorRef(kind="title", id=breaker, role="breaker"),
                    ActorRef(kind="title", id=victim, role="victim"),
                    *ops.char_actors(ps, ruler, "breaker_leader", "breaker_house"),
                    *ops.char_actors(ps, other, "victim_leader", "victim_house"),
                ],
                details={"alliance": aid, "reason": "betrayal", "breaker": breaker},
                summary_params={"reason": "betrayal"},
            )
            ctx.emit(
                "opinion.formed",
                actors=[
                    *ops.char_actors(ps, other, "character", "house"),
                    ActorRef(kind="character", id=ruler, role="target"),
                ],
                details={"character": other, "target": ruler, "value": -40,
                         "reason": "betrayed", "half_life": 15.0},
                caused_by=[broken],
                summary_params={"reason": "betrayed", "value": -40},
                summary_key="opinion.formed.betrayed",
            )  # fmt: skip
            break


def run(ctx: TurnContext) -> None:
    upkeep(ctx)
    if ctx.date.month in ARRANGE_MONTHS:
        arrange(ctx)
    from_marriages(ctx)
    betrayals(ctx)
    calls(ctx)
