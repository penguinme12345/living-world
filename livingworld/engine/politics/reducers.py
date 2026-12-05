"""Reducers for the Step 3a/3b event types: the only code that changes gold, loans, buildings,
wars, armies and occupations. Like every reducer they read only the record and the world, validate
everything before mutating, and never draw RNG.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from livingworld.contracts import EventRecord
from livingworld.engine.politics.rules import BUILDINGS, MAX_BUILDINGS, side_of_army
from livingworld.engine.politics.state import Army, Loan, War
from livingworld.engine.reducers import ReducerError, _field

if TYPE_CHECKING:
    from livingworld.engine.state import World


def _err(record: EventRecord, msg: str) -> ReducerError:
    return ReducerError(f"event {record.id} ({record.type}): {msg}")


def _char(world: World, record: EventRecord, cid: Any):  # type: ignore[no-untyped-def]
    ps = world.people
    if type(cid) is not int or not 0 <= cid < len(ps.characters):
        raise _err(record, f"no character {cid!r}")
    return ps.characters[cid]


def _province(world: World, record: EventRecord, pid: Any):  # type: ignore[no-untyped-def]
    if type(pid) is not int or not 0 <= pid < len(world.provinces):
        raise _err(record, f"no province {pid!r}")
    return world.provinces[pid]


def _war(world: World, record: EventRecord, wid: Any, *, active: bool = True) -> War:
    wars = world.politics.wars
    if type(wid) is not int or not 0 <= wid < len(wars):
        raise _err(record, f"no war {wid!r}")
    if active and wars[wid].ended_turn is not None:
        raise _err(record, f"war {wid} has ended")
    return wars[wid]


def _army(world: World, record: EventRecord, aid: Any, *, active: bool = True) -> Army:
    armies = world.politics.armies
    if type(aid) is not int or not 0 <= aid < len(armies):
        raise _err(record, f"no army {aid!r}")
    if active and armies[aid].ended_turn is not None:
        raise _err(record, f"army {aid} is disbanded")
    return armies[aid]


def _clamp(score: int) -> int:
    return max(-100, min(100, score))


# ---- economy (3a) ----------------------------------------------------------------------------


def treasury_settled(world: World, record: EventRecord) -> None:
    rows = _field(record, "deltas", list)
    seen: set[int] = set()
    plan = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 8 or not all(type(x) is int for x in row):
            raise _err(record, "each delta is eight ints")
        c = _char(world, record, row[0])
        if row[0] in seen:
            raise _err(record, f"character {row[0]} settled twice")
        seen.add(row[0])
        net = sum(row[1:7])
        if c.gold + net != row[7]:
            raise _err(record, f"character {c.id} balance {c.gold}+{net} != {row[7]}")
        plan.append((c, row))
    for c, row in plan:
        c.gold = row[7]
        c.income = max(0, (row[1] + row[2]) * 4)


def building_built(world: World, record: EventRecord) -> None:
    p = _province(world, record, _field(record, "province", int))
    kind = _field(record, "building", str)
    cost = _field(record, "cost", int)
    builder = _char(world, record, _field(record, "builder", int))
    if kind not in BUILDINGS or kind in p.buildings or len(p.buildings) >= MAX_BUILDINGS:
        raise _err(record, f"cannot build {kind!r} in province {p.id}")
    if cost < 0:
        raise _err(record, "negative cost")
    builder.gold -= cost
    p.buildings.append(kind)


def loan_made(world: World, record: EventRecord) -> None:
    ps = world.politics
    lid = _field(record, "loan", int)
    if lid != len(ps.loans):
        raise _err(record, f"loan ids must be contiguous; expected {len(ps.loans)}")
    lender = _char(world, record, _field(record, "lender", int))
    borrower = _char(world, record, _field(record, "borrower", int))
    amount = _field(record, "principal", int)
    if lender.id == borrower.id or amount <= 0:
        raise _err(record, "bad loan")
    lender.gold -= amount
    borrower.gold += amount
    ps.loans.append(Loan(lid, lender.id, borrower.id, amount, _field(record, "rate_bp", int),
                         record.turn))  # fmt: skip
    ps.open_loans.append(lid)


def _close_loan(world: World, record: EventRecord, outcome: str) -> Loan:
    ps = world.politics
    lid = _field(record, "loan", int)
    if type(lid) is not int or not 0 <= lid < len(ps.loans):
        raise _err(record, f"no loan {lid!r}")
    ln = ps.loans[lid]
    if ln.closed_turn is not None:
        raise _err(record, f"loan {lid} already closed")
    ln.closed_turn, ln.outcome = record.turn, outcome
    ps.open_loans.remove(lid)
    return ln


def loan_repaid(world: World, record: EventRecord) -> None:
    lid = _field(record, "loan", int)
    if type(lid) is not int or not 0 <= lid < len(world.politics.loans):
        raise _err(record, f"no loan {lid!r}")
    ln = world.politics.loans[lid]
    if ln.closed_turn is not None:
        raise _err(record, f"loan {lid} already closed")
    _char(world, record, ln.borrower).gold -= ln.principal
    _char(world, record, ln.lender).gold += ln.principal
    _close_loan(world, record, "repaid")


def loan_defaulted(world: World, record: EventRecord) -> None:
    _close_loan(world, record, "defaulted")


def treasury_bankrupted(world: World, record: EventRecord) -> None:
    c = _char(world, record, _field(record, "character", int))
    if c.gold != _field(record, "gold", int) or c.gold >= 0:
        raise _err(record, "bankruptcy needs the recorded debt")
    c.gold = 0


def treasury_inherited(world: World, record: EventRecord) -> None:
    ps = world.politics
    src = _char(world, record, _field(record, "from", int))
    to_id = record.details.get("to")
    dst = None if to_id is None else _char(world, record, to_id)
    if src.gold != _field(record, "gold", int):
        raise _err(record, "gold does not match the estate")
    loans = _field(record, "loans", list)
    for lid in loans:
        if (
            type(lid) is not int
            or not 0 <= lid < len(ps.loans)
            or ps.loans[lid].closed_turn is not None
        ):
            raise _err(record, f"loan {lid!r} is not open")
    gold = src.gold
    src.gold = 0
    if dst is not None:
        dst.gold += gold
    for lid in loans:
        ln = ps.loans[lid]
        was_borrower = ln.borrower == src.id
        if dst is None or dst.id == (ln.lender if was_borrower else ln.borrower):
            ln.closed_turn = record.turn
            ln.outcome = "defaulted" if was_borrower else "forgiven"
            ps.open_loans.remove(lid)
        elif was_borrower:
            ln.borrower = dst.id
        else:
            ln.lender = dst.id


def treasury_transferred(world: World, record: EventRecord) -> None:
    a = _char(world, record, _field(record, "from", int))
    b = _char(world, record, _field(record, "to", int))
    amount = _field(record, "amount", int)
    if amount < 0 or a.id == b.id:
        raise _err(record, "bad transfer")
    a.gold -= amount
    b.gold += amount


# ---- war (3b) --------------------------------------------------------------------------------


def war_declared(world: World, record: EventRecord) -> None:
    ps = world.politics
    wid = _field(record, "war", int)
    if wid != len(ps.wars):
        raise _err(record, f"war ids must be contiguous; expected {len(ps.wars)}")
    titles = world.people.titles
    sides = []
    for key in ("attackers", "defenders"):
        side = _field(record, key, list)
        if not side:
            raise _err(record, f"{key} is empty")
        for t in side:
            if type(t) is not int or not 0 <= t < len(titles) or titles[t].tier != 2:
                raise _err(record, f"party {t!r} is not a Crown")
        sides.append([int(t) for t in side])
    if set(sides[0]) & set(sides[1]):
        raise _err(record, "a Crown cannot fight itself")
    for t in sides[0] + sides[1]:
        if ps.wars_of(t):
            raise _err(record, f"Crown {t} is already at war")
    goal = [_province(world, record, p).id for p in _field(record, "goal", list)]
    claimant = record.details.get("claimant")
    ps.wars.append(
        War(wid, _field(record, "name", str), _field(record, "kind", str),
            _field(record, "pretext", str), sides[0], sides[1], goal, record.turn,
            claimant if type(claimant) is int else None)
    )  # fmt: skip
    ps.active_wars.append(wid)


def war_ended(world: World, record: EventRecord) -> None:
    w = _war(world, record, _field(record, "war", int))
    outcome = _field(record, "outcome", str)
    if outcome not in ("attacker_victory", "defender_victory", "white_peace", "exhaustion"):
        raise _err(record, f"bad outcome {outcome!r}")
    w.ended_turn, w.outcome = record.turn, outcome
    w.score = _clamp(_field(record, "score", int))
    w.ceded = [int(p) for p in _field(record, "ceded", list)]
    w.tribute = _field(record, "tribute", int)
    world.politics.active_wars.remove(w.id)


def army_raised(world: World, record: EventRecord) -> None:
    ps = world.politics
    aid = _field(record, "army", int)
    if aid != len(ps.armies):
        raise _err(record, f"army ids must be contiguous; expected {len(ps.armies)}")
    w = _war(world, record, _field(record, "war", int))
    party = _field(record, "party", int)
    side = w.side_of(party)
    if side is None:
        raise _err(record, "party is not in the war")
    strength = _field(record, "strength", int)
    sources = _field(record, "sources", list)
    if strength <= 0 or sum(n for _, n in sources) != strength:
        raise _err(record, "levy sources must add up to the strength")
    for pid, n in sources:
        if _province(world, record, pid).manpower < n:
            raise _err(record, f"province {pid} lacks {n} men")
    owner = _char(world, record, _field(record, "owner", int)).id
    cmd = record.details.get("commander")
    if cmd is not None:
        _char(world, record, cmd)
    muster = _province(world, record, _field(record, "muster", int)).id
    for pid, n in sources:
        world.provinces[pid].manpower -= n
    w.raised[side] += strength
    ps.armies.append(
        Army(
            aid, w.id, party, owner, cmd, strength, strength, 1.0, muster, record.turn, home=muster
        )
    )
    ps.active_armies.append(aid)


def army_marched(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    route = _field(record, "route", list)
    if not route or a.siege_province is not None:
        raise _err(record, "bad march")
    last = -1
    for pid, arrive in route:
        _province(world, record, pid)
        if arrive <= last or arrive <= record.turn - 1:
            raise _err(record, "route times must increase")
        last = arrive
    a.route = [[int(p), int(t)] for p, t in route]
    a.purpose = _field(record, "purpose", str)


def army_arrived(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    pid = _province(world, record, _field(record, "province", int)).id
    if not a.route or a.route[-1][0] != pid:
        raise _err(record, "army has no such destination")
    a.location, a.route, a.purpose = pid, [], ""


def army_disbanded(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    left = _field(record, "strength_left", int)
    if left < 0 or left > a.strength:
        raise _err(record, "bad strength_left")
    if _field(record, "reason", str) in ("peace", "no_war") and left:
        world.provinces[a.home].manpower += left  # the men go home
    a.strength = left
    a.ended_turn = record.turn
    a.route, a.siege_province, a.siege_ends = [], None, None
    world.politics.active_armies.remove(a.id)


def army_deserted(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    lost = _field(record, "lost", int)
    if not 0 < lost <= a.strength or a.strength - lost != _field(record, "strength_left", int):
        raise _err(record, "bad desertion")
    a.strength -= lost
    w = world.politics.wars[a.war]
    side = side_of_army(w, a)
    w.losses[side] += lost


def army_commander_named(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    a.commander = _char(world, record, _field(record, "commander", int)).id


def battle_fought(world: World, record: EventRecord) -> None:
    ps = world.politics
    w = _war(world, record, _field(record, "war", int))
    aa = _army(world, record, _field(record, "attacker_army", int))
    da = _army(world, record, _field(record, "defender_army", int))
    pid = _province(world, record, _field(record, "province", int)).id
    losses = _field(record, "losses", list)
    before = _field(record, "strengths_before", list)
    winner = _field(record, "winner", int)
    if winner not in (aa.id, da.id) or aa.war != w.id or da.war != w.id:
        raise _err(record, "bad battle")
    if before != [aa.strength, da.strength] or any(
        not 0 <= x <= b for x, b in zip(losses, before, strict=True)
    ):
        raise _err(record, "battle strengths do not match the armies")
    retreat = _province(world, record, _field(record, "retreat_to", int)).id
    won, lost = (aa, da) if winner == aa.id else (da, aa)
    for army, loss in ((aa, losses[0]), (da, losses[1])):
        army.strength -= loss
        w.losses[side_of_army(w, army)] += loss
        army.route, army.purpose = [], ""
        army.siege_province = army.siege_ends = None
    lost.location = retreat
    lost.morale = round(lost.morale * 0.7, 3)
    won.location = pid
    won.morale = round(min(1.0, won.morale + 0.1), 3)
    w.battles += 1
    loser_loss = losses[1] if winner == aa.id else losses[0]
    loser_before = before[1] if winner == aa.id else before[0]
    swing = min(25, 5 + int(30 * loser_loss / max(1, loser_before)))
    w.score = _clamp(w.score + (swing if side_of_army(w, won) == 0 else -swing))
    p = world.provinces[pid]
    p.devastation = min(1.0, round(p.devastation + 0.1, 4))
    del ps


def siege_began(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    pid = _province(world, record, _field(record, "province", int)).id
    ends = _field(record, "ends_turn", int)
    if a.location != pid or a.route or ends <= record.turn:
        raise _err(record, "bad siege")
    a.siege_province, a.siege_ends = pid, ends


def siege_fell(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    pid = _province(world, record, _field(record, "province", int)).id
    if a.siege_province != pid:
        raise _err(record, "army is not besieging that province")
    w = world.politics.wars[a.war]
    realm = world.people.titles[a.party].realm
    p = world.provinces[pid]
    p.occupier = realm
    p.devastation = min(1.0, round(p.devastation + 0.15, 4))
    p.population = max(10, int(p.population * 0.97))
    a.siege_province = a.siege_ends = None
    gain = 10 + 3 * p.development
    owner = p.owner
    if owner is not None and world.realms[owner].capital == pid:
        gain += 15
    w.score = _clamp(w.score + (gain if side_of_army(w, a) == 0 else -gain))


def siege_lifted(world: World, record: EventRecord) -> None:
    a = _army(world, record, _field(record, "army", int))
    a.siege_province = a.siege_ends = None


def province_liberated(world: World, record: EventRecord) -> None:
    p = _province(world, record, _field(record, "province", int))
    if p.occupier is None:
        raise _err(record, "province is not occupied")
    p.occupier = None


def prisoner_taken(world: World, record: EventRecord) -> None:
    pr = _char(world, record, _field(record, "prisoner", int))
    cap = _char(world, record, _field(record, "captor", int))
    if pr.captor is not None or pr.id == cap.id:
        raise _err(record, "bad capture")
    pr.captor = cap.id
    wid = record.details.get("war")
    if type(wid) is int and 0 <= wid < len(world.politics.wars):
        w = world.politics.wars[wid]
        # a captive ruler tips the war a little toward the captor's side
        side = _field(record, "captor_side", int)
        w.score = _clamp(w.score + (5 if side == 0 else -5))


def prisoner_released(world: World, record: EventRecord) -> None:
    pr = _char(world, record, _field(record, "prisoner", int))
    if pr.captor is None:
        raise _err(record, "not a prisoner")
    pr.captor = None
