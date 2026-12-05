"""Event-record contract, FROZEN at schema_version 1 (Step 1; draft 0 had the same fields).

The event log is the objective truth (D-03). These are the shapes viewers receive; the engine's
SQLite layout is internal and may differ.

Rules fixed at the freeze:

* ``id``: contiguous from 1 within a world, strictly increasing in emit order, never reused.
* ``turn``: 0-based monthly turn. ``date`` is derived: ``GameDate.from_turn(turn, first_year)``
  where ``first_year`` comes from the world (``WorldInfo.first_year``).
* ``details`` hold ids, not names, except that the event which creates an entity may carry
  its initial name (e.g. ``realm.founded`` has ``details.name``); later renames are their own
  events. ``caused_by`` holds ids of earlier events only.
* ``summary`` is a template key plus params; ``text`` is OPTIONAL and computed on read (the api
  renders it from the summary templates). It is never stored as truth; writers may leave it null
  and readers must not rely on it.

Planned non-breaking additions: ``known_by`` (Step 3e/4), ``importance`` (Step 5), ``tags``,
``effects`` (forward links computed on read).
"""

from __future__ import annotations

import copy
import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any, Final

from livingworld.contracts._json import (
    MAX_SAFE_INT,
    ContractError,
    JSONValue,
    as_mapping,
    check_int,
    check_json_dict,
    check_list,
    check_opt_str,
    check_str,
    dumps,
    ensure_json_safe,
    loads,
)
from livingworld.contracts._json import field as get_field

EVENT_SCHEMA_VERSION: Final = 1
MONTHS_PER_YEAR: Final = 12

#: Dotted snake_case "domain.verb", at least two parts, e.g. "character.death".
EVENT_TYPE_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")

