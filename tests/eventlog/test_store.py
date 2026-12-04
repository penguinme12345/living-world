from __future__ import annotations

from pathlib import Path

import pytest

from livingworld.contracts import ActorRef, EntityRef, EventRecord, GameDate, Summary
from livingworld.eventlog import EventStore, EventStoreError

META = {"world_id": "seed-1-test", "first_year": "1"}


def rec(
    i: int, *, type_: str = "province.harvest", place: int | None = 3, **kw: object
) -> EventRecord:
    turn = int(kw.pop("turn", i))  # type: ignore[call-overload]
    return EventRecord(
        id=i,
        turn=turn,
        date=GameDate.from_turn(turn, first_year=1),
        type=type_,
        system=type_.split(".")[0],
        actors=kw.pop("actors", [ActorRef(kind="realm", id=1, role="owner")]),  # type: ignore[arg-type]
        place=None if place is None else EntityRef(kind="province", id=place),
        details=kw.pop("details", {"quality": "poor", "n": [1, 2]}),  # type: ignore[arg-type]
        caused_by=kw.pop("caused_by", []),  # type: ignore[arg-type]
        summary=Summary(key=type_, params={"quality": "poor"}),
    )


def filled(path: Path | None = None, n: int = 10) -> EventStore:
    s = EventStore.create(path, META)
    s.append([rec(i, place=i % 3, caused_by=[i - 1] if i > 1 else []) for i in range(1, n + 1)])
    return s


def test_round_trip_is_exact() -> None:
    s = filled()
    original = rec(11, actors=[ActorRef(kind="realm", id=2, role="owner"),
                               ActorRef(kind="province", id=9, role="subject")],
                   caused_by=[3, 7], details={"a": {"b": [1, 2.5, None]}})  # fmt: skip
    s.append([original])
    assert s.get(11) == original
    assert s.get(99) is None
    assert [r.id for r in s.iter_all(batch=3)] == list(range(1, 12))
    assert s.count() == 11 and s.last_id() == 11


def test_ids_must_be_contiguous() -> None:
    s = filled(n=3)
    with pytest.raises(EventStoreError):
        s.append([rec(5)])
    with pytest.raises(EventStoreError):
        s.append([rec(4), rec(6)])
    assert s.last_id() == 3, "a rejected batch writes nothing"


def test_text_is_never_stored() -> None:
    s = filled(n=1)
    with pytest.raises(EventStoreError):
        s.append([rec(2).with_text("rendered")])
    assert s.last_id() == 1
    assert s.get(1).text is None  # type: ignore[union-attr]


def test_meta_required() -> None:
    with pytest.raises(EventStoreError):
        EventStore.create(None, {"world_id": "x"})


def test_paging_and_filters() -> None:
    s = filled(n=25)
    p1 = s.page(0, 10)
    assert [r.id for r in p1.events] == list(range(1, 11)) and p1.next_after_id == 10
    p3 = s.page(20, 10)
    assert [r.id for r in p3.events] == list(range(21, 26)) and p3.next_after_id is None
    exact = s.page(15, 10)
    assert exact.next_after_id is None, "no next page when exactly the rest fits"
    at0 = s.page(0, 100, place=EntityRef(kind="province", id=0))
    assert all(r.place == EntityRef(kind="province", id=0) for r in at0.events)
    assert s.page(0, 100, types=["calendar.year_began"]).events == []
    assert len(s.page(0, 100, type_prefix="province.").events) == 25
    assert len(s.page(0, 100, actor=EntityRef(kind="realm", id=1)).events) == 25
    assert s.page(0, 100, actor=EntityRef(kind="realm", id=2)).events == []
    assert s.page(0, 10**9).events[-1].id == 25, "limit is capped, not rejected"


def test_latest_causes_effects_counts() -> None:
    s = filled(n=12)
    assert [r.id for r in s.latest(3)] == [12, 11, 10]
    assert [r.id for r in s.latest(2, place=EntityRef(kind="province", id=1))] == [10, 7]
    assert [r.id for r in s.causes(5)] == [4]
    assert [r.id for r in s.effects(5)] == [6]
    assert s.causes(999) == []
    assert s.counts_by_type() == {"province.harvest": 12}


def test_truncate_and_digest(tmp_path: Path) -> None:
    s = filled(tmp_path / "e.sqlite", n=12)
    d12 = s.digest()
    assert s.truncate_after(7) == 5
    assert s.last_id() == 7 and s.effects(7) == []
    assert s.digest() != d12
    s.append([rec(i, place=i % 3, caused_by=[i - 1]) for i in range(8, 13)])
    assert s.digest() == d12
    s.close()


def test_readonly_reader_sees_writer(tmp_path: Path) -> None:
    path = tmp_path / "e.sqlite"
    w = filled(path, n=5)
    r = EventStore.open(path, readonly=True)
    assert r.last_id() == 5
    w.append([rec(6, caused_by=[5])])
    assert r.last_id() == 6 and r.get(6) is not None
    with pytest.raises(EventStoreError):
        r.append([rec(7)])
    with pytest.raises(EventStoreError):
        r.truncate_after(1)
    r.close()
    w.close()
    with pytest.raises(EventStoreError):
        EventStore.create(path, META)
    with pytest.raises(EventStoreError):
        EventStore.open(tmp_path / "missing.sqlite")


def test_backup(tmp_path: Path) -> None:
    s = filled(n=9)
    s.backup_to(tmp_path / "copy.sqlite")
    c = EventStore.open(tmp_path / "copy.sqlite", readonly=True)
    assert c.digest() == s.digest() and c.world_id == META["world_id"]
    c.close()


def test_large_id_sets_use_chunked_queries() -> None:
    """More than SQLite's 999-variable limit of events in one page builds correctly."""
    s = EventStore.create(None, META)
    s.append([rec(i, place=None, actors=[], details={}) for i in range(1, 3001)])
    page = s.page(0, 5000, type_prefix="province")
    assert len(page.events) == 3000 and page.next_after_id is None
    # Non-contiguous ids (a filter that skips) go through the IN-chunk path.
    s.append([rec(i, place=i % 2, actors=[], details={}) for i in range(3001, 5001)])
    odd = s.page(3000, 5000, place=EntityRef(kind="province", id=1))
    assert len(odd.events) == 1000 and all(r.id % 2 == 1 for r in odd.events)
