"""Run-control status contract (schema_version 1): what a viewer shows about a running world.

Produced by the debug viewer's server (``livingworld.viewers.debug``), which drives a
``livingworld.api.LiveSession`` in its own thread. The engine and api never see wall-clock time;
``actual_tps`` is measured by the viewer side. Readers ignore unknown keys; ``state`` is an open
string (show unknown values as-is).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from livingworld.contracts._json import (
    ContractError,
    JSONValue,
    as_mapping,
    check_int,
    check_opt_number,
    check_opt_str,
    check_str,
    dumps,
    ensure_json_safe,
    loads,
)
from livingworld.contracts._json import field as get_field
from livingworld.contracts.events import GameDate

RUN_STATUS_SCHEMA_VERSION: Final = 1

#: Open set: run states written today.
RUN_STATES: Final = ("paused", "running", "fast_forward", "error")


@dataclass(frozen=True, slots=True, kw_only=True)
class RunStatus:
    """Where a live run is and how fast it is going."""

    world_id: str
    seed: int
    turn: int  # completed turns
    date: GameDate  # date of the next turn to run, = GameDate.from_turn(turn, first_year)
    state: str
    target_tps: float | None = None  # requested turns per second; None = as fast as possible
    actual_tps: float | None = None  # measured over the last ~2 s; None when not running
    last_event_id: int | None = None  # None while the log is empty
    ff_remaining: int = 0  # turns left in a fast-forward
    error: str | None = None  # set when state == "error"
    schema_version: int = RUN_STATUS_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if check_int(self.schema_version, "status.schema_version") != RUN_STATUS_SCHEMA_VERSION:
            raise ContractError(
                f"status.schema_version: this reader understands {RUN_STATUS_SCHEMA_VERSION}, "
                f"got {self.schema_version}"
            )
        check_str(self.world_id, "status.world_id")
        check_int(self.seed, "status.seed")
        if check_int(self.turn, "status.turn") < 0:
            raise ContractError("status.turn: must be >= 0")
        if not isinstance(self.date, GameDate):
            raise ContractError("status.date: expected GameDate")
        check_str(self.state, "status.state")
        target = check_opt_number(self.target_tps, "status.target_tps")
        if target is not None and target <= 0:
            raise ContractError("status.target_tps: must be > 0 or None")
        object.__setattr__(self, "target_tps", target)
        object.__setattr__(
            self, "actual_tps", check_opt_number(self.actual_tps, "status.actual_tps")
        )
        if self.last_event_id is not None:
            check_int(self.last_event_id, "status.last_event_id")
        if check_int(self.ff_remaining, "status.ff_remaining") < 0:
            raise ContractError("status.ff_remaining: must be >= 0")
        check_opt_str(self.error, "status.error")

    def to_dict(self) -> dict[str, JSONValue]:
        data: dict[str, JSONValue] = {
            "schema_version": self.schema_version,
            "world_id": self.world_id,
            "seed": self.seed,
            "turn": self.turn,
            "date": self.date.to_dict(),
            "state": self.state,
            "target_tps": self.target_tps,
            "actual_tps": self.actual_tps,
            "last_event_id": self.last_event_id,
            "ff_remaining": self.ff_remaining,
            "error": self.error,
        }
        ensure_json_safe(data)
        return data

    def to_json(self, *, indent: int | None = None) -> str:
        return dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Any, path: str = "status") -> RunStatus:
        d = as_mapping(data, path)
        raw_last = get_field(d, "last_event_id", path, None)
        return cls(
            schema_version=check_int(
                get_field(d, "schema_version", path), f"{path}.schema_version"
            ),
            world_id=check_str(get_field(d, "world_id", path), f"{path}.world_id"),
            seed=check_int(get_field(d, "seed", path), f"{path}.seed"),
            turn=check_int(get_field(d, "turn", path), f"{path}.turn"),
            date=GameDate.from_dict(get_field(d, "date", path), f"{path}.date"),
            state=check_str(get_field(d, "state", path), f"{path}.state"),
            target_tps=check_opt_number(
                get_field(d, "target_tps", path, None), f"{path}.target_tps"
            ),
            actual_tps=check_opt_number(
                get_field(d, "actual_tps", path, None), f"{path}.actual_tps"
            ),
            last_event_id=None
            if raw_last is None
            else check_int(raw_last, f"{path}.last_event_id"),
            ff_remaining=check_int(get_field(d, "ff_remaining", path, 0), f"{path}.ff_remaining"),
            error=check_opt_str(get_field(d, "error", path, None), f"{path}.error"),
        )

    @classmethod
    def from_json(cls, text: str | bytes) -> RunStatus:
        return cls.from_dict(loads(text))
