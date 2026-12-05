"""Diplomacy decisions (Step 3c): who to ally with, who answers a call, who betrays an ally.

Pure functions of what a ruler believes (the Knowledge accessor) and a noise value the calling
system draws. No RNG, no world state.
"""

from __future__ import annotations

from collections.abc import Sequence

from livingworld.engine.knowledge import Knowledge
from livingworld.minds import scripted

MAX_ALLIES = 2
ARRANGED_MIN = 4.0  # looser than a court match: a political marriage


def wants_alliance(
    k: Knowledge, ruler: int, other: int, crown: int, other_crown: int, noise: float
) -> bool:
    """Would ``ruler`` bind his Crown to ``other_crown`` after a marriage? ``noise`` in [-1, 1]."""
    if len(k.allies(crown)) >= MAX_ALLIES or k.is_allied(crown, other_crown):
        return False
    if k.wars_of(crown) and any(w in k.wars_of(other_crown) for w in k.wars_of(crown)):
        return False
    traits = k.traits(ruler)
    score = 0.5 + 0.02 * (k.opinion(ruler, other) + k.opinion(other, ruler)) + 0.4 * noise
    score -= 0.4 if "wary" in traits else 0.0
    score -= 0.3 if "proud" in traits else 0.0
    score += 0.3 if "warm" in traits else 0.0
    return score > 0.0


def choose_arranged_partner(
    k: Knowledge, seeker: int, candidates: Sequence[tuple[int, int | None]]
) -> int | None:
    """Pick a spouse from ``(character, that character's ruler)`` offers; a friendly ruler's
    house is worth more, and the usual marriage rules still apply."""
    best: int | None = None
    best_score = float("-inf")
    for cand, ruler in candidates:
        mine = scripted.marriage_score(k, seeker, cand)
        theirs = scripted.marriage_score(k, cand, seeker)
        if mine is None or theirs is None or mine < ARRANGED_MIN or theirs < ARRANGED_MIN:
            continue
        score = mine + theirs
        if ruler is not None:
            score += 0.03 * k.opinion(seeker, ruler)
        if score > best_score or (score == best_score and best is not None and cand < best):
            best, best_score = cand, score
    return best


def choose_call_answer(
    k: Knowledge, ally_ruler: int, caller: int, noise: float
) -> tuple[bool, str]:
    """Answer a call to arms: ``(joins, reason)``; reason is empty when joining."""
    traits = k.traits(ally_ruler)
    gold, income = k.gold(ally_ruler), max(100, k.income(ally_ruler))
    if gold < -income:
        return False, "poor"
    score = 1.0 + 0.02 * k.opinion(ally_ruler, caller) + 0.5 * noise
    score += 0.3 if "bold" in traits else 0.0
    score -= 0.4 if "wary" in traits or "meek" in traits else 0.0
    score -= 0.2 if gold < income else 0.0
    if score > 0.0:
        return True, ""
    return False, "unwilling"


def consider_betrayal(k: Knowledge, ruler: int, ally_ruler: int, ratio: float = 1.0) -> bool:
    """Would ``ruler`` break a pact to attack an ally he can beat? Cold, grasping or proud
    rulers do; warm ones never. An ambitious ruler (bold, grasping, proud) also turns on an
    ally that has grown weak (his own host at least 1.4 times the ally's), kin or no."""
    traits = k.traits(ruler)
    if "warm" in traits or "open-handed" in traits or "meek" in traits:
        return False
    ambitious = "bold" in traits or "grasping" in traits or "proud" in traits
    if ambitious and ratio >= 1.4 and k.opinion(ruler, ally_ruler) <= 70:
        return True
    return k.opinion(ruler, ally_ruler) <= 45
