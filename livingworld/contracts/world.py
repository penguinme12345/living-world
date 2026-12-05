"""World snapshot contracts (schema_version 1, frozen at the end of Step 1).

What viewers get from ``livingworld.api``: static world facts (``WorldInfo``), the static map
(``MapSnapshot``: rasters + province facts + borders) and the dynamic state at a turn
(``StateSnapshot``: owners, development, realms). Stdlib only.

Step 2 added optional fields (no version bump): ``WorldInfo.character_count/house_count``,
``ProvinceState.holder/march/crown/population/unrest``, ``RealmView.title/ruler/house/law``
and ``StateSnapshot.titles``. Realm ids stay the Step 1 ids (one per founded Crown);
``RealmView.title`` is the Crown's title id. ``WorldInfo.realm_count`` counts independent
rulers (one ruler holding two Crowns is one realm). See ``contracts/people.py``.

Conventions:

* Coordinates are grid cells; ``Point`` values are cell centres (``x + 0.5``).
* Rasters are row-major (``index = y * width + x``), little-endian, base64 encoded.
* ``MapSnapshot.province_ids`` uses ``NO_PROVINCE`` (65535) for sea, lakes and unclaimed islets.
* ``turn`` in snapshots is the number of COMPLETED turns; ``date`` is
  ``GameDate.from_turn(turn, first_year)``, i.e. the month the next ``step()`` will run.
* Realm colours are not part of the contract: viewers derive them from the realm id.
"""

from __future__ import annotations

import base64
import sys
from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from livingworld.contracts._json import (
    ContractError,
    JSONValue,
    as_mapping,
    check_bool,
    check_int,
    check_list,
    check_number,
    check_str,
    dumps,
    loads,
)
from livingworld.contracts._json import field as get_field
from livingworld.contracts.events import GameDate
from livingworld.contracts.people import TitleView

WORLD_SCHEMA_VERSION: Final = 1
WORLD_INFO_SCHEMA: Final = "livingworld.world_info"
MAP_SNAPSHOT_SCHEMA: Final = "livingworld.map_snapshot"
STATE_SNAPSHOT_SCHEMA: Final = "livingworld.state_snapshot"

NO_PROVINCE: Final = 65535
RASTER_ENCODING: Final = "base64-le"
_TYPECODES: Final = {"u8": "B", "u16": "H"}
_MAX: Final = {"u8": 255, "u16": 65535}


def _set(obj: object, name: str, value: Any) -> None:
    object.__setattr__(obj, name, value)


def _ints(value: Any, path: str) -> list[int]:
    return [check_int(x, f"{path}[{i}]") for i, x in enumerate(check_list(value, path))]


def _check_header(obj: Any, schema: str, path: str) -> None:
    if check_str(obj.schema, f"{path}.schema") != schema:
        raise ContractError(f"{path}.schema: expected {schema!r}, got {obj.schema!r}")
    if check_int(obj.schema_version, f"{path}.schema_version") != WORLD_SCHEMA_VERSION:
        raise ContractError(
            f"{path}.schema_version: this reader understands {WORLD_SCHEMA_VERSION}, "
            f"got {obj.schema_version}"
        )


def _opt_int(d: Any, key: str, path: str) -> int | None:
    value = get_field(d, key, path, None)
    return None if value is None else check_int(value, f"{path}.{key}")


def _opt_str(d: Any, key: str, path: str) -> str | None:
    value = get_field(d, key, path, None)
    return None if value is None else check_str(value, f"{path}.{key}")


