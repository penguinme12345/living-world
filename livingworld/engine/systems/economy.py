"""Economy (Step 3a): quarterly settlement of taxes, tribute, upkeep and interest; bankruptcy,
loans and building decisions; the yearly realm tally.

Hold holders collect the tax of the provinces they hold; each pays a share of what he took in to
the holder of his liege title (a March pays on what it received). Costs are a court upkeep, army
upkeep (the holder of the Crown that raised the army) and loan interest. Gold above a multiple of
income drains away (the estate backstop). Everything is one bookkeeping event per quarter,
``treasury.settled``, whose per-character deltas the reducer applies; decisions are made by
``livingworld.minds.economy`` through the Knowledge accessor.
"""

from __future__ import annotations

from livingworld.contracts import ActorRef, EntityRef
from livingworld.engine.events import TurnContext
from livingworld.engine.people import ops
from livingworld.engine.politics import rules
from livingworld.minds import economy as mind

NAME = "economy"
QUARTER_MONTHS = (3, 6, 9, 12)
BUILD_MONTHS = (6, 12)
RULER_RANK = 2  # March holders and Crown holders


def _rank(ps, cid: int) -> int:  # type: ignore[no-untyped-def]
    return ps.rank(ps.characters[cid])


def settle(ctx: TurnContext) -> int:
    world = ctx.world
    ps, pol = world.people, world.politics
    eco = rules.tuning()["economy"]
    tax: dict[int, int] = {}
    tribute: dict[int, int] = {}
    gross: dict[int, int] = {}
    for t in ps.titles:  # holds are the first P titles, ascending
        if t.tier != 0 or t.holder is None or t.province is None:
            continue
        amt = rules.province_tax(world.provinces[t.province]) // 4
        tax[t.holder] = tax.get(t.holder, 0) + amt
        gross[t.id] = amt
    rate = eco["tribute_rate"]
    for tier in (0, 1):
        for t in ps.titles:
            if t.tier != tier or t.holder is None or t.liege is None:
                continue
            g = gross.get(t.id, 0)
            lt = ps.titles[t.liege]
            if lt.holder is None or lt.holder == t.holder or g <= 0:
                continue
            pay = int(g * rate)
            tribute[t.holder] = tribute.get(t.holder, 0) - pay
            tribute[lt.holder] = tribute.get(lt.holder, 0) + pay
            gross[lt.id] = gross.get(lt.id, 0) + pay
    army: dict[int, int] = {}
    for aid in pol.active_armies:
        a = pol.armies[aid]
        payer = ps.titles[a.party].holder
        if payer is not None:
            cost = int(a.strength * eco["soldier_upkeep"] / 4)
            army[payer] = army.get(payer, 0) - cost
    interest: dict[int, int] = {}
    for lid in pol.open_loans:
        ln = pol.loans[lid]
        i = int(ln.principal * ln.rate_bp / 10000 / 4)
        interest[ln.borrower] = interest.get(ln.borrower, 0) - i
        interest[ln.lender] = interest.get(ln.lender, 0) + i
    ids = sorted(set(tax) | set(tribute) | set(army) | set(interest))
    # characters with a large hoard also drain, even with no flows this quarter
    rows = []
    for cid in ids:
        c = ps.characters[cid]
        if not c.living:
            continue
        t_, tr = tax.get(cid, 0), tribute.get(cid, 0)
        court = -int(eco["court_rate"] * max(0, t_ + tr))
        yearly = max(40, (t_ + tr) * 4, c.income)
        floor = eco["estate_floor_years"] * yearly
        estate = -int(eco["estate_drain"] * (c.gold - floor)) if c.gold > floor else 0
        ar, it = army.get(cid, 0), interest.get(cid, 0)
        row = [cid, t_, tr, ar, court, it, estate]
        if not any(row[1:]):
            continue
        rows.append([*row, c.gold + sum(row[1:])])
    if not rows:
        return 0
    quarter = ctx.date.year * 4 + (ctx.date.month - 1) // 3
    return ctx.emit(
        "treasury.settled",
        details={"quarter": quarter, "deltas": rows},
        summary_params={"quarter": quarter},
    )


def _char_actors(ps, cid: int, role: str, house_role: str) -> list[ActorRef]:  # type: ignore[no-untyped-def]
    return ops.char_actors(ps, cid, role, house_role)


