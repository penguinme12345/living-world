"""Internal world state (not a contract; ``livingworld.api`` converts it to contract types).

Only reducers (``engine/reducers.py``) change the dynamic fields, and only when an event is
emitted. Static data is read-only: grid arrays are made non-writeable and a province's facts
live in a frozen :class:`ProvinceStatic` (``Province`` exposes them as read-only properties).
Everything is indexed by id in lists; nothing iterates sets or dicts when hashing.
"""

from __future__ import annotations

import hashlib
import operator
from dataclasses import dataclass, field, fields
from typing import Any

import numpy as np

from livingworld.contracts import dumps
from livingworld.engine.config import WorldConfig
from livingworld.engine.people.state import PeopleState
from livingworld.engine.politics.state import PoliticsState

GRID_ARRAYS = (
    "elevation",
    "water",
    "river",
    "flow",
    "moisture",
    "fertility",
    "terrain",
    "province",
)
GRID_DTYPES = {
    "elevation": "<f4",
    "water": "u1",
    "river": "u1",
    "flow": "<f4",
    "moisture": "<f4",
    "fertility": "<f4",
    "terrain": "u1",
    "province": "<u2",
}


@dataclass(frozen=True)
class Grid:
    """Static raster fields, fixed after worldgen."""

    width: int
    height: int
    sea_level: float
    elevation: np.ndarray
    water: np.ndarray  # 0 land, 1 sea, 2 lake
    river: np.ndarray  # 0/1
    flow: np.ndarray
    moisture: np.ndarray
    fertility: np.ndarray
    terrain: np.ndarray  # index into TERRAIN_LEGEND
    province: np.ndarray  # 65535 = none

    def __post_init__(self) -> None:
        for name in GRID_ARRAYS:
            getattr(self, name).flags.writeable = False  # static after worldgen

    def arrays(self) -> dict[str, np.ndarray]:
        return {name: getattr(self, name) for name in GRID_ARRAYS}


@dataclass(frozen=True, slots=True)
class ProvinceStatic:
    """A province's facts from worldgen. Never change after worldgen."""

    id: int
    name: str
    culture: str
    terrain: str
    fertility: float
    elevation: float
    coastal: bool
    river: bool
    lake: bool
    area_cells: int
    seat: tuple[int, int]
    centroid: tuple[float, float]
    neighbours: tuple[int, ...]
    island: bool

    def static_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "culture": self.culture,
            "terrain": self.terrain,
            "fertility": self.fertility,
            "elevation": self.elevation,
            "coastal": self.coastal,
            "river": self.river,
            "lake": self.lake,
            "area_cells": self.area_cells,
            "seat": list(self.seat),
            "centroid": list(self.centroid),
            "neighbours": list(self.neighbours),
            "island": self.island,
            "initial_development": None,  # filled by World.static_dict
        }


STATIC_PROVINCE_FIELDS: tuple[str, ...] = tuple(f.name for f in fields(ProvinceStatic))


class Province:
    """Frozen static facts (``static``, also readable as ``p.name``, ``p.fertility`` ...) plus
    the dynamic fields ``development`` and ``owner``, which only reducers assign. Assigning a
    static attribute raises ``AttributeError``."""

    __slots__ = (
        "buildings",
        "dev_mark",
        "devastation",
        "development",
        "manpower",
        "occupier",
        "owner",
        "population",
        "pressure",
        "static",
        "unrest",
        "unrest_level",
        "wild",
    )

    # Read-only views of the static facts; set below for every ProvinceStatic field.
    id: int
    name: str
    culture: str
    terrain: str
    fertility: float
    elevation: float
    coastal: bool
    river: bool
    lake: bool
    area_cells: int
    seat: tuple[int, int]
    centroid: tuple[float, float]
    neighbours: tuple[int, ...]
    island: bool

    def __init__(
        self,
        *,
        development: int,
        owner: int | None = None,
        static: ProvinceStatic | None = None,
        **facts: Any,
    ) -> None:
        self.static = static if static is not None else ProvinceStatic(**facts)
        self.development = development
        self.owner = owner
        self.population = 0  # crowd tier (Step 2); set by the world.created reducer
        self.unrest = 0.0
        self.unrest_level = 0  # 0, 1 (>= 0.5), 2 (>= 0.8): what province.unrest_rose announced
        self.pressure = 0.0  # unrest pressure gathered since the last tally (holder changes)
        self.dev_mark = development  # development at the last tally
        self.devastation = 0.0  # war damage 0..1 (Step 3)
        self.manpower = 0  # men available to levy (Step 3)
        self.occupier: int | None = None  # realm id whose army occupies it (Step 3b)
        self.buildings: list[str] = []  # Step 3a
        self.wild: dict[str, int] = {}  # Step 4: wild monster populations (crowd tier)

    def static_dict(self) -> dict[str, Any]:
        return self.static.static_dict()

    def __repr__(self) -> str:
        return (
            f"Province(id={self.static.id}, name={self.static.name!r}, "
            f"development={self.development}, owner={self.owner})"
        )


