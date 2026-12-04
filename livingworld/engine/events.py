"""Event-type registry and the single ``emit()`` path (K1: nothing changes without an event).

Systems never write world state. They call :meth:`TurnContext.emit`, which builds and validates
an ``EventRecord``, assigns the next id, applies the type's reducer (``engine/reducers.py``) and
buffers the record for the event log.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from livingworld.contracts import (
    ActorRef,
    EntityRef,
    EventRecord,
    GameDate,
    JSONValue,
    Summary,
)
from livingworld.engine.rng import rng_for

if TYPE_CHECKING:
    from livingworld.engine.knowledge import Knowledge
    from livingworld.engine.state import World

Reducer = Callable[["World", EventRecord], None]


@dataclass(frozen=True)
class EventType:
    type: str
    system: str
    reducer: Reducer | None  # None: a record-only event (changes no state)
    bookkeeping: bool = False  # excluded from event_type_max_share
    description: str = ""
    also: tuple[str, ...] = ()  # other systems allowed to emit this type

    @property
    def state_change(self) -> bool:
        return self.reducer is not None


REGISTRY: dict[str, EventType] = {}


def register(event_type: EventType) -> EventType:
    if event_type.type in REGISTRY:
        raise ValueError(f"event type {event_type.type!r} registered twice")
    REGISTRY[event_type.type] = event_type
    return event_type


def bookkeeping_types() -> list[str]:
    return sorted(t for t, spec in REGISTRY.items() if spec.bookkeeping)


class EventSink:
    """Collects the records emitted during a turn (or genesis) until they are flushed."""

    def __init__(self) -> None:
        self.pending: list[EventRecord] = []
        self.by_type: dict[str, list[EventRecord]] = {}

    def add(self, record: EventRecord) -> None:
        self.pending.append(record)
        self.by_type.setdefault(record.type, []).append(record)

    def start_turn(self) -> None:
        self.by_type = {}

    def take(self) -> list[EventRecord]:
        out, self.pending = self.pending, []
        return out


class TurnContext:
    """What a system sees while it runs: read access, its own RNG stream, and emit()."""

    def __init__(self, world: World, turn: int, system: str, sink: EventSink) -> None:
        self.world = world  # read only: mutate through emit() and reducers
        self.turn = turn
        self.system = system
        self.date = GameDate.from_turn(turn, first_year=world.config.first_year)
        self._sink = sink
        self._rng: np.random.Generator | None = None

    @property
    def rng(self) -> np.random.Generator:
        if self._rng is None:
            self._rng = rng_for(self.world.config.seed, self.system, self.turn)
        return self._rng

    def knowledge(self, observer: int | None = None) -> Knowledge:
        """What ``observer`` knows. Step 2: the truth; Step 5 swaps in beliefs."""
        from livingworld.engine.knowledge import TruthKnowledge

        return TruthKnowledge(self.world, self.turn, observer)

    def events_this_turn(self, event_type: str) -> list[EventRecord]:
        return list(self._sink.by_type.get(event_type, []))

    def emit(
        self,
        event_type: str,
        *,
        actors: Sequence[ActorRef] = (),
        place: EntityRef | None = None,
        details: Mapping[str, JSONValue] | None = None,
        caused_by: Sequence[int] = (),
        summary_params: Mapping[str, JSONValue] | None = None,
        visibility: str = "public",
        summary_key: str | None = None,
    ) -> int:
        spec = REGISTRY.get(event_type)
        if spec is None:
            raise KeyError(f"unknown event type {event_type!r}")
        if spec.system != self.system and self.system not in spec.also:
            raise PermissionError(
                f"{event_type!r} belongs to system {spec.system!r}, not {self.system!r}"
            )
        if (
            summary_key is not None
            and summary_key != event_type
            and not summary_key.startswith(event_type + ".")
        ):
            raise ValueError(f"summary key {summary_key!r} must extend {event_type!r}")
        world = self.world
        record = EventRecord(
            id=world.next_event_id,
            turn=self.turn,
            date=self.date,
            type=event_type,
            system=self.system,
            actors=list(actors),
            place=place,
            details=dict(details or {}),
            caused_by=list(caused_by),
            summary=Summary(key=summary_key or event_type, params=dict(summary_params or {})),
            visibility=visibility,
        )
        if spec.reducer is not None:
            spec.reducer(world, record)
        world.next_event_id += 1
        self._sink.add(record)
        return record.id


def apply(world: World, record: EventRecord) -> None:
    """Apply a logged record to ``world`` (used when rebuilding state from the log)."""
    spec = REGISTRY.get(record.type)
    if spec is None:
        raise KeyError(f"unknown event type {record.type!r} in the log")
    if spec.reducer is not None:
        spec.reducer(world, record)
    world.next_event_id = record.id + 1
