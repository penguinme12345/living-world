"""People contracts (Step 2): characters, houses, titles, family trees and chronicle pages.

Additive to the world contracts: schema_version stays ``WORLD_SCHEMA_VERSION`` (1). Stdlib only.

Conventions:

* Ids: characters, houses and titles are separate id spaces. Title ids: holds = province ids
  (0..P-1), then marches, then Crowns. Realm ids are the Step 1 ids (0..R-1, one per founded
  Crown); ``RealmView.title`` is the Crown's title id and ``TitleView.realm`` is a realm id.
  ``WorldInfo.realm_count`` counts independent rulers: one ruler holding two Crowns is one
  realm, so it can be lower than ``len(StateSnapshot.realms)``.
* "Living" means alive *and still in court*. A character who left court
  (``in_court=False``) is no longer simulated: never dies, never marries, is not a house
  member for ``living_members``, heads or extinction, and cannot inherit.
* ``names`` maps ``"kind:id"`` (``"character:12"``, ``"house:3"``, ``"title:205"``,
  ``"province:7"``) to a display name for every id the view references, so a viewer can label
  links without extra calls.
* Ages are whole years at the snapshot turn (or at death).
* Every type validates its fields against its type hints on construction, and round-trips
  through ``to_dict``/``from_dict``; optional fields may be absent from JSON.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass, field
from typing import Any, ClassVar, Final, Union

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

PEOPLE_SCHEMA_VERSION: Final = 1  # equal to WORLD_SCHEMA_VERSION
CHARACTER_VIEW_SCHEMA: Final = "livingworld.character_view"
HOUSE_VIEW_SCHEMA: Final = "livingworld.house_view"
FAMILY_TREE_SCHEMA: Final = "livingworld.family_tree"
CHRONICLE_PAGE_SCHEMA: Final = "livingworld.chronicle_page"
SPECIES_OVERVIEW_SCHEMA: Final = "livingworld.species_overview"
ESSENCE_MAP_SCHEMA: Final = "livingworld.essence_map"

#: The five aptitudes (D-29: aptitudes, not skills). Setting words; vocabulary can rename them.
APTITUDES: Final = ("voice", "steel", "ledger", "shadow", "lore")
TITLE_TIERS: Final = ("hold", "march", "crown")

_NONE = type(None)


def _hints(cls: type) -> dict[str, Any]:
    cached = cls.__dict__.get("_HINTS_CACHE")
    if cached is None:
        cached = typing.get_type_hints(cls)
        type.__setattr__(cls, "_HINTS_CACHE", cached)
    return cached


def _is_union(tp: Any) -> bool:
    return typing.get_origin(tp) in (Union, types.UnionType)


def _check(value: Any, tp: Any, path: str, *, decode: bool) -> Any:
    """Validate ``value`` against hint ``tp``; with ``decode``, build nested records from
    dicts. Returns the (possibly converted) value."""
    if _is_union(tp):
        args = typing.get_args(tp)
        if value is None and _NONE in args:
            return None
        rest = [a for a in args if a is not _NONE]
        if len(rest) != 1:
            raise ContractError(f"{path}: unsupported union")
        return _check(value, rest[0], path, decode=decode)
    origin = typing.get_origin(tp)
    if origin is list:
        (item,) = typing.get_args(tp)
        return [
            _check(x, item, f"{path}[{i}]", decode=decode)
            for i, x in enumerate(check_list(value, path))
        ]
    if origin is dict:
        _, item = typing.get_args(tp)
        mapping = as_mapping(value, path)
        out = {}
        for k, v in mapping.items():
            check_str(k, f"{path} key")
            out[k] = _check(v, item, f"{path}.{k}", decode=decode)
        return out
    if tp is int:
        return check_int(value, path)
    if tp is float:
        return float(check_number(value, path))
    if tp is str:
        return check_str(value, path)
    if tp is bool:
        return check_bool(value, path)
    if tp is GameDate or (isinstance(tp, type) and issubclass(tp, _Record)):
        if isinstance(value, tp):
            return value
        if decode:
            return tp.from_dict(value, path)
        raise ContractError(f"{path}: expected {tp.__name__}")
    raise ContractError(f"{path}: unsupported type {tp!r}")


def _encode(value: Any) -> Any:
    if isinstance(value, list):
        return [_encode(v) for v in value]
    if isinstance(value, dict):
        return {k: _encode(v) for k, v in value.items()}
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return value


class _Record:
    """Hint-driven validation and (de)serialisation for the frozen dataclasses below."""

    SCHEMA: ClassVar[str | None] = None

    def __post_init__(self) -> None:
        name = type(self).__name__
        for f in dataclasses.fields(self):  # type: ignore[arg-type]
            value = getattr(self, f.name)
            checked = _check(value, _hints(type(self))[f.name], f"{name}.{f.name}", decode=False)
            object.__setattr__(self, f.name, checked)  # private copies of lists / dicts
        if self.SCHEMA is not None:
            if self.schema != self.SCHEMA:
                raise ContractError(f"{name}.schema: expected {self.SCHEMA!r}")
            if self.schema_version != PEOPLE_SCHEMA_VERSION:
                raise ContractError(
                    f"{name}.schema_version: this reader understands {PEOPLE_SCHEMA_VERSION}"
                )

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            f.name: _encode(getattr(self, f.name))
            for f in dataclasses.fields(self)  # type: ignore[arg-type]
        }

    @classmethod
    def from_dict(cls, data: Any, path: str | None = None) -> Any:
        path = path or cls.__name__
        d = as_mapping(data, path)
        kwargs = {}
        for f in dataclasses.fields(cls):  # type: ignore[arg-type]
            has_default = (
                f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING
            )
            if f.name not in d:
                if has_default:
                    continue
                get_field(d, f.name, path)  # raises "required field is missing"
            kwargs[f.name] = _check(d[f.name], _hints(cls)[f.name], f"{path}.{f.name}", decode=True)
        return cls(**kwargs)

    def to_json(self, *, indent: int | None = None) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, text: str | bytes) -> Any:
        return cls.from_dict(loads(text))


@dataclass(frozen=True, slots=True, kw_only=True)
class OpinionView(_Record):
    """One stored opinion, decayed to the snapshot turn."""

    toward: int  # character id
    value: int  # current value after decay, -100..100
    reason: str  # passed_over | granted | dispossessed (open)
    reason_text: str  # rendered, e.g. "was passed over in favour of them"
    since_turn: int
    half_life_years: float
    event_id: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillView(_Record):
    """A tiered supernatural skill (D-29). Nothing grants these before Step 4."""

    id: str
    tier: int  # 1..4
    name: str
    theme: str
    acquired_turn: int
    cause_event: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CharacterBrief(_Record):
    """A family-tree node: enough to draw and label a person."""

    id: int
    name: str
    sex: str  # female | male
    house: int | None
    birth_turn: int  # may be negative (born before the world began)
    death_turn: int | None
    father: int | None
    mother: int | None
    spouse: int | None
    primary_title: int | None
    species: str = "human"
    in_court: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class CharacterView(_Record):
    SCHEMA: ClassVar[str | None] = CHARACTER_VIEW_SCHEMA

    id: int
    name: str  # given name only; names["character:<id>"] is the display name (with house)
    sex: str
    house: int | None
    culture: str
    origin: str  # genesis | born | lowborn_spouse | raised
    birth_turn: int
    birth_date: GameDate
    death_turn: int | None
    death_date: GameDate | None
    death_cause: str | None
    alive: bool
    in_court: bool  # False once the character has left court (no longer simulated)
    age: int
    health: int  # 0..100
    illness: str | None
    fertility: float
    aptitudes: dict[str, int]  # voice, steel, ledger, shadow, lore: 0..20
    traits: list[str]
    species: str = "human"  # species id; names["species:<id>"] is its display name
    evolution_stage: int = 0
    supernatural_traits: list[str] = field(default_factory=list)  # empty until Step 4
    skills: list[SkillView] = field(default_factory=list)  # tiered supernatural; empty until Step 4
    essence: float = 0.0  # capacity; species baseline
    essence_now: float = 0.0  # held now, 0..essence; refills from the local spirit (Step 4)
    father: int | None
    mother: int | None
    spouse: int | None
    former_spouses: list[int] = field(default_factory=list)
    children: list[int] = field(default_factory=list)
    titles: list[int] = field(default_factory=list)
    primary_title: int | None = None
    liege: int | None = None  # character id of the liege
    regent: int | None = None  # who governs for this character (a minor)
    wards: list[int] = field(default_factory=list)  # characters this one is regent for
    claims: list[int] = field(default_factory=list)  # title ids
    opinions: list[OpinionView] = field(default_factory=list)
    epithet: str | None = None
    gold: int = 0  # treasury; negative = debt (Step 3a)
    captor: int | None = None  # character holding this one prisoner (Step 3b)
    names: dict[str, str] = field(default_factory=dict)
    schema: str = CHARACTER_VIEW_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class HouseView(_Record):
    SCHEMA: ClassVar[str | None] = HOUSE_VIEW_SCHEMA

    id: int
    name: str  # without the "House" word, e.g. "Varreth"
    founder: int  # the Rootfather / Rootmother
    parent_house: int | None
    seat: int | None  # province id
    origin: str  # genesis | offshoot | raised
    founded_turn: int
    founding_event: int
    head: int | None  # highest-titled (else eldest) living member in court
    living_members: int
    total_members: int
    extinct_turn: int | None
    offshoots: list[int] = field(default_factory=list)
    titles: list[int] = field(default_factory=list)  # titles held by living members
    names: dict[str, str] = field(default_factory=dict)
    schema: str = HOUSE_VIEW_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class TitleView(_Record):
    id: int
    tier: str  # hold | march | crown
    name: str
    province: int | None  # holds only
    holder: int | None
    holder_since_turn: int | None
    liege: int | None  # title id (de facto)
    de_jure_liege: int | None  # title id
    realm: int | None  # realm id (Step 1 id) the title currently belongs to
    law: str  # eldest | partition
    regent: int | None
    claimants: list[int] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class FamilyTree(_Record):
    SCHEMA: ClassVar[str | None] = FAMILY_TREE_SCHEMA

    world_id: str
    focus: int
    house: int | None
    truncated: bool  # True if the up/down limits cut relatives off
    members: list[CharacterBrief] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    schema: str = FAMILY_TREE_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class ChronicleLine(_Record):
    event_id: int
    turn: int
    date: GameDate
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ChroniclePage(_Record):
    SCHEMA: ClassVar[str | None] = CHRONICLE_PAGE_SCHEMA

    world_id: str
    house: int
    lines: list[ChronicleLine] = field(default_factory=list)
    next_after_id: int | None = None
    schema: str = CHRONICLE_PAGE_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class SpeciesStat(_Record):
    """One species at a glance (Step 4a)."""

    species: str  # id; names["species:<id>"] is the display name
    kind: str  # civilised | beast | monster
    alive: int  # named characters alive
    named_total: int  # named characters ever
    share: float  # share of the named characters alive, 0..1
    holds_land: int  # titles held by a member of this species
    wild: int  # wild population (monster crowd tier), summed over provinces
    tribes: int  # chiefs of this species holding land that came from a tribe


@dataclass(frozen=True, slots=True, kw_only=True)
class SpeciesOverview(_Record):
    SCHEMA: ClassVar[str | None] = SPECIES_OVERVIEW_SCHEMA

    world_id: str
    turn: int
    species: list[SpeciesStat] = field(default_factory=list)  # most numerous first
    names: dict[str, str] = field(default_factory=dict)
    schema: str = SPECIES_OVERVIEW_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION


@dataclass(frozen=True, slots=True, kw_only=True)
class EssenceCell(_Record):
    province: int
    spirit: float  # ambient spiritual energy, 0..1 (static for a world)
    wild: dict[str, int] = field(default_factory=dict)  # species id -> wild population


@dataclass(frozen=True, slots=True, kw_only=True)
class EssenceMap(_Record):
    """The spirit field and wild monster populations, per province (Step 4a)."""

    SCHEMA: ClassVar[str | None] = ESSENCE_MAP_SCHEMA

    world_id: str
    turn: int
    cells: list[EssenceCell] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    schema: str = ESSENCE_MAP_SCHEMA
    schema_version: int = PEOPLE_SCHEMA_VERSION
