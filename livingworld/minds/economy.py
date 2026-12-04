"""Scripted economic decisions (Step 3a): what to build, whom to borrow from, when to repay.

Pure functions of what the observer knows (Knowledge accessor). Trait weights follow the Step 2
pairs. No RNG: the calling system passes any noise it needs.
"""

from __future__ import annotations

from collections.abc import Sequence

from livingworld.engine.knowledge import Knowledge


def choose_building(
    k: Knowledge, holder: int, options: Sequence[tuple[int, str, int]]
) -> tuple[int, str] | None:
    """Pick ``(province, building)`` from ``(province, building, cost)`` options."""
    traits = k.traits(holder)
    best: tuple[int, str] | None = None
    best_score = 1.0  # must beat this to be worth the gold
    for pid, kind, cost in options:
        info = k.province_info(pid)
        if info is None:
            continue
        score = 2.0 - cost / 150.0 + 0.3 * k.aptitude(holder, "ledger") / 10.0
        if kind == "market":
            score += 1.0 + (1.0 if "grasping" in traits else 0.0) + info.development * 0.1
        elif kind == "granary":
            score += 0.8 + (0.8 if info.devastation > 0.1 else 0.0)
            score += 0.5 if "open-handed" in traits else 0.0
        elif kind == "fort":
            score += 0.6 + (1.5 if info.border else -0.5)
            score += 0.8 if "wary" in traits else 0.0
        elif kind == "barracks":
            score += 0.4 + (0.8 if "bold" in traits else 0.0) + (0.5 if info.border else 0.0)
        elif kind == "shrine":
            score += 2.0 * info.unrest + (0.5 if "open-handed" in traits else 0.0)
        if score > best_score or (score == best_score and best is not None and pid < best[0]):
            best, best_score = (pid, kind), score
    return best


def choose_lender(k: Knowledge, borrower: int, candidates: Sequence[int]) -> int | None:
    """The candidate who would lend: open-handed and friendly lenders do, wary ones need an
    old tie of kinship or a shared realm."""
    best: int | None = None
    best_score = 0.0
    for c in candidates:
        if not k.alive(c) or c == borrower:
            continue
        score = k.opinion(c, borrower) * 0.05
        if k.realm(c) is not None and k.realm(c) == k.realm(borrower):
            score += 1.5
        if k.house(c) is not None and k.house(c) == k.house(borrower):
            score += 1.0
        traits = k.traits(c)
        score += 0.5 if "open-handed" in traits else 0.0
        score -= 0.8 if "wary" in traits else 0.0
        score -= 0.5 if "grasping" in traits and k.opinion(c, borrower) < 0 else 0.0
        if score > best_score:
            best, best_score = c, score
    return best


def wants_repay(k: Knowledge, borrower: int, principal: int) -> bool:
    """Repay once the treasury covers the loan with a cushion (grasping rulers keep more)."""
    cushion = 2.0 if "grasping" in k.traits(borrower) else 1.5
    return k.gold(borrower) >= principal * cushion
