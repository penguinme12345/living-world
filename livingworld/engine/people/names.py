"""Personal and house names from the same phonotactic templates as place names."""

from __future__ import annotations

import numpy as np

from livingworld.engine.people.state import PeopleState
from livingworld.engine.rng import rng_for
from livingworld.engine.worldgen.names import (
    NAME_PATTERN,
    NameStyle,
    is_blocked,
    phonology,
    pronounceable,
)

FEMALE_ENDINGS = ("a", "ia", "wyn", "ie", "en")
VOWELS = "aeiouy"
MAX_TRIES = 60


def _style(ps: PeopleState, seed: int, cultures: list[str], culture: str) -> NameStyle:
    style = ps.name_styles.get(culture)
    if style is None:
        idx = cultures.index(culture) if culture in cultures else 0
        templates = sorted(phonology())
        style = NameStyle(templates[idx % len(templates)], rng_for(seed, "names.people", idx))
        ps.name_styles[culture] = style
    return style  # type: ignore[no-any-return]


def given_name(
    ps: PeopleState,
    seed: int,
    cultures: list[str],
    culture: str,
    sex: str,
    rng: np.random.Generator,
) -> str:
    style = _style(ps, seed, cultures, culture)
    for _ in range(MAX_TRIES):
        name = style.raw_name(rng)
        if sex == "female" and name[-1].lower() not in VOWELS:
            name += FEMALE_ENDINGS[int(rng.integers(len(FEMALE_ENDINGS)))]
        if NAME_PATTERN.match(name) and pronounceable(name) and not is_blocked(name):
            return name
    return name


def new_house_name(
    ps: PeopleState,
    seed: int,
    cultures: list[str],
    culture: str,
    rng: np.random.Generator,
) -> str:
    """A house name no other house uses."""
    style = _style(ps, seed, cultures, culture)
    for _ in range(MAX_TRIES):
        name = style.raw_name(rng)
        if (
            NAME_PATTERN.match(name)
            and pronounceable(name)
            and not is_blocked(name)
            and name.lower() not in ps.house_names
        ):
            return name
    raise RuntimeError("could not generate a unique house name")
