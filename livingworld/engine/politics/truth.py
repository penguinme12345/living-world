"""Truth source for the Step 3 Knowledge facts (see ``engine/knowledge.py``). Step 5 swaps in a
belief store for these; the minds never see this module."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from livingworld.engine.knowledge import ArmyInfo, Belief, ProvinceInfo, WarInfo
from livingworld.engine.politics import rules

if TYPE_CHECKING:
    from livingworld.engine.state import World


def _border(world: World, p: Any) -> bool:
    return any(world.provinces[n].owner != p.owner for n in p.neighbours)


def realm_neighbour_titles(world: World, title: int) -> list[int]:
    """Crown titles whose realms border ``title``'s realm (ascending)."""
    realm = world.people.titles[title].realm
    seen: set[int] = set()
    for p in world.provinces:
        if p.owner != realm:
            continue
        for n in p.neighbours:
            o = world.provinces[n].owner
            if o is not None and o != realm:
                seen.add(o)
    out = []
    for o in sorted(seen):
        t = world.realms[o].title
        if t is not None:
            out.append(t)
    return out


def polity_titles(world: World, title: int) -> list[int]:
    """All Crown titles held by whoever holds ``title`` (one ruler, one polity)."""
    holder = world.people.titles[title].holder
    return [title] if holder is None else rules.crowns_of(world, holder)


def strength_of(world: World, title: int) -> int:
    polity = polity_titles(world, title)
    men = rules.levy_capacity(world, polity)
    for aid in world.politics.active_armies:
        a = world.politics.armies[aid]
        if a.party in polity:
            men += a.strength
    return men


def last_war_end(world: World, title: int) -> int | None:
    best: int | None = None
    for w in world.politics.wars:
        if w.ended_turn is not None and w.side_of(title) is not None:
            best = w.ended_turn if best is None else max(best, w.ended_turn)
    return best


def pretexts(world: World, cid: int, target: int, turn: int) -> list[tuple[str, tuple[int, ...]]]:
    """Claims first, then a debt grievance. Opportunism is the mind's call, not listed here."""
    ps = world.people
    realm = ps.titles[target].realm
    me = ps.characters[cid]
    out: list[tuple[str, tuple[int, ...]]] = []
    claimants = [cid]
    if me.spouse is not None:
        claimants.append(me.spouse)
    claimants.extend(k for k in me.children if ps.characters[k].living)
    goal: list[int] = []
    for claimant in claimants:
        for tid in ps.characters[claimant].claims:
            t = ps.titles[tid]
            holds = [t.province] if t.tier == 0 and t.province is not None else t.holds
            goal.extend(h for h in holds if world.provinces[h].owner == realm)
    mine = rules.crowns_of(world, cid)  # de jure: holds that belong to my Crowns by right
    for tid in mine:
        goal.extend(h for h in ps.titles[tid].holds if world.provinces[h].owner == realm)
    goal = sorted(set(goal), key=lambda h: (-world.provinces[h].development, h))
    if goal:
        out.append(("claim", tuple(goal[:5])))
    for ln in world.politics.loans:
        holder = ps.titles[target].holder
        if (
            ln.outcome == "defaulted"
            and ln.lender == cid
            and holder is not None
            and ln.borrower == holder
            and turn - (ln.closed_turn or 0) < 240
        ):
            best = sorted(
                (p.id for p in world.provinces if p.owner == realm),
                key=lambda h: (-world.provinces[h].development, h),
            )
            if best:
                out.append(("debt", (best[0],)))
            break
    return out


def commanders(world: World, title: int) -> list[int]:
    ps = world.people
    holder = ps.titles[title].holder
    out: list[int] = []
    if holder is None:
        return out
    pool = [holder]
    ruler = ps.characters[holder]
    pool.extend(k for k in ruler.children)
    if ruler.spouse is not None:
        pool.append(ruler.spouse)
    for sib in (ruler.father, ruler.mother):
        if sib is not None and ps.characters[sib].living:
            pool.extend(ps.characters[sib].children)
    # vassals of the realm: holders of titles in the polity's realms
    realms = {ps.titles[t].realm for t in polity_titles(world, title)}
    for t in ps.titles:
        if t.holder is not None and ps.realm_of(t.id) in realms:
            pool.append(t.holder)
    seen: set[int] = set()
    for cid in pool:
        if cid in seen:
            continue
        seen.add(cid)
        c = ps.characters[cid]
        if c.living and c.captor is None and c.regent is None and c.age(world.turn) >= 16:
            out.append(cid)
        if len(out) >= 12:
            break
    return out