def _realm_actor(world, cid: int) -> list[ActorRef]:  # type: ignore[no-untyped-def]
    ps = world.people
    out: list[ActorRef] = []
    for t in rules.crowns_of(world, cid)[:1]:
        realm = ps.titles[t].realm
        if realm is not None:
            out.append(ActorRef(kind="realm", id=realm, role="realm"))
    return out


def bankruptcies(ctx: TurnContext, settled: int) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    eco = rules.tuning()["economy"]
    for cid in ps.living:
        c = ps.characters[cid]
        if c.gold >= 0 or not c.titles:
            continue
        limit = eco["bankrupt_years"] * max(150, c.income)
        if -c.gold <= limit:
            continue
        cause = [settled] if settled else []
        for lid in list(pol.open_loans):
            ln = pol.loans[lid]
            if ln.borrower == cid:
                ctx.emit(
                    "loan.defaulted",
                    actors=[
                        ActorRef(kind="loan", id=lid, role="loan"),
                        *_char_actors(ps, ln.lender, "lender", "lender_house"),
                        *_char_actors(ps, cid, "borrower", "borrower_house"),
                    ],
                    details={"loan": lid, "amount": ln.principal},
                    caused_by=cause,
                    summary_params={"amount": ln.principal},
                )
        ev = ctx.emit(
            "treasury.bankrupted",
            actors=[*_char_actors(ps, cid, "ruler", "house"), *_realm_actor(world, cid)],
            place=ops.seat_place(world, c.house),
            details={"character": cid, "gold": c.gold, "income": c.income},
            caused_by=cause,
            summary_params={"debt": -c.gold},
        )
        prim = ps.primary_title(c)
        vassals = sorted(
            {t.holder for t in ps.titles if prim is not None and t.liege == prim.id
             and t.holder is not None and t.holder != cid}
        )[:8]  # fmt: skip
        for v in vassals:
            if not ps.characters[v].living:
                continue
            ctx.emit(
                "opinion.formed",
                actors=[
                    *_char_actors(ps, v, "character", "house"),
                    ActorRef(kind="character", id=cid, role="target"),
                ],
                details={
                    "character": v, "target": cid, "value": -15, "reason": "bankrupt",
                    "half_life": 8.0,
                },
                caused_by=[ev],
                summary_params={"reason": "bankrupt", "value": -15},
                summary_key="opinion.formed.bankrupt",
            )  # fmt: skip


