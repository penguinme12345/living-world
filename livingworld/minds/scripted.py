"""Scripted decisions (Step 2): matchmaking, grants of land and the choice of a regent.

These read the world only through the :class:`~livingworld.engine.knowledge.Knowledge` accessor
(``knows`` / ``believes`` and the helpers built on them) and return *intents*: ids the engine
validates and turns into events. They must not import engine state (checked by
``tools/check_boundaries.py``). They are pure functions of what the observer knows, so a lying
Knowledge makes them act on the lie (Step 5 relies on this).
"""

from __future__ import annotations

from collections.abc import Sequence

from livingworld.engine.knowledge import Knowledge

#: A candidate pair must score at least this (from each side) to marry.
MATCH_THRESHOLD = 6.0
PROUD_THRESHOLD = 7.5


def marriage_score(k: Knowledge, a: int, b: int) -> float | None:
    """How much ``a`` wants to marry ``b``; None if ``a`` believes the match is impossible."""
    if a == b or not k.alive(b) or k.spouse(b) is not None or not k.is_adult(b):
        return None
    if not k.can_wed(a, b) or k.close_kin(a, b):
        return None
    gap = abs(k.age(a) - k.age(b))
    if gap > k.max_age_gap(a):
        return None
    traits = k.traits(a)
    ra, rb = k.rank(a), k.rank(b)
    score = 10.0
    score -= abs(ra - rb) * (3.0 if "proud" in traits else 1.5)
    if "proud" in traits and rb < ra:
        score -= 2.0
    if "meek" in traits and rb > ra:
        score += 1.0
    if k.culture(a) == k.culture(b):
        score += 2.0
    realm_a = k.realm(a)
    if realm_a is not None and realm_a == k.realm(b):
        score += 2.0
    score -= gap * 0.3
    score += k.opinion(a, b) * 0.05
    if "warm" in traits:
        score += 1.0
    elif "cold" in traits:
        score -= 0.5
    if k.house(a) is not None and k.house(a) == k.house(b):
        score -= 1.0
    return score


def choose_spouse(k: Knowledge, seeker: int, candidates: Sequence[int]) -> int | None:
    """The best acceptable partner among ``candidates``, or None."""
    need = PROUD_THRESHOLD if "proud" in k.traits(seeker) else MATCH_THRESHOLD
    best: int | None = None
    best_score = float("-inf")
    for c in candidates:
        mine = marriage_score(k, seeker, c)
        theirs = marriage_score(k, c, seeker)
        if mine is None or theirs is None:
            continue
        need_c = PROUD_THRESHOLD if "proud" in k.traits(c) else MATCH_THRESHOLD
        if mine < need or theirs < need_c:
            continue
        total = mine + theirs
        if total > best_score or (total == best_score and best is not None and c < best):
            best, best_score = c, total
    return best


def wants_lowborn_match(k: Knowledge, seeker: int) -> bool:
    """An unmatched, landed or anchored adult accepts a lowborn spouse (everyone does today)."""
    return k.alive(seeker) and k.spouse(seeker) is None


def choose_grantee(k: Knowledge, grantor: int, title: int, candidates: Sequence[int]) -> int | None:
    """Who receives ``title`` from ``grantor``. The caller offers close kin only (children,
    siblings, nephews and nieces, in that order). Landless adults only; the young and capable are
    preferred, the old are not (they would soon pass it on again), and so is a child over a
    nephew. None if nobody is suitable, and the lord keeps the title."""
    best: int | None = None
    best_score = float("-inf")
    for i, c in enumerate(candidates):
        if not (k.alive(c) and k.is_adult(c) and k.landless(c)):
            continue
        age = k.age(c)
        if age > 55:
            continue
        score = (
            k.aptitude(c, "ledger") + 0.5 * k.aptitude(c, "voice") + 0.05 * k.opinion(c, grantor)
        )
        score -= 0.08 * age  # younger is better
        score -= 0.02 * i  # earlier in the caller's order (closer kin) wins ties
        if k.spouse(c) is not None or k.children(c):
            score += 1.0  # a settled man can hold the land and carry a line
        if score > best_score:
            best, best_score = c, score
    return best


def choose_regent(k: Knowledge, ward: int, options: Sequence[tuple[int, int]]) -> int | None:
    """Pick a regent from ``(character, class)`` options, class 0 being the most proper
    (a surviving parent), then kin, then the liege. Best class wins; within it, the most
    capable (Ledger and Steel) and best liked."""
    best: int | None = None
    best_key: tuple[int, float] | None = None
    for c, cls in options:
        if not (k.alive(c) and k.is_adult(c)) or c == ward:
            continue
        ability = k.aptitude(c, "ledger") + k.aptitude(c, "steel") + 0.05 * k.opinion(c, ward)
        key = (-cls, ability)
        if best_key is None or key > best_key:
            best, best_key = c, key
    return best