def war_info(world: World, wid: int) -> WarInfo | None:
    wars = world.politics.wars
    if not 0 <= wid < len(wars):
        return None
    w = wars[wid]
    end = w.ended_turn if w.ended_turn is not None else world.turn
    months = max(0, end - w.started_turn)
    out = []
    for side in (0, 1):
        raised = max(1, w.raised[side])
        weary = months / 120.0 * 0.6 + 0.8 * min(1.0, w.losses[side] / raised)
        out.append(round(min(1.0, weary), 3))
    held = sum(
        1 for g in w.goal if world.provinces[g].occupier is not None
        and world.provinces[g].occupier in {world.people.titles[t].realm for t in w.attackers}
    )  # fmt: skip
    return WarInfo(
        w.id, tuple(w.attackers), tuple(w.defenders), tuple(w.goal), w.score,
        (out[0], out[1]), months, held, w.ended_turn is not None,
    )  # fmt: skip


def politics_belief(world: World, turn: int, kind: str, s: Any, a: Any) -> Belief | None:
    ps, pol = world.people, world.politics
    chars = ps.characters
    if kind in ("gold", "income", "debt", "holdings", "captive", "pretexts", "crowns"):
        if s is None or not 0 <= s < len(chars):
            return None
        c = chars[s]
        if kind == "gold":
            return Belief(c.gold)
        if kind == "income":
            return Belief(c.income)
        if kind == "debt":
            return Belief(sum(ln.principal for ln in map(pol.loans.__getitem__, pol.open_loans)
                              if ln.borrower == s))  # fmt: skip
        if kind == "holdings":
            return Belief(tuple(sorted(t for t in c.titles if ps.titles[t].tier == 0)))
        if kind == "captive":
            return Belief(c.captor is not None)
        if kind == "crowns":
            return Belief(tuple(rules.crowns_of(world, s)))
        return Belief(tuple(pretexts(world, s, int(a), turn)))
    if kind in ("crown_of", "liege_of", "holding_unrest", "liege_weakness", "has_claim",
                "knows_secret", "vassal_power"):  # fmt: skip
        if s is None or not 0 <= s < len(chars):
            return None
        return belief_b(world, turn, kind, s, a)
    if kind == "allies":
        if s is None or not 0 <= s < len(ps.titles) or ps.titles[s].tier != 2:
            return None
        return Belief(tuple(pol.allies_of(s)))
    if kind == "province":
        if s is None or not 0 <= s < len(world.provinces):
            return None
        p = world.provinces[s]
        return Belief(ProvinceInfo(
            p.development, p.unrest, p.devastation, tuple(p.buildings), _border(world, p),
            p.population, p.manpower, p.owner,
        ))  # fmt: skip
    if kind in ("neighbour_titles", "strength", "province_count", "wars_of", "last_war_end",
                "last_opportunism", "commanders"):  # fmt: skip
        if s is None or not 0 <= s < len(ps.titles) or ps.titles[s].tier != 2:
            return None
        if kind == "neighbour_titles":
            return Belief(tuple(realm_neighbour_titles(world, s)))
        if kind == "strength":
            return Belief(strength_of(world, s))
        if kind == "province_count":
            return Belief(len(rules.realm_provinces(world, ps.titles[s].realm or 0)))
        if kind == "wars_of":
            return Belief(tuple(w.id for w in pol.wars_of(s)))
        if kind == "last_war_end":
            return Belief(last_war_end(world, s))
        if kind == "commanders":
            return Belief(tuple(commanders(world, s)))
        best = None
        for w in pol.wars:
            if w.kind == "opportunism" and w.attackers and s in w.attackers:
                best = w.started_turn
        return Belief(best)
    if kind == "war":
        info = war_info(world, int(s)) if s is not None else None
        return None if info is None else Belief(info)
    if kind == "army":
        if s is None or not 0 <= s < len(pol.armies):
            return None
        ar = pol.armies[s]
        w = pol.wars[ar.war]
        return Belief(ArmyInfo(
            ar.id, ar.war, rules.side_of_army(w, ar), ar.party, ar.strength, ar.position(turn),
            bool(ar.route), ar.siege_province is not None, ar.commander,
        ))  # fmt: skip
    if kind in ("enemy_holds", "enemy_armies"):
        if s is None or not 0 <= s < len(pol.wars):
            return None
        w = pol.wars[s]
        side = int(a)
        if kind == "enemy_holds":
            mine = {ps.titles[t].realm for t in (w.attackers, w.defenders)[side]}
            out = []
            for p in world.provinces:
                if rules.province_side(world, w, p.id) == 1 - side and (
                    p.occupier is None or p.occupier not in mine
                ):
                    out.append(p.id)
            return Belief(tuple(out))
        out2 = []
        for aid in pol.active_armies:
            ar = pol.armies[aid]
            if ar.war == w.id and rules.side_of_army(w, ar) == 1 - side:
                out2.append((ar.id, ar.position(turn), ar.strength))
        return Belief(tuple(out2))
    if kind == "own_realm":
        if s is None or not 0 <= s < len(ps.titles):
            return None
        return Belief(world.people.titles[s].realm == a or any(
            ps.titles[t].realm == a for t in polity_titles(world, s)))  # fmt: skip
    if kind == "travel_time":
        if s is None or not 0 <= s < len(world.provinces) or not 0 <= int(a) < len(world.provinces):
            return None
        return Belief(rules.travel_time(world, s, int(a)))
    return None


