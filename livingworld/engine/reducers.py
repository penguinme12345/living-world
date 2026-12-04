"""The only code that changes dynamic world state. One reducer per state-changing event type.

A reducer reads everything it needs from the event record (never from RNG or the clock), so
replaying the log over a freshly generated world reproduces the live state exactly.

Every reducer validates the whole record first and mutates only after every check passed, so a
rejected event (``ReducerError``) leaves no partial state behind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from livingworld.contracts import EventRecord

if TYPE_CHECKING:
    from livingworld.engine.state import World


class ReducerError(RuntimeError):
    pass


def _field(record: EventRecord, key: str, kind: type | tuple[type, ...]) -> Any:
    if key not in record.details:
        raise ReducerError(f"event {record.id} ({record.type}): details.{key} is missing")
    value = record.details[key]
    if not isinstance(value, kind) or (isinstance(value, bool) and kind is int):
        raise ReducerError(f"event {record.id} ({record.type}): details.{key} has a bad type")
    return value


def _province_id(world: World, record: EventRecord, pid: Any) -> int:
    if type(pid) is not int or not 0 <= pid < len(world.provinces):
        raise ReducerError(f"event {record.id} ({record.type}): no province {pid!r}")
    return pid


def realm_founded(world: World, record: EventRecord) -> None:
    from livingworld.engine.state import Realm

    realm_id = _field(record, "realm", int)
    if realm_id != len(world.realms):
        raise ReducerError(f"realm ids must be contiguous; expected {len(world.realms)}")
    name = _field(record, "name", str)
    tier = _field(record, "tier", str)
    capital = _province_id(world, record, _field(record, "capital", int))
    members = [_province_id(world, record, p) for p in _field(record, "provinces", list)]
    if len(set(members)) != len(members) or capital not in members:
        raise ReducerError(f"event {record.id}: provinces must be unique and include the capital")
    # All checks passed: mutate.
    world.realms.append(
        Realm(
            id=realm_id,
            name=name,
            tier=tier,
            capital=capital,
            founded_turn=record.turn,
            founding_event=record.id,
        )
    )
    for pid in members:
        world.provinces[pid].owner = realm_id


def development_changed(world: World, record: EventRecord) -> None:
    if record.place is None or record.place.kind != "province":
        raise ReducerError(f"event {record.id}: development change needs a province place")
    province = world.provinces[_province_id(world, record, record.place.id)]
    before = _field(record, "from", int)
    after = _field(record, "to", int)
    if province.development != before:
        raise ReducerError(
            f"event {record.id}: province {province.id} development is "
            f"{province.development}, event says {before}"
        )
    if not 1 <= after <= 10:
        raise ReducerError(f"event {record.id}: development {after} outside 1..10")
    province.development = after
