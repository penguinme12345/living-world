"""Backend-side tests of the DRAFT event contract (livingworld.contracts.events)."""

from __future__ import annotations

import numpy as np
import pytest

from livingworld.contracts import (
    ActorRef,
    ContractError,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    Summary,
)


def ev(id_: int = 2, **kw) -> EventRecord:  # type: ignore[no-untyped-def]
    base = dict(
        id=id_,
        turn=13,
        date=GameDate.from_turn(13),
        type="character.death",
        system="lifecycle",
        actors=[ActorRef(kind="character", id=7, role="subject")],
        place=EntityRef(kind="province", id=3),
        details={"cause": "fever", "age": 61},
        caused_by=[1],
        summary=Summary(key="character.death.illness", params={"character": 7}),
    )
    base.update(kw)
    return EventRecord(**base)


def test_game_date_from_turn() -> None:
    assert GameDate.from_turn(0) == GameDate(year=1, month=1)
    assert GameDate.from_turn(13) == GameDate(year=2, month=2)
    assert GameDate.from_turn(11, first_year=400) == GameDate(year=400, month=12)
    with pytest.raises(ContractError, match="month"):
        GameDate(year=1, month=13)


def test_defaults_and_round_trip() -> None:
    e = ev()
    assert e.visibility == "public" and e.schema_version == 1 and e.text is None
    page = EventPage(world_id="seed-42", events=[ev(1, caused_by=[]), e], next_after_id=None)
    again = EventPage.from_json(page.to_json())
    assert again == page
    assert again.to_json() == page.to_json()
    assert e.actors[0].ref == EntityRef(kind="character", id=7)


def test_minimal_record_from_dict_uses_defaults() -> None:
    e = EventRecord.from_dict(
        {"schema_version": 1, "id": 1, "turn": 0, "date": {"year": 1, "month": 1},
         "type": "world.created", "system": "worldgen", "new_key": True}
    )  # fmt: skip
    assert e.actors == [] and e.place is None and e.caused_by == [] and e.summary is None
    assert e.visibility == "public"


@pytest.mark.parametrize(
    ("kw", "fragment"),
    [
        ({"caused_by": [2]}, "caused_by"),  # not earlier
        ({"caused_by": [5]}, "caused_by"),
        ({"type": "death"}, "type"),
        ({"type": "Character.Death"}, "type"),
        ({"turn": -1}, "turn"),
        ({"id": 2**53}, "id"),
        ({"details": {"x": np.float32(1.0)}}, "details.x"),
        ({"details": {"tags": {"a"}}}, "details.tags"),
        ({"place": {"kind": "province", "id": 3}}, "place"),
        ({"schema_version": 0}, "schema_version"),
    ],
)
def test_record_rejects(kw: dict, fragment: str) -> None:  # type: ignore[type-arg]
    with pytest.raises(ContractError, match=fragment):
        ev(**kw)


def test_page_requires_increasing_ids() -> None:
    with pytest.raises(ContractError, match="increasing"):
        EventPage(world_id="w", events=[ev(2), ev(2)])


def test_open_strings_are_kept() -> None:
    e = ev(visibility="rumoured", actors=[ActorRef(kind="dragonless_beast", id=1, role="x")])
    assert EventRecord.from_dict(e.to_dict()) == e


def test_record_does_not_change_after_construction() -> None:
    details = {"cause": "fever", "nested": {"days": 3}}
    actors = [ActorRef(kind="character", id=7, role="subject")]
    caused_by = [1]
    params = {"character": 7, "extra": [1, 2]}
    e = ev(details=details, actors=actors, caused_by=caused_by,
           summary=Summary(key="k", params=params))  # fmt: skip
    before = e.to_dict()
    details["cause"] = "poison"
    details["nested"]["days"] = 99
    actors.append(ActorRef(kind="character", id=8, role="witness"))
    caused_by.append(0)
    params["extra"].append(3)
    assert e.to_dict() == before
    # to_dict hands out fresh copies
    out = e.to_dict()
    out["details"]["cause"] = "changed"  # type: ignore[index]
    out["summary"]["params"]["character"] = 0  # type: ignore[index]
    assert e.to_dict() == before


def test_page_next_after_id_must_not_be_before_last_event() -> None:
    events = [ev(1, caused_by=[]), ev(2)]
    assert EventPage(world_id="w", events=events, next_after_id=2).next_after_id == 2
    assert EventPage(world_id="w", events=events, next_after_id=None).next_after_id is None
    with pytest.raises(ContractError, match="next_after_id"):
        EventPage(world_id="w", events=events, next_after_id=1)
    with pytest.raises(ContractError, match="next_after_id"):
        EventPage(world_id="w", events=[], next_after_id=-1)


def test_text_is_optional_read_time_field() -> None:
    e = ev()
    assert e.to_dict()["text"] is None
    with_text = e.with_text("Varreth had a poor harvest.")
    assert with_text.text == "Varreth had a poor harvest." and e.text is None
    assert EventRecord.from_dict(with_text.to_dict()) == with_text
    d = e.to_dict()
    del d["text"]  # older writers omit it
    assert EventRecord.from_dict(d).text is None
    with pytest.raises(ContractError, match="text"):
        ev(text=3)