# Open sets: values used today. Readers must display unknown strings as-is.
ENTITY_KINDS: Final = (
    "world",
    "province",
    "realm",
    "title",
    "house",
    "character",
    "army",
    "settlement",
    "document",
    "war",
    "scheme",
    "faction",
    "alliance",
    "secret",
    "loan",
    "crisis",
    "uprising",
)
VISIBILITIES: Final = ("public", "private", "secret")


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityRef:
    """Reference to an entity. Ids are unique per kind; names are never part of a ref."""

    kind: str
    id: int

    def __post_init__(self) -> None:
        check_str(self.kind, "kind")
        check_int(self.id, "id")

    def to_dict(self) -> dict[str, JSONValue]:
        return {"kind": self.kind, "id": self.id}

    @classmethod
    def from_dict(cls, data: Any, path: str = "ref") -> EntityRef:
        d = as_mapping(data, path)
        return cls(
            kind=check_str(get_field(d, "kind", path), f"{path}.kind"),
            id=check_int(get_field(d, "id", path), f"{path}.id"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ActorRef:
    """An entity taking part in an event, with its role (e.g. "subject", "victim", "witness")."""

    kind: str
    id: int
    role: str

    def __post_init__(self) -> None:
        check_str(self.kind, "kind")
        check_int(self.id, "id")
        check_str(self.role, "role")

    @property
    def ref(self) -> EntityRef:
        return EntityRef(kind=self.kind, id=self.id)

    def to_dict(self) -> dict[str, JSONValue]:
        return {"kind": self.kind, "id": self.id, "role": self.role}

    @classmethod
    def from_dict(cls, data: Any, path: str = "actor") -> ActorRef:
        d = as_mapping(data, path)
        return cls(
            kind=check_str(get_field(d, "kind", path), f"{path}.kind"),
            id=check_int(get_field(d, "id", path), f"{path}.id"),
            role=check_str(get_field(d, "role", path), f"{path}.role"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class GameDate:
    """In-world date. ``month`` is 1..12."""

    year: int
    month: int

    def __post_init__(self) -> None:
        check_int(self.year, "date.year")
        if not 1 <= check_int(self.month, "date.month") <= MONTHS_PER_YEAR:
            raise ContractError(f"date.month: {self.month} is not in 1..{MONTHS_PER_YEAR}")

    @classmethod
    def from_turn(cls, turn: int, *, first_year: int = 1) -> GameDate:
        """Date of a 0-based monthly turn; turn 0 is month 1 of ``first_year``."""
        return cls(year=first_year + turn // MONTHS_PER_YEAR, month=turn % MONTHS_PER_YEAR + 1)

    def to_dict(self) -> dict[str, JSONValue]:
        return {"year": self.year, "month": self.month}

    @classmethod
    def from_dict(cls, data: Any, path: str = "date") -> GameDate:
        d = as_mapping(data, path)
        return cls(
            year=check_int(get_field(d, "year", path), f"{path}.year"),
            month=check_int(get_field(d, "month", path), f"{path}.month"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class Summary:
    """Template key plus parameters. Text is rendered when read, never stored as truth."""

    key: str
    params: dict[str, JSONValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        check_str(self.key, "summary.key")
        # Records never change after construction: keep a private copy of mutable input.
        object.__setattr__(
            self, "params", copy.deepcopy(check_json_dict(self.params, "summary.params"))
        )

    def to_dict(self) -> dict[str, JSONValue]:
        return {"key": self.key, "params": copy.deepcopy(self.params)}

    @classmethod
    def from_dict(cls, data: Any, path: str = "summary") -> Summary:
        d = as_mapping(data, path)
        return cls(
            key=check_str(get_field(d, "key", path), f"{path}.key"),
            params=check_json_dict(get_field(d, "params", path, {}), f"{path}.params"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class EventRecord:
    id: int
    turn: int
    date: GameDate
    type: str
    system: str
    actors: list[ActorRef] = field(default_factory=list)
    place: EntityRef | None = None
    details: dict[str, JSONValue] = field(default_factory=dict)
    caused_by: list[int] = field(default_factory=list)
    summary: Summary | None = None
    visibility: str = "public"
    text: str | None = None
    schema_version: int = EVENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        p = f"event[{self.id!r}]"
        if check_int(self.schema_version, f"{p}.schema_version") != EVENT_SCHEMA_VERSION:
            raise ContractError(
                f"{p}.schema_version: this reader understands {EVENT_SCHEMA_VERSION}, "
                f"got {self.schema_version}"
            )
        if not 0 <= check_int(self.id, f"{p}.id") <= MAX_SAFE_INT:
            raise ContractError(f"{p}.id: must be in 0..2**53-1")
        if check_int(self.turn, f"{p}.turn") < 0:
            raise ContractError(f"{p}.turn: must be >= 0")
        if not isinstance(self.date, GameDate):
            raise ContractError(f"{p}.date: expected GameDate")
        if not EVENT_TYPE_PATTERN.match(check_str(self.type, f"{p}.type")):
            raise ContractError(f"{p}.type: {self.type!r} is not dotted snake_case 'domain.verb'")
        check_str(self.system, f"{p}.system")
        for i, a in enumerate(check_list(self.actors, f"{p}.actors")):
            if not isinstance(a, ActorRef):
                raise ContractError(f"{p}.actors[{i}]: expected ActorRef")
        if self.place is not None and not isinstance(self.place, EntityRef):
            raise ContractError(f"{p}.place: expected EntityRef or None")
        check_json_dict(self.details, f"{p}.details")
        # Records never change after construction: keep private copies of mutable input.
        object.__setattr__(self, "actors", list(self.actors))
        object.__setattr__(self, "details", copy.deepcopy(self.details))
        object.__setattr__(self, "caused_by", list(self.caused_by))
        for i, cause in enumerate(check_list(self.caused_by, f"{p}.caused_by")):
            if check_int(cause, f"{p}.caused_by[{i}]") >= self.id or cause < 0:
                raise ContractError(f"{p}.caused_by[{i}]: {cause} is not an earlier event id")
        if self.summary is not None and not isinstance(self.summary, Summary):
            raise ContractError(f"{p}.summary: expected Summary or None")
        check_str(self.visibility, f"{p}.visibility")
        if self.text is not None:
            check_str(self.text, f"{p}.text")

    def with_text(self, text: str | None) -> EventRecord:
        """Copy with the read-time ``text`` filled in (or cleared)."""
        return dataclasses.replace(self, text=text)

    def to_dict(self) -> dict[str, JSONValue]:
        data: dict[str, JSONValue] = {
            "schema_version": self.schema_version,
            "id": self.id,
            "turn": self.turn,
            "date": self.date.to_dict(),
            "type": self.type,
            "system": self.system,
            "actors": [a.to_dict() for a in self.actors],
            "place": None if self.place is None else self.place.to_dict(),
            "details": copy.deepcopy(self.details),
            "caused_by": list(self.caused_by),
            "summary": None if self.summary is None else self.summary.to_dict(),
            "visibility": self.visibility,
            "text": self.text,
        }
        ensure_json_safe(data)
        return data

    @classmethod
    def from_dict(cls, data: Any, path: str = "event") -> EventRecord:
        d = as_mapping(data, path)
        raw_place = get_field(d, "place", path, None)
        raw_summary = get_field(d, "summary", path, None)
        return cls(
            schema_version=check_int(
                get_field(d, "schema_version", path), f"{path}.schema_version"
            ),
            id=check_int(get_field(d, "id", path), f"{path}.id"),
            turn=check_int(get_field(d, "turn", path), f"{path}.turn"),
            date=GameDate.from_dict(get_field(d, "date", path), f"{path}.date"),
            type=check_str(get_field(d, "type", path), f"{path}.type"),
            system=check_str(get_field(d, "system", path), f"{path}.system"),
            actors=[
                ActorRef.from_dict(x, f"{path}.actors[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "actors", path, []), f"{path}.actors")
                )
            ],
            place=None if raw_place is None else EntityRef.from_dict(raw_place, f"{path}.place"),
            details=check_json_dict(get_field(d, "details", path, {}), f"{path}.details"),
            caused_by=[
                check_int(x, f"{path}.caused_by[{i}]")
                for i, x in enumerate(
                    check_list(get_field(d, "caused_by", path, []), f"{path}.caused_by")
                )
            ],
            summary=None
            if raw_summary is None
            else Summary.from_dict(raw_summary, f"{path}.summary"),
            visibility=check_str(get_field(d, "visibility", path, "public"), f"{path}.visibility"),
            text=check_opt_str(get_field(d, "text", path, None), f"{path}.text"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class EventPage:
    """A batch of events handed to a viewer (file dump, API page or stream message)."""

    world_id: str
    events: list[EventRecord] = field(default_factory=list)
    next_after_id: int | None = None
    schema_version: int = EVENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if check_int(self.schema_version, "page.schema_version") != EVENT_SCHEMA_VERSION:
            raise ContractError(
                f"page.schema_version: this reader understands {EVENT_SCHEMA_VERSION}, "
                f"got {self.schema_version}"
            )
        check_str(self.world_id, "page.world_id")
        last_id = -1
        for i, e in enumerate(check_list(self.events, "page.events")):
            if not isinstance(e, EventRecord):
                raise ContractError(f"page.events[{i}]: expected EventRecord")
            if e.id <= last_id:
                raise ContractError(f"page.events[{i}].id: ids must be strictly increasing")
            last_id = e.id
        object.__setattr__(self, "events", list(self.events))
        if self.next_after_id is not None and check_int(
            self.next_after_id, "page.next_after_id"
        ) < max(last_id, 0):
            raise ContractError(
                f"page.next_after_id: {self.next_after_id} is before the last event id {last_id}"
            )

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "schema_version": self.schema_version,
            "world_id": self.world_id,
            "events": [e.to_dict() for e in self.events],
            "next_after_id": self.next_after_id,
        }

    def to_json(self, *, indent: int | None = None) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Any, path: str = "page") -> EventPage:
        d = as_mapping(data, path)
        raw_next = get_field(d, "next_after_id", path, None)
        return cls(
            schema_version=check_int(
                get_field(d, "schema_version", path), f"{path}.schema_version"
            ),
            world_id=check_str(get_field(d, "world_id", path), f"{path}.world_id"),
            events=[
                EventRecord.from_dict(x, f"{path}.events[{i}]")
                for i, x in enumerate(check_list(get_field(d, "events", path), f"{path}.events"))
            ],
            next_after_id=None
            if raw_next is None
            else check_int(raw_next, f"{path}.next_after_id"),
        )

    @classmethod
    def from_json(cls, text: str | bytes) -> EventPage:
        return cls.from_dict(loads(text))