def _header(d: Any, path: str) -> dict[str, Any]:
    return {
        "schema": check_str(get_field(d, "schema", path), f"{path}.schema"),
        "schema_version": check_int(get_field(d, "schema_version", path), f"{path}.schema_version"),
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class Point:
    x: float
    y: float

    def __post_init__(self) -> None:
        _set(self, "x", check_number(self.x, "point.x"))
        _set(self, "y", check_number(self.y, "point.y"))

    def to_dict(self) -> dict[str, JSONValue]:
        return {"x": self.x, "y": self.y}

    @classmethod
    def from_dict(cls, data: Any, path: str = "point") -> Point:
        d = as_mapping(data, path)
        return cls(x=get_field(d, "x", path), y=get_field(d, "y", path))


@dataclass(frozen=True, slots=True, kw_only=True)
class Raster:
    """A ``width`` x ``height`` grid of unsigned ints, row-major, little-endian, base64."""

    width: int
    height: int
    dtype: str  # "u8" | "u16"
    data: str
    encoding: str = RASTER_ENCODING

    def __post_init__(self) -> None:
        check_int(self.width, "raster.width")
        check_int(self.height, "raster.height")
        if self.width <= 0 or self.height <= 0:
            raise ContractError("raster: width and height must be positive")
        if check_str(self.dtype, "raster.dtype") not in _TYPECODES:
            raise ContractError(f"raster.dtype: {self.dtype!r} is not one of {sorted(_TYPECODES)}")
        if check_str(self.encoding, "raster.encoding") != RASTER_ENCODING:
            raise ContractError(f"raster.encoding: only {RASTER_ENCODING!r} is supported")
        check_str(self.data, "raster.data")
        size = array(_TYPECODES[self.dtype]).itemsize
        try:
            n = len(base64.b64decode(self.data, validate=True))
        except ValueError as exc:
            raise ContractError(f"raster.data: not valid base64 ({exc})") from exc
        if n != self.width * self.height * size:
            raise ContractError(
                f"raster.data: {n} bytes, expected {self.width * self.height * size}"
            )

    @classmethod
    def from_values(cls, width: int, height: int, dtype: str, values: Sequence[int]) -> Raster:
        if dtype not in _TYPECODES:
            raise ContractError(f"raster.dtype: {dtype!r} is not one of {sorted(_TYPECODES)}")
        if len(values) != width * height:
            raise ContractError(f"raster: {len(values)} values, expected {width * height}")
        try:
            arr = array(_TYPECODES[dtype], values)
        except (OverflowError, TypeError) as exc:
            raise ContractError(f"raster: values do not fit {dtype} ({exc})") from exc
        if sys.byteorder == "big":
            arr.byteswap()
        return cls(width=width, height=height, dtype=dtype, data=_b64(arr.tobytes()))

    @classmethod
    def from_bytes(cls, width: int, height: int, dtype: str, raw: bytes) -> Raster:
        """From already little-endian bytes (e.g. ``numpy.astype('<u2').tobytes()``)."""
        return cls(width=width, height=height, dtype=dtype, data=_b64(raw))

    def values(self) -> list[int]:
        arr = array(_TYPECODES[self.dtype])
        arr.frombytes(base64.b64decode(self.data))
        if sys.byteorder == "big":
            arr.byteswap()
        return arr.tolist()

    def at(self, x: int, y: int) -> int:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"({x}, {y}) is outside {self.width}x{self.height}")
        return self.values()[y * self.width + x]

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "width": self.width,
            "height": self.height,
            "dtype": self.dtype,
            "encoding": self.encoding,
            "data": self.data,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "raster") -> Raster:
        d = as_mapping(data, path)
        return cls(
            width=check_int(get_field(d, "width", path), f"{path}.width"),
            height=check_int(get_field(d, "height", path), f"{path}.height"),
            dtype=check_str(get_field(d, "dtype", path), f"{path}.dtype"),
            encoding=check_str(get_field(d, "encoding", path), f"{path}.encoding"),
            data=check_str(get_field(d, "data", path), f"{path}.data"),
        )


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


