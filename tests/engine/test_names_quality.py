"""Name quality: 2,000 sampled names obey the pronounceability rules; names stay deterministic."""

from __future__ import annotations

import re

import numpy as np

from livingworld.engine.people.names import FEMALE_ENDINGS, VOWELS
from livingworld.engine.worldgen.names import (
    NAME_PATTERN,
    NameStyle,
    is_blocked,
    phonology,
    pronounceable,
    unique_name,
)

TRIPLE_VOWEL = re.compile(r"[aeiouy]{3}")
LONG_CLUSTER = re.compile(r"[^aeiouy]{4}")
BAD_PLOSIVES = re.compile(r"[bdgkpt][bdgkpt]")
BAD_EXAMPLES = (
    "Fenoofoo", "Gwougbog", "Riaaerane", "Ssisioth", "Wiith", "Mubhalsop",
    "Bublool", "Bugmablow", "Gwa", "Fufurr",
)  # fmt: skip


def _sample(seed: int, per_template: int) -> list[str]:
    rng = np.random.default_rng(seed)
    out: list[str] = []
    for template in sorted(phonology()):
        style = NameStyle(template, rng)
        used: set[str] = set()
        for i in range(per_template):
            name = unique_name(style, rng, used)
            if i % 2 and name[-1].lower() not in VOWELS:
                suffixed = name + FEMALE_ENDINGS[i % len(FEMALE_ENDINGS)]
                if pronounceable(suffixed):
                    name = suffixed
            out.append(name)
    return out


def test_the_known_bad_examples_are_rejected() -> None:
    for bad in BAD_EXAMPLES:
        assert not pronounceable(bad) or is_blocked(bad), bad


def test_two_thousand_names_obey_the_rules() -> None:
    names = _sample(7, 500)
    assert len(names) >= 1900
    for n in names:
        low = n.lower()
        assert NAME_PATTERN.match(n) and 4 <= len(n) <= 9, n
        assert not TRIPLE_VOWEL.search(low), n
        assert not LONG_CLUSTER.search(low), n
        assert not BAD_PLOSIVES.search(low.replace("ck", "").replace("kt", "").replace("pt", "")), n
        assert not any(low[i] == low[i + 1] == low[i + 2] for i in range(len(low) - 2)), n
        assert not is_blocked(n), n
        assert low[-1] not in "bgpkc", n  # soft endings
        assert n == n.capitalize(), n


def test_comic_names_are_blocked() -> None:
    for bad in BAD_EXAMPLES:
        assert is_blocked(bad) or not pronounceable(bad), bad
    assert is_blocked("Bugmablow") and is_blocked("Gwa")


def test_names_are_deterministic_and_cultures_differ() -> None:
    assert _sample(7, 100) == _sample(7, 100)
    assert _sample(7, 100) != _sample(8, 100)
    rng = np.random.default_rng(3)
    upland = NameStyle("upland", rng)
    river = NameStyle("river", rng)
    a = " ".join(unique_name(upland, rng, set()) for _ in range(200)).lower()
    b = " ".join(unique_name(river, rng, set()) for _ in range(200)).lower()
    assert a.count("k") + a.count("g") > b.count("k") + b.count("g")
    assert b.count("l") > a.count("l")
