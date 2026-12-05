"""Scripted war decisions (Step 3b): whether to attack, whom to lead the host, where to march and
when to make peace. Pure functions of what the observer knows (Knowledge accessor); the calling
system draws any randomness and passes it in. Trait weights follow the Step 2 pairs."""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from livingworld.engine.knowledge import Knowledge
from livingworld.minds import diplomacy

WAR_THRESHOLD = 3.0
OPPORTUNISM_PENALTY = 2.5


@dataclass(frozen=True)
class WarIntent:
    target: int  # Crown title id
    pretext: str  # claim | debt | none
    goal: tuple[int, ...]
    score: float
    why: tuple[str, ...]


def _trait_bonus(traits: tuple[str, ...]) -> float:
    b = 0.0
    b += 1.0 if "bold" in traits else 0.0
    b -= 1.0 if "wary" in traits else 0.0
    b += 0.5 if "proud" in traits else 0.0
    b -= 0.5 if "meek" in traits else 0.0
    b += 0.5 if "grasping" in traits else 0.0
    b -= 0.3 if "open-handed" in traits else 0.0
    b += 0.3 if "cold" in traits else 0.0
    b -= 0.3 if "warm" in traits else 0.0
    return b


EMPIRE_REACH = 85


def choose_war(
    k: Knowledge, ruler: int, title: int, *, act_roll: float, opportunism_ok: bool
) -> WarIntent | None:
    """The best war ``ruler`` (holder of Crown ``title``) would start now, or None."""
    traits = k.traits(ruler)
    own = max(1, k.strength(title))
    tbonus = _trait_bonus(traits)
    steel = k.aptitude(ruler, "steel")
    gold = k.gold(ruler)
    income = max(100, k.income(ruler))
    if gold < -income:
        return None  # cannot pay for an army
    reach = sum(k.province_count(c) for c in k.crowns(ruler))
    if reach >= EMPIRE_REACH:
        return None  # no ruler conquers past this many provinces
    sprawl = 0.12 * max(0, reach - 55)  # an overstretched ruler stops conquering
    best: WarIntent | None = None
    for target in k.neighbour_titles(title):
        defender = k.holder(target)
        if defender is None or defender == ruler or k.wars_of(target):
            continue
        theirs = max(1, k.strength(target))
        ratio = own / theirs
        betray = False
        if k.is_allied(title, target):
            if not diplomacy.consider_betrayal(k, ruler, defender, ratio):
                continue
            betray = True
        if ratio < 0.8:
            continue
        pretexts = k.pretexts(ruler, target)
        why: list[str] = []
        score = tbonus + 0.08 * steel + 2.2 * (min(ratio, 3.0) - 1.0)
        if gold > income:
            score += 0.5
        score -= 0.02 * k.opinion(ruler, defender)  # a liked neighbour is spared a little
        if pretexts:
            pretext, goal = pretexts[0]
            score += 1.5 if pretext == "claim" else 1.0
            why.append(pretext)
        elif opportunism_ok and ("bold" in traits or "grasping" in traits or "proud" in traits):
            pretext, goal = "none", ()
            score -= OPPORTUNISM_PENALTY
            why.append("opportunism")
        else:
            continue
        score += 0.4 * min(3.0, k.province_count(target) / max(1.0, k.province_count(title)))
        score -= sprawl
        if betray:
            score += 1.0  # a weak ally is easy prey
            why.append("betrayal")
        if ratio > 1.3:
            why.append("stronger")
        if score > WAR_THRESHOLD and (best is None or score > best.score):
            best = WarIntent(target, pretext, tuple(goal), round(score, 3), tuple(why))
    if best is None or act_roll >= 0.17:
        return None
    return best


def choose_levy_fraction(k: Knowledge, ruler: int) -> float:
    traits = k.traits(ruler)
    f = 0.6
    f += 0.1 if "bold" in traits else 0.0
    f -= 0.1 if "wary" in traits else 0.0
    f -= 0.05 if "open-handed" in traits else 0.0
    return f


def choose_commander(
    k: Knowledge, title: int, candidates: Sequence[int], busy: Collection[int]
) -> int | None:
    best: int | None = None
    best_score = float("-inf")
    ruler = k.holder(title)
    for c in candidates:
        if c in busy or not k.alive(c) or k.is_captive(c):
            continue
        score = k.aptitude(c, "steel") + (2.0 if "bold" in k.traits(c) else 0.0)
        if c == ruler:
            heirless = not k.children(c)
            score += 1.0
            if "wary" in k.traits(c) or heirless:
                score -= 6.0  # a careful ruler (or the last of his line) stays home
        score -= 0.05 * k.age(c)
        if score > best_score:
            best, best_score = c, score
    return best


def choose_orders(k: Knowledge, army: int) -> int | None:
    """A province to march to, or None to hold position."""
    info = k.army_info(army)
    if info is None or info.strength <= 0:
        return None
    bold = False
    if info.commander is not None:
        bold = "bold" in k.traits(info.commander)
    need = 0.9 if bold else 1.1
    best: int | None = None
    best_cost = 1e9
    enemies = k.enemy_armies(info.war, info.side)
    for _aid, pos, strength in enemies:
        t = k.travel_time(info.position, pos)
        if t is None or t > 8 or pos == info.position:
            continue
        pinfo = k.province_info(pos)
        at_home = (
            pinfo is not None
            and pinfo.owner is not None
            and k.is_own_realm(info.party, pinfo.owner)
        )
        want = (0.5 if bold else 0.7) if at_home else need  # defend the homeland readily
        if info.strength >= want * strength and t < best_cost:
            best, best_cost = pos, t - 1.0  # prefer a fight within reach
    if best is not None:
        return best
    war = k.war_info(info.war)
    goal = set(war.goal) if war is not None else set()
    for pid in k.enemy_holds(info.war, info.side):
        t = k.travel_time(info.position, pid)
        if t is None or t == 0:
            continue
        danger = any(p == pid and s > 1.2 * info.strength for _a, p, s in enemies)
        if danger:
            continue
        cost = t - (2.0 if pid in goal else 0.0)
        if cost < best_cost or (cost == best_cost and best is not None and pid < best):
            best, best_cost = pid, cost
    if best is not None and best_cost < 1e9:
        return best
    return None


def wants_peace(k: Knowledge, ruler: int | None, war: int, side: int) -> bool:
    """Would the ruler leading ``side`` end the war now?"""
    w = k.war_info(war)
    if w is None or w.ended:
        return False
    mine = w.score if side == 0 else -w.score
    weary = w.weariness[side]
    traits = k.traits(ruler) if ruler is not None else ()
    stubborn = "steadfast" in traits or "proud" in traits or "bold" in traits
    soft = "meek" in traits or "wary" in traits
    if side == 0 and w.goal_held >= max(1, len(w.goal) // 2) and mine >= 15:
        return True  # the aim is won
    if mine <= (-45 if stubborn else -22 if not soft else -15):
        return True
    if weary > (0.85 if stubborn else 0.7 if not soft else 0.55):
        return True
    if w.months > 72 and mine <= 0:
        return True
    return math.isnan(mine)
