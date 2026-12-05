"""Step 4a: species roster, genesis placement, wild monsters, tribes and the essence field."""

from __future__ import annotations

from collections import Counter

import pytest

from livingworld.engine import Simulation, WorldConfig
from livingworld.engine.loop import rebuild_from_log
from livingworld.engine.people.species import can_interbreed, species_table
from livingworld.engine.spirit import spirit_field
from tests.worlds import small_config

CIVILISED = {"human", "elder", "hillfolk"}


def test_species_roster() -> None:
    table = species_table()
    kinds = Counter(sp.kind for sp in table.values())
    assert kinds == {"civilised": 3, "beast": 2, "monster": 6}
    for sid, sp in table.items():
        if sp.kind == "monster":
            assert sp.wild > 0 and sp.promote_at > 0, sid
            assert not can_interbreed(sid, "human"), sid
        else:
            assert sp.wild == 0 and sp.promote_at == 0 and sp.realm_weight > 0, sid


def test_spirit_field_is_deterministic_and_bounded() -> None:
    a = Simulation.create(small_config(3)).world
    b = Simulation.create(small_config(3)).world
    fa, fb = spirit_field(a), spirit_field(b)
    assert fa == fb and len(fa) == len(a.provinces)
    assert all(0.0 <= v <= 1.0 for v in fa)
    assert max(fa) - min(fa) > 0.2  # a real field, not a constant
    assert spirit_field(Simulation.create(small_config(4)).world) != fa


def test_genesis_places_peoples_and_seeds_the_wild() -> None:
    world = Simulation.create(WorldConfig(seed=3)).world
    ps = world.people
    species = Counter(c.species for c in ps.characters)
    assert species["human"] == max(species.values())  # humans stay the plurality
    assert species["human"] < 0.8 * sum(species.values())  # but not the whole map
    assert len({s for s in species if species_table()[s].kind != "monster"}) >= 4
    assert any(species_table()[s].kind == "monster" for s in species)  # genesis tribes
    assert sum(sum(p.wild.values()) for p in world.provinces) > 1000
    assert any("wyrm" in p.wild for p in world.provinces)


def test_peoples_off_or_custom_mix_keeps_the_old_genesis() -> None:
    off = Simulation.create(small_config(2, peoples=False)).world
    assert {c.species for c in off.people.characters} == {"human"}
    assert not any(p.wild for p in off.provinces)
    mixed = Simulation.create(small_config(2, species_mix={"human": 1.0, "elder": 1.0})).world
    assert {c.species for c in mixed.people.characters} <= {"human", "elder"}


@pytest.fixture(scope="module")
def aged() -> Simulation:
    sim = Simulation.create(WorldConfig(seed=5), commit_every=12)
    sim.step(12 * 100)
    sim.flush()
    return sim


def test_tribes_rise_through_the_event_chain(aged: Simulation) -> None:
    store = aged.store
    counts = store.counts_by_type()
    assert counts.get("monster.promoted", 0) >= 1
    assert counts["tribe.settled"] >= counts["monster.promoted"]
    promoted = next(r for r in store.iter_all() if r.type == "monster.promoted")
    kinds = {e.type: e for e in store.effects(promoted.id)}
    assert {"house.raised", "tribe.settled"} <= set(kinds)
    appeared = next(
        e for e in store.effects(kinds["house.raised"].id) if e.type == "character.appeared"
    )
    assert appeared.details["origin"] == "wild"
    assert appeared.details["species"] == promoted.details["species"]
    settled = kinds["tribe.settled"]
    passed = [e for e in store.effects(settled.id) if e.type == "title.passed"]
    assert passed and passed[0].details["reason"] == "tribe"
    assert passed[0].details["to"] == promoted.details["chief"]
    after = {e.type: e for e in store.effects(passed[0].id)}
    assert after["claim.gained"].details["reason"] == "tribe_seized"
    assert after["opinion.formed"].details["reason"] == "dispossessed"
    assert after["claim.gained"].details["claimant"] == settled.details["displaced"]


def test_wild_counts_never_negative_and_culls_are_batched(aged: Simulation) -> None:
    assert all(n > 0 for p in aged.world.provinces for n in p.wild.values())
    seen: set[tuple[int, int]] = set()
    for r in aged.store.iter_all():
        if r.type == "monster.culled":
            key = (r.details["province"], r.turn // 12)
            assert key not in seen  # at most one per province per year
            seen.add(key)


def test_essence_held_never_exceeds_capacity(aged: Simulation) -> None:
    for c in aged.world.people.characters:
        assert 0.0 <= c.essence_now <= c.essence + 1e-9
    assert any(c.essence_now > 0 for c in aged.world.people.characters)


def test_replay_and_save_continue_match(aged: Simulation, tmp_path) -> None:  # type: ignore[no-untyped-def]
    rebuilt = rebuild_from_log(aged.world.config, aged.store, aged.turn)
    assert rebuilt.state_hash() == aged.state_hash()
    assert [p.wild for p in rebuilt.provinces] == [p.wild for p in aged.world.provinces]
    d = tmp_path / "w"
    straight = Simulation.create(small_config(6))
    straight.step(12 * 40 + 24)
    with Simulation.create(small_config(6), d) as sim:
        sim.step(12 * 40)
        sim.save()
    with Simulation.open(d) as again:
        again.step(24)
        assert again.state_hash() == straight.state_hash()
