"""Instability decisions (Step 3d): who rebels, who presses a claim, how a liege answers.

Pure functions of what a character believes (Knowledge) plus noise the system draws.
"""

from __future__ import annotations

from livingworld.engine.knowledge import Knowledge

JOIN_THRESHOLD = 1.8
FOUND_THRESHOLD = 2.4
ULTIMATUM_STRENGTH = 0.5


def grievance(k: Knowledge, vassal: int, liege: int) -> float:
    """How much ``vassal`` resents ``liege`` (0 and below: content)."""
    g = -0.03 * k.opinion(vassal, liege)
    g += 2.0 * k.holding_unrest(vassal)
    g += 1.5 * k.liege_weakness(vassal)
    g += 2.0 * k.vassal_power(vassal)
    crown = k.crown_of(liege)
    if crown is not None:  # a sprawling realm is hard to hold together
        g += 0.04 * max(0, k.province_count(crown) - 50)
    if k.culture(vassal) != k.culture(liege):
        g += 0.5
    traits = k.traits(vassal)
    g += 0.4 if "proud" in traits or "bold" in traits else 0.0
    g += 0.3 if "grasping" in traits else 0.0
    g -= 0.5 if "meek" in traits or "warm" in traits else 0.0
    return g


def wants_faction(k: Knowledge, vassal: int, liege: int, noise: float, *, founding: bool) -> bool:
    """Join (or, with ``founding``, start) a faction against ``liege``."""
    need = FOUND_THRESHOLD if founding else JOIN_THRESHOLD
    return grievance(k, vassal, liege) + 0.5 * noise > need


def liege_concedes(k: Knowledge, liege: int, leader: int, strength: float, noise: float) -> bool:
    """Answer an ultimatum: give in (True) or fight (False)."""
    traits = k.traits(liege)
    score = 0.6 * (1.6 - strength) + 0.3 * noise
    score += 0.4 if "meek" in traits or "wary" in traits else 0.0
    score -= 0.5 if "proud" in traits or "bold" in traits else 0.0
    score += 0.02 * k.opinion(liege, leader)
    return score > 0.0


def wants_claim_pressed(k: Knowledge, claimant: int, holder: int, noise: float) -> bool:
    """Does a claimant with a grudge move against the holder of the title?"""
    traits = k.traits(claimant)
    score = -0.02 * k.opinion(claimant, holder) - 1.5 + 0.6 * noise
    score += 0.4 if "bold" in traits or "proud" in traits else 0.0
    score -= 0.4 if "meek" in traits else 0.0
    return score > 0.0
