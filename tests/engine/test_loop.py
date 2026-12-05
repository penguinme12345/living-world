"""Turn loop, system order, genesis and the emit() rules."""

from __future__ import annotations

import pytest

from livingworld.contracts import EntityRef, GameDate
from livingworld.engine import Simulation
from livingworld.engine.events import EventSink, TurnContext
from livingworld.engine.reducers import ReducerError
from livingworld.engine.systems import ORDER
from tests.worlds import small_config


def test_system_order_is_fixed() -> None:
    assert [s.NAME for s in ORDER] == [
        "calendar",
        "harvest",
        "development",
        "crowd",
        "economy",
        "war",
        "military",
        "intrigue",
        "health",
        "family",
        "succession",
        "court",
        "diplomacy",
        "instability",
        "wildlife",
        "essence",
    ]


def test_genesis_founds_ruler_less_crowns() -> None:
    cfg = small_config(2)
    with Simulation.create(cfg) as sim:
        assert sim.turn == 0
        events = list(sim.store.iter_all())
        assert events[0].type == "world.created" and events[0].id == 1
        founded = [e for e in events if e.type == "realm.founded"]
        assert len(founded) == cfg.realm_count == len(sim.world.realms)
        assert all(e.turn == 0 and e.caused_by == [1] for e in founded)
        assert all(e.date == GameDate(year=1, month=1) for e in events)
        owners = [p.owner for p in sim.world.provinces]
        assert None not in owners, "every province starts inside a crown"
        for r in sim.world.realms:
            assert r.tier == "crown" and r.name.startswith("Crown of ")
            assert sim.world.provinces[r.capital].owner == r.id
            assert r.founded_turn == 0


def test_turn_semantics_and_months() -> None:
    with Simulation.create(small_config(3)) as sim:
        first = sim.step(1)
        assert (first.first_turn, first.last_turn, first.turns) == (0, 0, 1)
        assert sim.turn == 1 and sim.date == GameDate(year=1, month=2)
        sim.run_until(year=4)
        assert sim.turn == 36 and sim.date == GameDate(year=4, month=1)
        sim.flush()
        events = [e for e in sim.store.iter_all() if e.turn > 0 or e.system != "genesis"]
        for e in events:
            assert e.date == GameDate.from_turn(e.turn, first_year=1)
        years = [e for e in events if e.type == "calendar.year_began"]
        assert [e.turn for e in years] == [0, 12, 24]
        seasons = [e.date.month for e in events if e.type == "calendar.season_began"]
        assert set(seasons) == {3, 6, 9, 12} and len(seasons) == 12
        assert {e.date.month for e in events if e.type == "province.harvest"} <= {9}
        ids = [e.id for e in sim.store.iter_all()]
        assert ids == list(range(1, len(ids) + 1)), "ids are contiguous from 1"


def test_development_events_cite_their_harvest() -> None:
    with Simulation.create(small_config(4)) as sim:
        sim.step(12 * 20)
        sim.flush()
        by_id = {e.id: e for e in sim.store.iter_all()}
        changes = [e for e in by_id.values() if e.type == "province.development_changed"]
        assert changes
        for e in changes:
            assert e.details["to"] - e.details["from"] in (-1, 1)
            if e.details["reason"] != "drift":
                (cause,) = e.caused_by
                assert by_id[cause].type in ("province.harvest", "building.completed")
                assert by_id[cause].place == e.place
        for p in sim.world.provinces:
            assert 1 <= p.development <= 10


def test_run_until_variants() -> None:
    with Simulation.create(small_config(5)) as sim:
        sim.run_until(turn=5)
        assert sim.turn == 5
        sim.run_until(max_turns=3)
        assert sim.turn == 8
        sim.run_until(stop=lambda r: sim.date.month == 1)
        assert sim.turn == 12
        with pytest.raises(ValueError):
            sim.run_until()