for _name in STATIC_PROVINCE_FIELDS:
    setattr(Province, _name, property(operator.attrgetter(f"static.{_name}")))
del _name


@dataclass
class Realm:
    id: int
    name: str
    tier: str
    capital: int
    founded_turn: int
    founding_event: int
    title: int | None = None  # the Crown's title id (Step 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tier": self.tier,
            "capital": self.capital,
            "founded_turn": self.founded_turn,
            "founding_event": self.founding_event,
            "title": self.title,
        }


@dataclass(frozen=True)
class Border:
    a: int
    b: int
    length: int
    river_crossing: bool


@dataclass
class World:
    config: WorldConfig
    grid: Grid
    provinces: list[Province]
    borders: list[Border]
    cultures: list[str]
    initial_development: list[int]
    map_hash: str
    realms: list[Realm] = field(default_factory=list)
    people: PeopleState = field(default_factory=PeopleState)
    politics: PoliticsState = field(default_factory=PoliticsState)
    turn: int = 0  # completed turns; the next step() runs this turn index
    next_event_id: int = 1

    def dynamic_dict(self) -> dict[str, Any]:
        return {
            "turn": self.turn,
            "next_event_id": self.next_event_id,
            "provinces": [
                [p.id, p.development, p.owner, p.population, p.unrest, p.unrest_level,
                 p.pressure, p.dev_mark, p.devastation, p.manpower, p.occupier,
                 list(p.buildings), dict(sorted(p.wild.items()))]
                for p in self.provinces
            ],
            "realms": [r.to_dict() for r in self.realms],
            "people": self.people.to_dict(),
            "politics": self.politics.to_dict(),
        }  # fmt: skip

    def state_hash(self) -> str:
        payload = {"map_hash": self.map_hash, **self.dynamic_dict()}
        return hashlib.sha256(dumps(payload).encode("utf-8")).hexdigest()

    def static_dict(self) -> dict[str, Any]:
        return static_payload(self.grid, self.provinces, self.borders, self.cultures,
                              self.initial_development)  # fmt: skip


def static_payload(
    grid: Grid,
    provinces: list[Province],
    borders: list[Border],
    cultures: list[str],
    initial_development: list[int],
) -> dict[str, Any]:
    provs = []
    for p, dev in zip(provinces, initial_development, strict=True):
        d = p.static_dict()
        d["initial_development"] = dev
        provs.append(d)
    return {
        "sea_level": grid.sea_level,
        "provinces": provs,
        "borders": [[b.a, b.b, b.length, b.river_crossing] for b in borders],
        "cultures": list(cultures),
    }


def compute_map_hash(grid: Grid, static: dict[str, Any]) -> str:
    h = hashlib.sha256()
    h.update(f"{grid.width}x{grid.height}".encode())
    for name in GRID_ARRAYS:
        arr = np.ascontiguousarray(getattr(grid, name).astype(GRID_DTYPES[name], copy=False))
        h.update(name.encode())
        h.update(arr.tobytes())
    h.update(dumps(static).encode("utf-8"))
    return h.hexdigest()