def loans(ctx: TurnContext) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    eco = rules.tuning()["economy"]
    for lid in list(pol.open_loans):
        ln = pol.loans[lid]
        b = ps.characters[ln.borrower]
        if not b.living:
            continue
        if mind.wants_repay(ctx.knowledge(ln.borrower), ln.borrower, ln.principal):
            ctx.emit(
                "loan.repaid",
                actors=[
                    ActorRef(kind="loan", id=lid, role="loan"),
                    *_char_actors(ps, ln.lender, "lender", "lender_house"),
                    *_char_actors(ps, ln.borrower, "borrower", "borrower_house"),
                ],
                details={"loan": lid, "amount": ln.principal},
                summary_params={"amount": ln.principal},
            )
    borrowing = {pol.loans[i].borrower for i in pol.open_loans}
    rulers = [
        cid for cid in ps.living if ps.characters[cid].titles and _rank(ps, cid) >= RULER_RANK
    ]
    lenders = [
        cid for cid in rulers
        if ps.characters[cid].gold > 2 * max(150, ps.characters[cid].income)
    ]  # fmt: skip
    for cid in rulers:
        c = ps.characters[cid]
        at_war = any(pol.wars_of(t) for t in rules.crowns_of(world, cid))
        short = (
            c.gold < 0
            or (at_war and c.gold < eco["war_borrow_share"] * c.income)
            or c.gold < eco["thin_borrow_share"] * c.income
        )
        if not short or cid in borrowing or c.income <= 0 or c.captor is not None:
            continue
        if c.gold < 0 and -c.gold > eco["bankrupt_years"] * 0.6 * max(150, c.income):
            continue  # too deep for any lender
        k = ctx.knowledge(cid)
        pick = mind.choose_lender(k, cid, [x for x in lenders if x != cid][:12])
        if pick is None:
            continue
        principal = min(max(0, -c.gold) + c.income, ps.characters[pick].gold // 2)
        if principal < 50:
            continue
        lid = len(pol.loans)
        ctx.emit(
            "loan.made",
            actors=[
                ActorRef(kind="loan", id=lid, role="loan"),
                *_char_actors(ps, pick, "lender", "lender_house"),
                *_char_actors(ps, cid, "borrower", "borrower_house"),
            ],
            details={
                "loan": lid, "lender": pick, "borrower": cid, "principal": principal,
                "rate_bp": eco["loan_rate_bp"],
            },
            summary_params={"principal": principal},
        )  # fmt: skip


def build(ctx: TurnContext) -> None:
    world = ctx.world
    ps = world.people
    eco = rules.tuning()["economy"]
    costs = rules.BUILDINGS
    rolls = ctx.rng.random(len(ps.characters))
    for cid in ps.living:
        c = ps.characters[cid]
        if not c.titles or c.gold <= 0 or c.captor is not None or c.regent is not None:
            continue
        holds = sorted(t for t in c.titles if ps.titles[t].tier == 0)
        if not holds:
            continue
        reserve = eco["build_margin_years"] * max(150, c.income)
        options = []
        for pid in holds:
            p = world.provinces[pid]
            if len(p.buildings) >= rules.slots(p) or p.occupier is not None:
                continue
            for kind, spec in costs.items():
                if kind not in p.buildings and c.gold - spec["cost"] >= reserve:
                    options.append((pid, kind, spec["cost"]))
        if not options:
            continue
        pick = mind.choose_building(ctx.knowledge(cid), cid, options)
        if pick is None:
            continue
        pid, kind = pick
        ev = ctx.emit(
            "building.completed",
            actors=[*_char_actors(ps, cid, "holder", "house"), *_realm_actor_for(world, pid)],
            place=EntityRef(kind="province", id=pid),
            details={
                "province": pid,
                "building": kind,
                "cost": costs[kind]["cost"],
                "builder": cid,
            },
            summary_params={"building": kind},
        )
        p = world.provinces[pid]
        if costs[kind]["dev"] and p.development < 10 and rolls[cid] < 0.5:
            ctx.emit(
                "province.development_changed",
                actors=[]
                if p.owner is None
                else [ActorRef(kind="realm", id=p.owner, role="owner")],
                place=EntityRef(kind="province", id=pid),
                details={"from": p.development, "to": p.development + 1, "reason": "building"},
                caused_by=[ev],
                summary_params={
                    "from": p.development,
                    "to": p.development + 1,
                    "reason": "building",
                },
            )


def _realm_actor_for(world, pid: int) -> list[ActorRef]:  # type: ignore[no-untyped-def]
    owner = world.provinces[pid].owner
    return [] if owner is None else [ActorRef(kind="realm", id=owner, role="realm")]


def year_tally(ctx: TurnContext, settled: int) -> None:
    world = ctx.world
    ps, pol = world.people, world.politics
    rulers: list[list] = []  # type: ignore[type-arg]
    for cid in sorted({t.holder for t in ps.titles if t.tier == 2 and t.holder is not None}):
        crowns = rules.crowns_of(world, cid)
        realms = [ps.titles[t].realm for t in crowns]
        owned = [p for p in world.provinces if p.owner in realms]
        army = sum(
            pol.armies[a].strength for a in pol.active_armies if pol.armies[a].party in crowns
        )
        rulers.append([
            cid, realms, len(owned), sum(p.population for p in owned),
            ps.characters[cid].gold, ps.characters[cid].income,
            sum(p.manpower for p in owned), army,
        ])  # fmt: skip
    marches = [
        [t.holder, ps.characters[t.holder].gold, ps.characters[t.holder].income]
        for t in ps.titles
        if t.tier == 1 and t.holder is not None and ps.characters[t.holder].living
    ]
    ctx.emit(
        "realm.year_tallied",
        details={
            "year": ctx.date.year,
            "rulers": rulers,
            "marches": marches,
            "provinces": len(world.provinces),
        },
        caused_by=[settled] if settled else [],
        summary_params={"year": ctx.date.year},
    )


def run(ctx: TurnContext) -> None:
    month = ctx.date.month
    if month not in QUARTER_MONTHS:
        return
    settled = settle(ctx)
    bankruptcies(ctx, settled)
    loans(ctx)
    if month in BUILD_MONTHS:
        build(ctx)
    if month == 12:
        year_tally(ctx, settled)