@dataclass(frozen=True, slots=True, kw_only=True)
class Border:
    """A shared border between provinces ``a < b``; ``length`` in cell edges."""

    a: int
    b: int
    length: int
    river_crossing: bool

    def __post_init__(self) -> None:
        if check_int(self.a, "border.a") >= check_int(self.b, "border.b"):
            raise ContractError(f"border: a ({self.a}) must be less than b ({self.b})")
        check_int(self.length, "border.length")
        check_bool(self.river_crossing, "border.river_crossing")

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "a": self.a,
            "b": self.b,
            "length": self.length,
            "river_crossing": self.river_crossing,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "border") -> Border:
        d = as_mapping(data, path)
        return cls(
            a=check_int(get_field(d, "a", path), f"{path}.a"),
            b=check_int(get_field(d, "b", path), f"{path}.b"),
            length=check_int(get_field(d, "length", path), f"{path}.length"),
            river_crossing=check_bool(
                get_field(d, "river_crossing", path), f"{path}.river_crossing"
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ProvinceInfo:
    """Static facts about a province (they never change after worldgen)."""

    id: int
    name: str
    culture: str
    terrain: str
    fertility: float  # 0..1
    elevation: float  # 0..1, mean land elevation
    coastal: bool
    river: bool
    lake: bool
    area_cells: int
    seat: Point
    centroid: Point
    neighbours: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        p = f"province[{self.id!r}]"
        check_int(self.id, f"{p}.id")
        for name in ("name", "culture", "terrain"):
            check_str(getattr(self, name), f"{p}.{name}")
        _set(self, "fertility", check_number(self.fertility, f"{p}.fertility"))
        _set(self, "elevation", check_number(self.elevation, f"{p}.elevation"))
        for name in ("coastal", "river", "lake"):
            check_bool(getattr(self, name), f"{p}.{name}")
        check_int(self.area_cells, f"{p}.area_cells")
        for name in ("seat", "centroid"):
            if not isinstance(getattr(self, name), Point):
                raise ContractError(f"{p}.{name}: expected Point")
        _set(self, "neighbours", _ints(self.neighbours, f"{p}.neighbours"))

    def to_dict(self) -> dict[str, JSONValue]:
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
            "seat": self.seat.to_dict(),
            "centroid": self.centroid.to_dict(),
            "neighbours": list(self.neighbours),
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "province") -> ProvinceInfo:
        d = as_mapping(data, path)

        def g(key: str) -> Any:
            return get_field(d, key, path)

        return cls(
            id=check_int(g("id"), f"{path}.id"),
            name=check_str(g("name"), f"{path}.name"),
            culture=check_str(g("culture"), f"{path}.culture"),
            terrain=check_str(g("terrain"), f"{path}.terrain"),
            fertility=check_number(g("fertility"), f"{path}.fertility"),
            elevation=check_number(g("elevation"), f"{path}.elevation"),
            coastal=check_bool(g("coastal"), f"{path}.coastal"),
            river=check_bool(g("river"), f"{path}.river"),
            lake=check_bool(g("lake"), f"{path}.lake"),
            area_cells=check_int(g("area_cells"), f"{path}.area_cells"),
            seat=Point.from_dict(g("seat"), f"{path}.seat"),
            centroid=Point.from_dict(g("centroid"), f"{path}.centroid"),
            neighbours=_ints(get_field(d, "neighbours", path, []), f"{path}.neighbours"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class WorldInfo:
    world_id: str
    seed: int
    engine_version: str
    generator_version: int
    config_hash: str
    map_hash: str
    first_year: int
    turns_per_year: int
    turn: int
    date: GameDate
    last_event_id: int
    province_count: int
    realm_count: int  # independent rulers
    vocabulary: dict[str, str] = field(default_factory=dict)
    character_count: int = 0  # living characters in court
    house_count: int = 0  # houses with living members in court
    schema: str = WORLD_INFO_SCHEMA
    schema_version: int = WORLD_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _check_header(self, WORLD_INFO_SCHEMA, "world_info")
        for name in ("world_id", "engine_version", "config_hash", "map_hash"):
            check_str(getattr(self, name), f"world_info.{name}")
        for name in (
            "seed",
            "generator_version",
            "first_year",
            "turns_per_year",
            "turn",
            "last_event_id",
            "province_count",
            "realm_count",
            "character_count",
            "house_count",
        ):
            check_int(getattr(self, name), f"world_info.{name}")
        if not isinstance(self.date, GameDate):
            raise ContractError("world_info.date: expected GameDate")
        if type(self.vocabulary) is not dict:
            raise ContractError("world_info.vocabulary: expected an object")
        for k, v in self.vocabulary.items():
            check_str(k, "world_info.vocabulary key")
            check_str(v, f"world_info.vocabulary.{k}")
        _set(self, "vocabulary", dict(self.vocabulary))

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "world_id": self.world_id,
            "seed": self.seed,
            "engine_version": self.engine_version,
            "generator_version": self.generator_version,
            "config_hash": self.config_hash,
            "map_hash": self.map_hash,
            "first_year": self.first_year,
            "turns_per_year": self.turns_per_year,
            "turn": self.turn,
            "date": self.date.to_dict(),
            "last_event_id": self.last_event_id,
            "province_count": self.province_count,
            "realm_count": self.realm_count,
            "vocabulary": dict(self.vocabulary),
            "character_count": self.character_count,
            "house_count": self.house_count,
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Any, path: str = "world_info") -> WorldInfo:
        d = as_mapping(data, path)
        ints = {
            k: check_int(get_field(d, k, path), f"{path}.{k}")
            for k in (
                "seed",
                "generator_version",
                "first_year",
                "turns_per_year",
                "turn",
                "last_event_id",
                "province_count",
                "realm_count",
            )
        }
        strs = {
            k: check_str(get_field(d, k, path), f"{path}.{k}")
            for k in ("world_id", "engine_version", "config_hash", "map_hash")
        }
        return cls(
            **_header(d, path),
            **ints,
            **strs,
            date=GameDate.from_dict(get_field(d, "date", path), f"{path}.date"),
            vocabulary=dict(as_mapping(get_field(d, "vocabulary", path, {}), f"{path}.vocabulary")),
            character_count=check_int(
                get_field(d, "character_count", path, 0), f"{path}.character_count"
            ),
            house_count=check_int(get_field(d, "house_count", path, 0), f"{path}.house_count"),
        )

    @classmethod
    def from_json(cls, text: str | bytes) -> WorldInfo:
        return cls.from_dict(loads(text))


@dataclass(frozen=True, slots=True, kw_only=True)
class MapSnapshot:
    world_id: str
    map_hash: str
    width: int
    height: int
    terrain_legend: list[str]
    terrain: Raster  # u8, index into terrain_legend
    province_ids: Raster  # u16, NO_PROVINCE = none
    water: Raster  # u8: 0 land, 1 sea, 2 lake
    rivers: Raster  # u8: 0/1
    provinces: list[ProvinceInfo] = field(default_factory=list)
    borders: list[Border] = field(default_factory=list)
    schema: str = MAP_SNAPSHOT_SCHEMA
    schema_version: int = WORLD_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _check_header(self, MAP_SNAPSHOT_SCHEMA, "map")
        check_str(self.world_id, "map.world_id")
        check_str(self.map_hash, "map.map_hash")
        check_int(self.width, "map.width")
        check_int(self.height, "map.height")
        for i, t in enumerate(check_list(self.terrain_legend, "map.terrain_legend")):
            check_str(t, f"map.terrain_legend[{i}]")
        for name, dtype in (("terrain", "u8"), ("province_ids", "u16"), ("water", "u8"),
                            ("rivers", "u8")):  # fmt: skip
            r = getattr(self, name)
            if not isinstance(r, Raster):
                raise ContractError(f"map.{name}: expected Raster")
            if (r.width, r.height, r.dtype) != (self.width, self.height, dtype):
                raise ContractError(f"map.{name}: expected {self.width}x{self.height} {dtype}")
        for i, p in enumerate(check_list(self.provinces, "map.provinces")):
            if not isinstance(p, ProvinceInfo):
                raise ContractError(f"map.provinces[{i}]: expected ProvinceInfo")
        for i, b in enumerate(check_list(self.borders, "map.borders")):
            if not isinstance(b, Border):
                raise ContractError(f"map.borders[{i}]: expected Border")
        _set(self, "terrain_legend", list(self.terrain_legend))
        _set(self, "provinces", list(self.provinces))
        _set(self, "borders", list(self.borders))

    def province_at(self, x: int, y: int) -> int | None:
        """Province id at cell (x, y), or None for sea / lake / unclaimed land."""
        pid = self.province_ids.at(x, y)
        return None if pid == NO_PROVINCE else pid

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "world_id": self.world_id,
            "map_hash": self.map_hash,
            "width": self.width,
            "height": self.height,
            "terrain_legend": list(self.terrain_legend),
            "terrain": self.terrain.to_dict(),
            "province_ids": self.province_ids.to_dict(),
            "water": self.water.to_dict(),
            "rivers": self.rivers.to_dict(),
            "provinces": [p.to_dict() for p in self.provinces],
            "borders": [b.to_dict() for b in self.borders],
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Any, path: str = "map") -> MapSnapshot:
        d = as_mapping(data, path)
        return cls(
            **_header(d, path),
            world_id=check_str(get_field(d, "world_id", path), f"{path}.world_id"),
            map_hash=check_str(get_field(d, "map_hash", path), f"{path}.map_hash"),
            width=check_int(get_field(d, "width", path), f"{path}.width"),
            height=check_int(get_field(d, "height", path), f"{path}.height"),
            terrain_legend=[
                check_str(x, f"{path}.terrain_legend[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "terrain_legend", path), f"{path}.terrain_legend")
                )
            ],
            terrain=Raster.from_dict(get_field(d, "terrain", path), f"{path}.terrain"),
            province_ids=Raster.from_dict(
                get_field(d, "province_ids", path), f"{path}.province_ids"
            ),
            water=Raster.from_dict(get_field(d, "water", path), f"{path}.water"),
            rivers=Raster.from_dict(get_field(d, "rivers", path), f"{path}.rivers"),
            provinces=[
                ProvinceInfo.from_dict(x, f"{path}.provinces[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "provinces", path), f"{path}.provinces")
                )
            ],
            borders=[
                Border.from_dict(x, f"{path}.borders[{i}]")
                for i, x in enumerate(check_list(get_field(d, "borders", path), f"{path}.borders"))
            ],
        )

    @classmethod
    def from_json(cls, text: str | bytes) -> MapSnapshot:
        return cls.from_dict(loads(text))


@dataclass(frozen=True, slots=True, kw_only=True)
class ProvinceState:
    id: int
    owner: int | None  # realm id
    development: int  # 1..10
    holder: int | None = None  # character holding the hold
    march: int | None = None  # title id of the March this hold sits under (de facto)
    crown: int | None = None  # title id of the Crown at the top of the liege chain
    population: int = 0
    unrest: float = 0.0  # 0..1
    devastation: float = 0.0  # 0..1, war damage; hurts growth, tax and manpower (Step 3a)
    manpower: int = 0  # men available to be levied (Step 3a)
    occupier: int | None = None  # realm id whose army occupies the province (Step 3b)
    buildings: list[str] = field(default_factory=list)  # Step 3a

    def __post_init__(self) -> None:
        check_int(self.id, "province_state.id")
        _set(self, "devastation", float(check_number(self.devastation, "province.devastation")))
        check_int(self.manpower, f"province_state[{self.id}].manpower")
        if self.occupier is not None:
            check_int(self.occupier, f"province_state[{self.id}].occupier")
        _set(self, "buildings", list(check_list(self.buildings, "province.buildings")))
        for name in ("owner", "holder", "march", "crown"):
            if getattr(self, name) is not None:
                check_int(getattr(self, name), f"province_state[{self.id}].{name}")
        check_int(self.development, f"province_state[{self.id}].development")
        check_int(self.population, f"province_state[{self.id}].population")
        _set(self, "unrest", float(check_number(self.unrest, f"province_state[{self.id}].unrest")))

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "id": self.id,
            "owner": self.owner,
            "development": self.development,
            "holder": self.holder,
            "march": self.march,
            "crown": self.crown,
            "population": self.population,
            "unrest": self.unrest,
            "devastation": self.devastation,
            "manpower": self.manpower,
            "occupier": self.occupier,
            "buildings": list(self.buildings),
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "province_state") -> ProvinceState:
        d = as_mapping(data, path)

        def opt(key: str) -> int | None:
            value = get_field(d, key, path, None)
            return None if value is None else check_int(value, f"{path}.{key}")

        return cls(
            id=check_int(get_field(d, "id", path), f"{path}.id"),
            owner=opt("owner"),
            development=check_int(get_field(d, "development", path), f"{path}.development"),
            holder=opt("holder"),
            march=opt("march"),
            crown=opt("crown"),
            population=check_int(get_field(d, "population", path, 0), f"{path}.population"),
            unrest=check_number(get_field(d, "unrest", path, 0.0), f"{path}.unrest"),
            devastation=check_number(get_field(d, "devastation", path, 0.0), f"{path}.devastation"),
            manpower=check_int(get_field(d, "manpower", path, 0), f"{path}.manpower"),
            occupier=opt("occupier"),
            buildings=[
                check_str(b, f"{path}.buildings[]")
                for b in check_list(get_field(d, "buildings", path, []), f"{path}.buildings")
            ],
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RealmView:
    id: int
    name: str
    tier: str  # "crown" in Step 1; open string
    capital: int  # province id
    province_count: int
    founded_turn: int
    title: int | None = None  # the Crown's title id
    ruler: int | None = None  # character id
    house: int | None = None  # the ruler's house
    law: str | None = None  # succession law of the primary title
    treasury: int = 0  # the ruler's gold; negative = debt (Step 3a)
    income: int = 0  # the ruler's yearly income estimate (Step 3a)
    debt: int = 0  # the ruler's outstanding loans, principal (Step 3a)
    manpower: int = 0  # men available to be levied in the realm (Step 3a)
    army_strength: int = 0  # soldiers under arms (Step 3b)
    at_war: list[int] = field(default_factory=list)  # ids of active wars (Step 3b)
    war_weariness: float = 0.0  # 0..1 (Step 3b)
    allies: list[int] = field(default_factory=list)  # realm ids of allied realms (Step 3c)

    def __post_init__(self) -> None:
        for name in ("treasury", "income", "debt", "manpower", "army_strength"):
            check_int(getattr(self, name), f"realm[{self.id}].{name}")
        _set(self, "at_war", [check_int(x, "realm.at_war[]") for x in self.at_war])
        _set(self, "allies", [check_int(x, "realm.allies[]") for x in self.allies])
        _set(self, "war_weariness", float(check_number(self.war_weariness, "realm.war_weariness")))
        check_int(self.id, "realm.id")
        check_str(self.name, f"realm[{self.id}].name")
        check_str(self.tier, f"realm[{self.id}].tier")
        for name in ("capital", "province_count", "founded_turn"):
            check_int(getattr(self, name), f"realm[{self.id}].{name}")
        for name in ("title", "ruler", "house"):
            if getattr(self, name) is not None:
                check_int(getattr(self, name), f"realm[{self.id}].{name}")
        if self.law is not None:
            check_str(self.law, f"realm[{self.id}].law")

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "id": self.id,
            "name": self.name,
            "tier": self.tier,
            "capital": self.capital,
            "province_count": self.province_count,
            "founded_turn": self.founded_turn,
            "title": self.title,
            "ruler": self.ruler,
            "house": self.house,
            "law": self.law,
            "treasury": self.treasury,
            "income": self.income,
            "debt": self.debt,
            "manpower": self.manpower,
            "army_strength": self.army_strength,
            "at_war": list(self.at_war),
            "war_weariness": self.war_weariness,
            "allies": list(self.allies),
        }

    @classmethod
    def from_dict(cls, data: Any, path: str = "realm") -> RealmView:
        d = as_mapping(data, path)
        return cls(
            id=check_int(get_field(d, "id", path), f"{path}.id"),
            name=check_str(get_field(d, "name", path), f"{path}.name"),
            tier=check_str(get_field(d, "tier", path), f"{path}.tier"),
            capital=check_int(get_field(d, "capital", path), f"{path}.capital"),
            province_count=check_int(
                get_field(d, "province_count", path), f"{path}.province_count"
            ),
            founded_turn=check_int(get_field(d, "founded_turn", path), f"{path}.founded_turn"),
            title=_opt_int(d, "title", path),
            ruler=_opt_int(d, "ruler", path),
            house=_opt_int(d, "house", path),
            law=_opt_str(d, "law", path),
            treasury=check_int(get_field(d, "treasury", path, 0), f"{path}.treasury"),
            income=check_int(get_field(d, "income", path, 0), f"{path}.income"),
            debt=check_int(get_field(d, "debt", path, 0), f"{path}.debt"),
            manpower=check_int(get_field(d, "manpower", path, 0), f"{path}.manpower"),
            army_strength=check_int(
                get_field(d, "army_strength", path, 0), f"{path}.army_strength"
            ),
            at_war=[
                check_int(x, f"{path}.at_war[]")
                for x in check_list(get_field(d, "at_war", path, []), f"{path}.at_war")
            ],
            war_weariness=check_number(
                get_field(d, "war_weariness", path, 0.0), f"{path}.war_weariness"
            ),
            allies=[
                check_int(x, f"{path}.allies[]")
                for x in check_list(get_field(d, "allies", path, []), f"{path}.allies")
            ],
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class StateSnapshot:
    world_id: str
    turn: int
    date: GameDate
    last_event_id: int
    provinces: list[ProvinceState] = field(default_factory=list)
    realms: list[RealmView] = field(default_factory=list)
    titles: list[TitleView] = field(default_factory=list)
    schema: str = STATE_SNAPSHOT_SCHEMA
    schema_version: int = WORLD_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _check_header(self, STATE_SNAPSHOT_SCHEMA, "state")
        check_str(self.world_id, "state.world_id")
        check_int(self.turn, "state.turn")
        check_int(self.last_event_id, "state.last_event_id")
        if not isinstance(self.date, GameDate):
            raise ContractError("state.date: expected GameDate")
        for i, p in enumerate(check_list(self.provinces, "state.provinces")):
            if not isinstance(p, ProvinceState):
                raise ContractError(f"state.provinces[{i}]: expected ProvinceState")
        for i, r in enumerate(check_list(self.realms, "state.realms")):
            if not isinstance(r, RealmView):
                raise ContractError(f"state.realms[{i}]: expected RealmView")
        for i, t in enumerate(check_list(self.titles, "state.titles")):
            if not isinstance(t, TitleView):
                raise ContractError(f"state.titles[{i}]: expected TitleView")
        _set(self, "provinces", list(self.provinces))
        _set(self, "realms", list(self.realms))
        _set(self, "titles", list(self.titles))

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "world_id": self.world_id,
            "turn": self.turn,
            "date": self.date.to_dict(),
            "last_event_id": self.last_event_id,
            "provinces": [p.to_dict() for p in self.provinces],
            "realms": [r.to_dict() for r in self.realms],
            "titles": [t.to_dict() for t in self.titles],
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Any, path: str = "state") -> StateSnapshot:
        d = as_mapping(data, path)
        return cls(
            **_header(d, path),
            world_id=check_str(get_field(d, "world_id", path), f"{path}.world_id"),
            turn=check_int(get_field(d, "turn", path), f"{path}.turn"),
            date=GameDate.from_dict(get_field(d, "date", path), f"{path}.date"),
            last_event_id=check_int(get_field(d, "last_event_id", path), f"{path}.last_event_id"),
            provinces=[
                ProvinceState.from_dict(x, f"{path}.provinces[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "provinces", path), f"{path}.provinces")
                )
            ],
            realms=[
                RealmView.from_dict(x, f"{path}.realms[{i}]")
                for i, x in enumerate(check_list(get_field(d, "realms", path), f"{path}.realms"))
            ],
            titles=[
                TitleView.from_dict(x, f"{path}.titles[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "titles", path, []), f"{path}.titles")
                )
            ],
        )

    @classmethod
    def from_json(cls, text: str | bytes) -> StateSnapshot:
        return cls.from_dict(loads(text))