def belief_b(world: World, turn: int, kind: str, s: int, a: Any) -> Belief | None:
    """Step 3c-3e facts about one character."""
    ps, pol = world.people, world.politics
    c = ps.characters[s]
    if kind == "crown_of":
        pt = ps.primary_title(c)
        realm = None
        if pt is not None:
            realm = ps.realm_of(pt.id)
        elif c.house is not None and ps.houses[c.house].seat is not None:
            realm = world.provinces[ps.houses[c.house].seat].owner
        return Belief(None if realm is None else world.realms[realm].title)
    if kind == "liege_of":
        pt = ps.primary_title(c)
        if pt is None or pt.liege is None:
            return Belief(None)
        return Belief(ps.titles[pt.liege].holder)
    if kind == "holding_unrest":
        owned = [t for t in c.titles if ps.titles[t].tier == 0]
        if not owned:
            return Belief(0.0)
        return Belief(sum(world.provinces[t].unrest for t in owned) / len(owned))
    if kind == "liege_weakness":
        pt = ps.primary_title(c)
        if pt is None or pt.liege is None or ps.titles[pt.liege].holder is None:
            return Belief(0.0)
        lg = ps.characters[ps.titles[pt.liege].holder]
        w = 0.0
        if lg.age(turn) < 16 or lg.regent is not None:
            w += 0.4
        if lg.captor is not None:
            w += 0.4
        newest = max((ps.titles[t].holder_since or 0) for t in lg.titles) if lg.titles else 0
        if turn - newest < 60:
            w += 0.3
        if lg.gold < 0:
            w += 0.2
        crowns = rules.crowns_of(world, lg.id)
        if any(pol.wars_of(t) for t in crowns):
            w += 0.2
        return Belief(min(1.0, w))
    if kind == "vassal_power":
        pt = ps.primary_title(c)
        if pt is None or pt.liege is None:
            return Belief(0.0)
        mine = sum(world.provinces[h].manpower for t in c.titles for h in _holds(ps, t))
        crown = pt.liege
        while ps.titles[crown].liege is not None:
            crown = ps.titles[crown].liege
        total = max(
            1, sum(p.manpower for p in world.provinces if p.owner == ps.titles[crown].realm)
        )
        return Belief(min(1.0, mine / total))
    if kind == "has_claim":
        return Belief(int(a) in c.claims)
    if kind == "knows_secret":
        o = int(a)
        for sec in pol.secrets:
            if sec.subject == o and s in sec.known_by:
                return Belief(True)
        return Belief(False)
    return None


def _holds(ps: Any, title: int) -> list[int]:
    t = ps.titles[title]
    if t.tier == 0:
        return [t.id]
    return [
        h for h in t.holds if ps.titles[h].liege == title or ps.titles[h].liege is None
    ] or list(t.holds)
