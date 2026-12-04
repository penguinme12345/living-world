"""The viewer-facing api returns contract objects only, with read-time text."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from livingworld.api import LiveSession, WorldReader
from livingworld.contracts import (
    NO_PROVINCE,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    MapSnapshot,
    Raster,
    RealmView,
    StateSnapshot,
    WorldInfo,
)
from livingworld.engine.persist import SaveError
from tests.worlds import SMALL


@pytest.fixture
def live() -> LiveSession:
    s = LiveSession.create(21, **SMALL)
    yield s  # type: ignore[misc]
    s.close()


def test_return_types(live: LiveSession) -> None:
    assert isinstance(live.info(), WorldInfo)
    assert isinstance(live.map(), MapSnapshot)
    assert isinstance(live.state(), StateSnapshot)
    page = live.step(12)
    assert isinstance(page, EventPage)
    assert all(isinstance(e, EventRecord) for e in page.events)
    assert isinstance(live.events(), EventPage)
    assert all(isinstance(e, EventRecord) for e in live.recent(5))
    assert all(isinstance(r, RealmView) for r in live.state().realms)
    for obj in (live.info(), live.map(), live.state()):
        type(obj).from_json(obj.to_json())  # JSON round trip through the contract


def test_info_and_state_track_the_live_world(live: LiveSession) -> None:
    i0 = live.info()
    assert i0.turn == 0 and i0.date == GameDate(year=1, month=1)
    assert (
        i0.realm_count == SMALL["realm_count"]
        and i0.last_event_id == live.last_event_id() > 1 + i0.realm_count
    )
    page = live.step(13)
    i1 = live.info()
    assert live.turn == i1.turn == 13 and i1.date == GameDate(year=2, month=2)
    assert page.events and page.events[0].id == i0.last_event_id + 1
    assert page.events[-1].id == i1.last_event_id == live.last_event_id()
    st = live.state()
    assert st.turn == 13 and len(st.provinces) == i1.province_count
    assert sum(r.province_count for r in st.realms) == i1.province_count
    for p in st.provinces:
        assert p.owner is not None and 0 <= p.owner < i1.realm_count
    until = live.run_until(year=4)
    assert live.turn == 36 and all(e.turn < 36 for e in until.events)


def test_every_event_has_text_and_names(live: LiveSession) -> None:
    live.step(24)
    page = live.events(0, 5000)
    assert page.events and all(e.text for e in page.events)
    founded = live.events(0, 50, types=["realm.founded"]).events
    names = {r.name for r in live.state().realms}
    for e in founded:
        assert any(n in e.text for n in names), e.text  # type: ignore[operator]
        assert "{" not in e.text  # type: ignore[operator]
    one = live.event(founded[0].id)
    assert one is not None and one.text == founded[0].text
    assert live.event(10**6) is None


def test_causes_effects_and_filters(live: LiveSession) -> None:
    live.step(12 * 10)
    changes = live.events(0, 5000, types=["province.development_changed"]).events
    caused = [e for e in changes if e.caused_by]
    assert caused
    e = caused[0]
    (harvest,) = live.causes(e.id)
    assert harvest.type == "province.harvest" and harvest.text
    assert e.id in [x.id for x in live.effects(harvest.id)]
    place = e.place
    assert place is not None
    at = live.events(0, 5000, place=place).events
    assert at and all(x.place == place for x in at)
    assert all(x.place == place for x in live.recent(5, place=place))
    assert live.events(0, 5000, type_prefix="calendar.").events
    owner = next(a for a in harvest.actors if a.kind == "realm")
    by_actor = live.events(0, 5000, actor=EntityRef(kind="realm", id=owner.id)).events
    assert harvest.id in [x.id for x in by_actor]


def test_paging_of_large_steps(live: LiveSession) -> None:
    page = live.step(12 * 400)
    assert len(page.events) == 5000 and page.next_after_id == page.events[-1].id
    rest = live.events(page.next_after_id, 5000)  # type: ignore[arg-type]
    assert rest.events[0].id == page.events[-1].id + 1


def test_map_rasters_round_trip(live: LiveSession) -> None:
    m = live.map()
    assert (m.width, m.height) == (SMALL["width"], SMALL["height"])
    assert m.terrain_legend[0] == "sea"
    assert m.province_ids.dtype == "u16" and m.terrain.dtype == "u8"
    again = MapSnapshot.from_json(m.to_json())
    assert again == m
    ids = m.province_ids.values()
    assert len(ids) == m.width * m.height
    for p in m.provinces:
        sx, sy = int(p.seat.x), int(p.seat.y)
        assert m.province_at(sx, sy) == p.id == m.province_ids.at(sx, sy)
    sea = [i for i, t in enumerate(m.terrain.values()) if m.terrain_legend[t] == "sea"]
    assert sea and all(ids[i] == NO_PROVINCE for i in sea)
    r = Raster.from_values(3, 2, "u16", [0, 1, 2, 65535, 4, 5])
    assert Raster.from_dict(json.loads(json.dumps(r.to_dict()))).values() == [0, 1, 2, 65535, 4, 5]
    assert len({p.id for p in m.provinces}) == len(m.provinces)
    assert all(b.a < b.b for b in m.borders)


def test_save_needs_a_directory(live: LiveSession, tmp_path: Path) -> None:
    with pytest.raises(SaveError):
        live.save()
    live.step(5)
    info = live.save_as(tmp_path / "copy")
    assert info.turn == 5
    with WorldReader.open(tmp_path / "copy") as r:
        assert r.info().turn == 5 and r.info().map_hash == info.map_hash


def test_reader_reads_while_a_session_runs(tmp_path: Path) -> None:
    d = tmp_path / "w"
    with LiveSession.create(22, d, **SMALL) as s, WorldReader.open(d) as r:
        assert r.info().turn == 0
        s.step(12)
        # events are live, map/state are from the last save
        assert r.last_event_id() == s.last_event_id()
        assert r.info().turn == 0 and r.info().last_event_id == s.last_event_id()
        assert r.events(0, 5000).events[-1].text
        info = s.save()
        assert r.info().turn == 12 == info.turn
        assert r.state() == s.state()
        assert r.map() == s.map()
        s.step(30)
        s.save()
        assert r.state().turn == 42 and r.state() == s.state()


def test_open_continues_a_saved_world(tmp_path: Path) -> None:
    d = tmp_path / "w"
    with LiveSession.create(23, d, **SMALL) as s:
        s.step(20)
        s.save()
        expected = s.state()
        s.step(7)  # unsaved: rewound on open
    with LiveSession.open(d) as s:
        assert s.turn == 20 and s.state() == expected


def test_advance_runs_without_reading(live: LiveSession) -> None:
    last = live.advance(24)
    assert live.turn == 24 and last == live.last_event_id() == live.info().last_event_id
    assert live.advance(0) == last
