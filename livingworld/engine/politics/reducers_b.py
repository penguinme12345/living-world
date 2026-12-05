"""Reducers for the Step 3c/3d/3e event types: alliances, factions, crises, uprisings, schemes
and secrets. Like every reducer they read only the record and the world, validate everything
before mutating, and never draw RNG (every roll is recorded in the event that starts the thing).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from livingworld.contracts import EventRecord
from livingworld.engine.politics.reducers import _char, _err, _province, _war
from livingworld.engine.politics.state import (
    Alliance,
    Crisis,
    Faction,
    Scheme,
    Secret,
    Uprising,
)
from livingworld.engine.reducers import _field

if TYPE_CHECKING:
    from livingworld.engine.state import World

MAX_PARTIES_PER_SIDE = 4
MAX_KNOWN_BY = 12
ALLIANCE_END = ("death", "conflict", "war_between", "expired", "betrayal")
FACTION_END = (
    "independence", "usurped", "crushed", "conceded", "stale", "leader_died", "no_liege",
    "leader_crowned",
)  # fmt: skip


def _crown(world: World, record: EventRecord, tid: object) -> int:
    ts = world.people.titles
    if type(tid) is not int or not 0 <= tid < len(ts) or ts[tid].tier != 2:
        raise _err(record, f"{tid!r} is not a Crown")
    return tid


# ---- 3c alliances ----------------------------------------------------------------------------


def alliance_formed(world: World, record: EventRecord) -> None:
    ps = world.politics
    aid = _field(record, "alliance", int)
    if record.details.get("renewal") is True:
        # a new marriage binds an existing alliance again (one more link)
        link = _field(record, "links", list)
        if len(link) != 1 or len(link[0]) != 2:
            raise _err(record, "a renewal carries exactly one link")
        al = _alliance(world, record)
        _char(world, record, link[0][0])
        _char(world, record, link[0][1])
        al.links.append([int(link[0][0]), int(link[0][1])])
        return
    if aid != len(ps.alliances):
        raise _err(record, f"alliance ids must be contiguous; expected {len(ps.alliances)}")
    a = _crown(world, record, _field(record, "a", int))
    b = _crown(world, record, _field(record, "b", int))
    if a == b or b in ps.allies_of(a):
        raise _err(record, "bad alliance parties")
    for w in ps.wars_of(a):
        if w.side_of(b) is not None:
            raise _err(record, "parties are at war with each other")
    links = _field(record, "links", list)
    if not links or any(len(x) != 2 for x in links):
        raise _err(record, "an alliance needs at least one marriage link")
    for x in links:
        _char(world, record, x[0])
        _char(world, record, x[1])
    ps.alliances.append(
        Alliance(aid, a, b, _field(record, "kind", str), record.turn, [list(x) for x in links])
    )
    ps.active_alliances.append(aid)


def _alliance(world: World, record: EventRecord) -> Alliance:
    ps = world.politics
    aid = _field(record, "alliance", int)
    if type(aid) is not int or not 0 <= aid < len(ps.alliances):
        raise _err(record, f"no alliance {aid!r}")
    al = ps.alliances[aid]
    if al.ended_turn is not None:
        raise _err(record, f"alliance {aid} already ended")
    return al


def alliance_ended(world: World, record: EventRecord) -> None:
    al = _alliance(world, record)
    reason = _field(record, "reason", str)
    if reason not in ALLIANCE_END:
        raise _err(record, f"bad reason {reason!r}")
    al.ended_turn, al.end_reason = record.turn, reason
    world.politics.active_alliances.remove(al.id)


def war_joined(world: World, record: EventRecord) -> None:
    w = _war(world, record, _field(record, "war", int))
    side = _field(record, "side", int)
    titles = _field(record, "titles", list)
    if side not in (0, 1) or not titles:
        raise _err(record, "bad side")
    mine, other = (w.attackers, w.defenders) if side == 0 else (w.defenders, w.attackers)
    for t in titles:
        _crown(world, record, t)
        if t in mine or t in other:
            raise _err(record, f"Crown {t} is already in the war")
        if world.politics.wars_of(t):
            raise _err(record, f"Crown {t} is already at war")
    if len(mine) + len(titles) > MAX_PARTIES_PER_SIDE:
        raise _err(record, "too many parties on one side")
    mine.extend(int(t) for t in titles)


# ---- 3d instability --------------------------------------------------------------------------


def faction_formed(world: World, record: EventRecord) -> None:
    ps = world.politics
    fid = _field(record, "faction", int)
    if fid != len(ps.factions):
        raise _err(record, f"faction ids must be contiguous; expected {len(ps.factions)}")
    kind = _field(record, "kind", str)
    if kind not in ("independence", "claimant"):
        raise _err(record, f"bad kind {kind!r}")
    target = _field(record, "target", int)
    if type(target) is not int or not 0 <= target < len(world.people.titles):
        raise _err(record, "no such target title")
    leader = _char(world, record, _field(record, "leader", int)).id
    claimant = record.details.get("claimant")
    if claimant is not None:
        _char(world, record, claimant)
    due = record.details.get("due_turn")
    ps.factions.append(
        Faction(fid, kind, target, leader, [leader], claimant if type(claimant) is int else None,
                float(_field(record, "strength", (int, float))), record.turn,
                due_turn=due if type(due) is int else None,
                success=bool(record.details.get("success", False)))
    )  # fmt: skip
    ps.active_factions.append(fid)


def _faction(world: World, record: EventRecord) -> Faction:
    ps = world.politics
    fid = _field(record, "faction", int)
    if type(fid) is not int or not 0 <= fid < len(ps.factions):
        raise _err(record, f"no faction {fid!r}")
    f = ps.factions[fid]
    if f.ended_turn is not None:
        raise _err(record, f"faction {fid} has ended")
    return f


def faction_joined(world: World, record: EventRecord) -> None:
    f = _faction(world, record)
    m = _char(world, record, _field(record, "member", int)).id
    if m in f.members:
        raise _err(record, "already a member")
    f.members.append(m)
    f.strength = float(_field(record, "strength", (int, float)))


def faction_dissolved(world: World, record: EventRecord) -> None:
    f = _faction(world, record)
    reason = _field(record, "reason", str)
    if reason not in FACTION_END:
        raise _err(record, f"bad reason {reason!r}")
    f.ended_turn, f.outcome = record.turn, reason
    war = record.details.get("war")
    if type(war) is int:
        f.war = war
    world.politics.active_factions.remove(f.id)


def crisis_began(world: World, record: EventRecord) -> None:
    ps = world.politics
    cid = _field(record, "crisis", int)
    if cid != len(ps.crises):
        raise _err(record, f"crisis ids must be contiguous; expected {len(ps.crises)}")
    t = _field(record, "title", int)
    if type(t) is not int or not 0 <= t < len(world.people.titles):
        raise _err(record, "no such title")
    inc = _char(world, record, _field(record, "incumbent", int)).id
    cl = _char(world, record, _field(record, "claimant", int)).id
    fac = record.details.get("faction")
    ps.crises.append(
        Crisis(cid, t, inc, cl, _field(record, "reason", str), record.turn,
               fac if type(fac) is int else None)
    )  # fmt: skip
    ps.active_crises.append(cid)


def crisis_settled(world: World, record: EventRecord) -> None:
    ps = world.politics
    cid = _field(record, "crisis", int)
    if type(cid) is not int or not 0 <= cid < len(ps.crises) or ps.crises[cid].ended_turn:
        raise _err(record, "no open crisis")
    c = ps.crises[cid]
    if c.ended_turn is not None:
        raise _err(record, "crisis already settled")
    c.ended_turn, c.outcome = record.turn, _field(record, "outcome", str)
    ps.active_crises.remove(cid)


def uprising_began(world: World, record: EventRecord) -> None:
    ps = world.politics
    uid = _field(record, "uprising", int)
    if uid != len(ps.uprisings):
        raise _err(record, f"uprising ids must be contiguous; expected {len(ps.uprisings)}")
    pid = _province(world, record, _field(record, "province", int)).id
    if any(ps.uprisings[i].province == pid for i in ps.active_uprisings):
        raise _err(record, "province already in revolt")
    ps.uprisings.append(
        Uprising(uid, pid, _field(record, "strength", int), record.turn,
                 _field(record, "ends_turn", int), bool(_field(record, "success", bool)))
    )  # fmt: skip
    ps.active_uprisings.append(uid)


def _uprising(world: World, record: EventRecord) -> Uprising:
    ps = world.politics
    uid = _field(record, "uprising", int)
    if type(uid) is not int or not 0 <= uid < len(ps.uprisings) or ps.uprisings[uid].outcome:
        raise _err(record, "no open uprising")
    return ps.uprisings[uid]


def uprising_crushed(world: World, record: EventRecord) -> None:
    u = _uprising(world, record)
    p = world.provinces[u.province]
    p.population = int(p.population * 0.95)
    p.unrest = min(p.unrest, 0.3)
    u.outcome = "crushed"
    world.politics.active_uprisings.remove(u.id)


def uprising_succeeded(world: World, record: EventRecord) -> None:
    u = _uprising(world, record)
    p = world.provinces[u.province]
    p.unrest = min(p.unrest, 0.5)
    u.outcome = "succeeded"
    world.politics.active_uprisings.remove(u.id)


# ---- 3e intrigue -----------------------------------------------------------------------------


def scheme_started(world: World, record: EventRecord) -> None:
    ps = world.politics
    sid = _field(record, "scheme", int)
    if sid != len(ps.schemes):
        raise _err(record, f"scheme ids must be contiguous; expected {len(ps.schemes)}")
    kind = _field(record, "kind", str)
    if kind not in ("murder", "fabricate_claim", "sway", "blackmail"):
        raise _err(record, f"bad kind {kind!r}")
    sch = _char(world, record, _field(record, "schemer", int)).id
    tgt = _char(world, record, _field(record, "target", int)).id
    if sch == tgt:
        raise _err(record, "a schemer cannot target himself")
    acc = [int(_char(world, record, a).id) for a in _field(record, "accomplices", list)]
    known = sorted({sch, *acc})
    secret = len(ps.secrets)
    ps.secrets.append(Secret(secret, "scheme", record.id, sch, known, record.turn))
    disc = record.details.get("discovery_turn")
    ps.schemes.append(
        Scheme(sid, kind, sch, tgt, acc, record.turn, _field(record, "ends_turn", int),
               bool(_field(record, "success", bool)), disc if type(disc) is int else None, secret)
    )  # fmt: skip
    ps.active_schemes.append(sid)


def _scheme(world: World, record: EventRecord) -> Scheme:
    ps = world.politics
    sid = _field(record, "scheme", int)
    if type(sid) is not int or not 0 <= sid < len(ps.schemes):
        raise _err(record, f"no scheme {sid!r}")
    s = ps.schemes[sid]
    if s.outcome is not None:
        raise _err(record, f"scheme {sid} is closed")
    return s


def scheme_discovered(world: World, record: EventRecord) -> None:
    s = _scheme(world, record)
    _char(world, record, _field(record, "discoverer", int))
    s.outcome, s.discovered_turn = "discovered", record.turn
    world.politics.secrets[s.secret].exposed_turn = record.turn
    world.politics.active_schemes.remove(s.id)


def scheme_succeeded(world: World, record: EventRecord) -> None:
    s = _scheme(world, record)
    s.outcome = "succeeded"
    world.politics.active_schemes.remove(s.id)


def scheme_failed(world: World, record: EventRecord) -> None:
    s = _scheme(world, record)
    s.outcome = "failed"
    world.politics.active_schemes.remove(s.id)


def secret_learned(world: World, record: EventRecord) -> None:
    ps = world.politics
    sid = _field(record, "secret", int)
    if type(sid) is not int or not 0 <= sid < len(ps.secrets):
        raise _err(record, f"no secret {sid!r}")
    c = _char(world, record, _field(record, "character", int)).id
    sec = ps.secrets[sid]
    if c in sec.known_by:
        raise _err(record, "already knows")
    if len(sec.known_by) < MAX_KNOWN_BY:
        sec.known_by.append(c)
        sec.known_by.sort()
