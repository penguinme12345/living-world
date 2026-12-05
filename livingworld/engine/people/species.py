"""The species table (D-29) and the demography rates, both data files in ``engine/data``.

Everything that depends on a species' lifespan or maturity goes through :class:`Species`, so a
mixed-species world needs no special cases elsewhere.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

HUMAN_LIFESPAN = 70.0


@dataclass(frozen=True)
class Species:
    id: str
    name: str
    lifespan: float
    maturity_age: int
    fertility: float
    size: str
    habitat: tuple[str, ...]
    magic_affinity: float
    interbreeding_group: str
    essence: float
    kind: str = "civilised"  # civilised | beast | monster
    realm_weight: float = 0.0
    wild: int = 0
    promote_at: int = 0
    temperament: str = "steady"

    @property
    def scale(self) -> float:
        """Lifespan relative to a human's: stretches every age-based rate."""
        return self.lifespan / HUMAN_LIFESPAN

    def mortality_age(self, age_years: float) -> float:
        """The age on a human clock that this species' age corresponds to."""
        return age_years / self.scale

    def court_exit_age(self, exit_after_years: float) -> float:
        return self.maturity_age + exit_after_years * self.scale

    def fertile_until(self, span_years: float) -> float:
        return self.maturity_age + span_years * self.scale


@cache
def species_table() -> dict[str, Species]:
    raw = resources.files("livingworld.engine.data").joinpath("species.json").read_text("utf-8")
    data = json.loads(raw)
    data.pop("_doc", None)
    out: dict[str, Species] = {}
    for sid in sorted(data):
        d = data[sid]
        out[sid] = Species(
            id=sid,
            name=d["name"],
            lifespan=float(d["lifespan"]),
            maturity_age=int(d["maturity_age"]),
            fertility=float(d["fertility"]),
            size=d["size"],
            habitat=tuple(d["habitat"]),
            magic_affinity=float(d["magic_affinity"]),
            interbreeding_group=d["interbreeding_group"],
            essence=float(d["essence"]),
            kind=d.get("kind", "civilised"),
            realm_weight=float(d.get("realm_weight", 0.0)),
            wild=int(d.get("wild", 0)),
            promote_at=int(d.get("promote_at", 0)),
            temperament=d.get("temperament", "steady"),
        )
    return out


def get_species(species_id: str) -> Species:
    try:
        return species_table()[species_id]
    except KeyError:
        raise ValueError(f"unknown species {species_id!r}") from None


def can_interbreed(a: str, b: str) -> bool:
    return get_species(a).interbreeding_group == get_species(b).interbreeding_group


@cache
def demography() -> dict[str, Any]:
    raw = resources.files("livingworld.engine.data").joinpath("demography.json").read_text("utf-8")
    data = json.loads(raw)
    data.pop("_doc", None)
    return data
