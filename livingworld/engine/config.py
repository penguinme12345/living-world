"""World configuration: everything that, together with the seed, determines a world."""

from __future__ import annotations

import dataclasses
import hashlib
from dataclasses import dataclass, field
from typing import Any, Final

from livingworld.contracts import dumps
from livingworld.engine.vocabulary import default_vocabulary

TURNS_PER_YEAR: Final = 12
#: Largest seed: ids and seeds must survive a round trip through JSON numbers (2**53 - 1).
MAX_SEED: Final = 2**53 - 1
#: The province_count quality-gate band for default-sized worlds.
MIN_PROVINCES: Final = 150
MAX_PROVINCES: Final = 300


def province_window(target: int) -> tuple[int, int]:
    """Accepted province counts for ``target``: 0.75x..1.5x (150..300 for the default 200)."""
    return (3 * target + 3) // 4, (3 * target) // 2


@dataclass(frozen=True, kw_only=True)
class WorldConfig:
    seed: int
    width: int = 240
    height: int = 160
    land_fraction: float = 0.48
    province_target: int = 200
    min_province_cells: int = 40
    river_quantile: float = 0.97
    realm_count: int = 12
    culture_groups: int = 3
    first_year: int = 1
    vocabulary: dict[str, str] = field(default_factory=default_vocabulary)
    #: Succession law per culture group (index = group; the last entry repeats).
    culture_laws: list[str] = field(default_factory=lambda: ["partition", "eldest", "eldest"])
    #: Species weights for genesis houses. The default seeds humans only (D-29).
    species_mix: dict[str, float] = field(default_factory=lambda: {"human": 1.0})
    #: Step 4: place peoples by habitat (elder, hill, beast realms; monster tribes; wild
    #: monsters). Applies only while ``species_mix`` is the default; False gives the old
    #: humans-only genesis.
    peoples: bool = True
    #: Succession sex preference per culture group index (as str): "male" or "female".
    #: Absent = equal (the default; D-24 answer 1).
    sex_preference: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if type(self.seed) is not int or not 0 <= self.seed <= MAX_SEED:
            raise ValueError(f"seed must be an int in 0..2**53-1, got {self.seed!r}")
        if not (64 <= self.width <= 1024 and 64 <= self.height <= 1024):
            raise ValueError("width and height must be in 64..1024")
        if not 0.2 <= self.land_fraction <= 0.8:
            raise ValueError("land_fraction must be in 0.2..0.8")
        if not 8 <= self.province_target <= 2000:
            raise ValueError("province_target must be in 8..2000")
        if not 4 <= self.min_province_cells <= 400:
            raise ValueError("min_province_cells must be in 4..400")
        if not 1 <= self.realm_count <= 64:
            raise ValueError("realm_count must be in 1..64")
        if not 1 <= self.culture_groups <= 8:
            raise ValueError("culture_groups must be in 1..8")
        if not 0.5 < self.river_quantile < 1.0:
            raise ValueError("river_quantile must be in (0.5, 1)")
        if not self.culture_laws or any(
            x not in ("eldest", "partition") for x in self.culture_laws
        ):
            raise ValueError("culture_laws must be a non-empty list of 'eldest' or 'partition'")
        if not self.species_mix or any(w < 0 for w in self.species_mix.values()):
            raise ValueError("species_mix needs at least one species with a weight >= 0")
        if sum(self.species_mix.values()) <= 0:
            raise ValueError("species_mix weights must not all be zero")
        if any(v not in ("male", "female") for v in self.sex_preference.values()):
            raise ValueError("sex_preference values must be 'male' or 'female'")
        merged = default_vocabulary()
        merged.update(self.vocabulary)
        object.__setattr__(self, "vocabulary", merged)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorldConfig:
        known = {f.name for f in dataclasses.fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"unknown config keys: {unknown}")
        return cls(**data)

    def config_hash(self) -> str:
        return hashlib.sha256(dumps(self.to_dict()).encode("utf-8")).hexdigest()

    @property
    def world_id(self) -> str:
        return f"seed-{self.seed}-{self.config_hash()[:8]}"

    def law_for_group(self, group: int) -> str:
        return self.culture_laws[min(group, len(self.culture_laws) - 1)]

    def with_overrides(self, **overrides: Any) -> WorldConfig:
        return dataclasses.replace(self, **overrides)