def test_emit_rejects_unknown_type_and_foreign_system() -> None:
    with Simulation.create(small_config(6)) as sim:
        ctx = TurnContext(sim.world, sim.turn, "harvest", EventSink())
        with pytest.raises(KeyError):
            ctx.emit("dragon.arrived")
        with pytest.raises(PermissionError):
            ctx.emit("calendar.year_began", details={"year": 1})
        before = sim.world.next_event_id
        ctx_dev = TurnContext(sim.world, sim.turn, "development", EventSink())
        with pytest.raises(ReducerError):
            ctx_dev.emit(
                "province.development_changed",
                place=EntityRef(kind="province", id=0),
                details={"from": 99, "to": 100, "reason": "drift"},
            )
        assert sim.world.next_event_id == before, "a failed reducer consumes no id"


def test_engine_never_writes_text() -> None:
    with Simulation.create(small_config(7)) as sim:
        sim.step(24)
        sim.flush()
        assert all(e.text is None for e in sim.store.iter_all())


def test_failing_reducer_leaves_no_partial_state() -> None:
    with Simulation.create(small_config(8)) as sim:
        before = (sim.state_hash(), sim.world.next_event_id, len(sim.world.realms))
        ctx = TurnContext(sim.world, sim.turn, "genesis", EventSink())
        n = len(sim.world.realms)
        bad_details = [
            {"realm": n, "name": "X", "tier": "crown", "capital": 0, "provinces": [0, 1, 99999]},
            {"realm": n, "name": "X", "tier": "crown", "capital": 0, "provinces": [1, 2]},
            {"realm": n, "name": "X", "tier": "crown", "capital": 0, "provinces": [0, 0]},
            {"realm": n, "name": "X", "tier": "crown", "capital": 0},
            {"realm": n + 1, "name": "X", "tier": "crown", "capital": 0, "provinces": [0]},
        ]
        for details in bad_details:
            with pytest.raises(ReducerError):
                ctx.emit("realm.founded", details=details)
        assert (sim.state_hash(), sim.world.next_event_id, len(sim.world.realms)) == before
        dev = TurnContext(sim.world, sim.turn, "development", EventSink())
        p0 = sim.world.provinces[0].development
        for details in ({"from": p0, "to": 11, "reason": "drift"}, {"from": p0, "reason": "x"}):
            with pytest.raises(ReducerError):
                dev.emit(
                    "province.development_changed",
                    place=EntityRef(kind="province", id=0),
                    details=details,
                )
        assert sim.state_hash() == before[0]


def test_static_data_is_frozen_and_unchanged_after_many_turns() -> None:
    from livingworld.engine.state import compute_map_hash

    with Simulation.create(small_config(9)) as sim:
        w = sim.world
        static_before = w.static_dict()
        p = w.provinces[0]
        for attr, value in (("fertility", 1.0), ("terrain", "sea"), ("neighbours", ())):
            with pytest.raises(AttributeError):
                setattr(p, attr, value)
        with pytest.raises(AttributeError):
            p.static.name = "Other"  # type: ignore[misc]
        with pytest.raises(ValueError):
            w.grid.fertility[0, 0] = 1.0
        sim.step(12 * 50)
        assert w.static_dict() == static_before
        assert compute_map_hash(w.grid, w.static_dict()) == w.map_hash


def test_hash_chain_pages_through_large_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    from livingworld.engine import hash_chain
    from livingworld.eventlog import store

    cfg = small_config(10)
    normal = hash_chain(cfg, 24)
    monkeypatch.setattr(store, "MAX_PAGE", 2)  # every turn now spans several pages
    assert hash_chain(cfg, 24) == normal


def test_seed_is_capped_at_max_safe_int() -> None:
    from livingworld.engine import WorldConfig

    assert WorldConfig(seed=2**53 - 1).seed == 2**53 - 1
    with pytest.raises(ValueError):
        WorldConfig(seed=2**53)
