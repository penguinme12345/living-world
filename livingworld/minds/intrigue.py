"""Intrigue decisions (Step 3e): whom to plot against and how, who leaks a secret.

Pure functions of what a schemer believes (Knowledge) plus candidate targets the system
supplies as ``(target, relation, stake)`` triples. No RNG, no world state.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from livingworld.engine.knowledge import Knowledge

#: relation -> the kinds of scheme that make sense against such a target
RELATIONS = ("claim_holder", "sibling", "liege", "rival")
START_THRESHOLD = 0.0


def ambition(k: Knowledge, c: int) -> float:
    traits = k.traits(c)
    a = 0.0
    a += 0.8 if "bold" in traits else 0.0
    a += 0.8 if "grasping" in traits else 0.0
    a += 0.6 if "proud" in traits else 0.0
    a += 0.4 if "cold" in traits else 0.0
    a -= 0.8 if "warm" in traits else 0.0
    a -= 0.6 if "meek" in traits or "open-handed" in traits else 0.0
    return a


def choose_scheme(
    k: Knowledge, schemer: int, targets: Sequence[tuple[Any, ...]], noise: float
) -> tuple[int, str] | None:
    """The scheme ``schemer`` would start now as ``(target, kind)``, or None."""
    amb = ambition(k, schemer)
    shadow = k.aptitude(schemer, "shadow")
    best: tuple[int, str] | None = None
    best_score = START_THRESHOLD
    for tup in targets:
        target, relation, stake = tup[0], tup[1], tup[2]
        title = tup[3] if len(tup) > 3 else None
        if not k.alive(target) or target == schemer:
            continue
        hate = -0.03 * k.opinion(schemer, target)
        options: list[tuple[str, float]] = []
        if relation in ("claim_holder", "sibling"):
            options.append(("murder", amb + hate + 0.5 * stake + 0.08 * (shadow - 8) - 2.2))
        if relation == "claim_holder" and (title is None or not k.has_claim_on(schemer, title)):
            options.append(("fabricate_claim", amb + 0.5 + 0.05 * (shadow - 8) - 1.0))
        if relation == "liege":
            options.append(("sway", 0.3 * amb - 0.03 * k.opinion(target, schemer) - 0.6))
            if k.knows_secret_of(schemer, target):
                options.append(("blackmail", amb + 1.0 + 0.04 * (shadow - 8) - 0.5))
        if relation == "claim_holder" and k.knows_secret_of(schemer, target):
            options.append(("blackmail", amb + 0.8 + 0.04 * (shadow - 8) - 0.5))
        for kind, score in options:
            score += 0.5 * noise
            if score > best_score:
                best, best_score = (target, kind), score
    return best


def would_execute(k: Knowledge, ruler: int, schemer: int) -> bool:
    """A ruler who catches a plotter decides whether to have him killed."""
    traits = k.traits(ruler)
    if "warm" in traits or "open-handed" in traits or "meek" in traits:
        return False
    return (
        "cold" in traits or "proud" in traits or "bold" in traits or k.opinion(ruler, schemer) < -40
    )
