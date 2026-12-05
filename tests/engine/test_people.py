"""Step 2: people, houses, titles, succession and species on small worlds."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from livingworld.api import LiveSession, WorldReader
from livingworld.contracts import EntityRef
from livingworld.engine import Simulation, hash_chain, rebuild_from_log
from livingworld.engine.knowledge import Belief, Fact, Knowledge
from livingworld.engine.people import invariants
from livingworld.engine.people.species import can_interbreed, species_table
from livingworld.engine.persist import load_world
from livingworld.minds import scripted
from tests.worlds import small_config

MIXED = {"human": 0.5, "elder": 0.25, "hillfolk": 0.25}


def _events(sim: Simulation) -> list:
    return list(sim.store.iter_all())


# ---- invariants ------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_invariants_hold_every_turn(seed: int) -> None:
    with Simulation.create(small_config(seed), commit_every=12) as sim:
        for _ in range(12 * 60):
            sim.step(1)
            bad = invariants.problems(sim.world)
            assert not bad, f"turn {sim.turn}: {bad[:3]}"


def test_world_has_people_and_titles() -> None:
    with Simulation.create(small_config(4)) as sim:
        ps = sim.world.people
        assert ps.characters and ps.houses and ps.titles
        assert len(ps.titles) > len(sim.world.provinces)
        assert {t.tier for t in ps.titles} == {0, 1, 2}
        assert all(t.holder is not None for t in ps.titles)


# ---- replay, save/load, hash chain -------------------------------------------------------------


def test_replay_reproduces_people_state() -> None:
    cfg = small_config(5)
    with Simulation.create(cfg, commit_every=12) as sim:
        sim.step(12 * 80)
        sim.flush()
        rebuilt = rebuild_from_log(cfg, sim.store, sim.turn)
        assert rebuilt.state_hash() == sim.state_hash()
        assert rebuilt.people.living == sim.world.people.living
        assert invariants.problems(rebuilt) == []


def test_save_continue_equals_straight_run(tmp_path: Path) -> None:
    cfg = small_config(6)
    with Simulation.create(cfg, tmp_path / "a") as sim:
        sim.step(12 * 30 + 5)
        sim.save()
    with Simulation.open(tmp_path / "a") as sim:
        assert sim.state_hash() == load_world(tmp_path / "a").state_hash()
        sim.step(12 * 30)
        resumed = sim.state_hash()
    with Simulation.create(cfg) as straight:
        straight.step(12 * 60 + 5)
        assert straight.state_hash() == resumed


def test_people_hash_chain_is_deterministic() -> None:
    a = hash_chain(small_config(7), 12 * 25)
    b = hash_chain(small_config(7), 12 * 25)
    assert a == b and len(set(a.state_hashes)) > 100


def test_mixed_species_world_is_deterministic() -> None:
    cfg = small_config(8, species_mix=MIXED)
    assert hash_chain(cfg, 12 * 20) == hash_chain(cfg, 12 * 20)


# ---- species ---------------------------------------------------------------------------------


def test_species_table_and_interbreeding_groups() -> None:
    table = species_table()
    assert {"human", "elder", "hillfolk"} <= set(table)
    assert can_interbreed("human", "elder") and can_interbreed("elder", "human")
    assert not can_interbreed("human", "hillfolk") and not can_interbreed("hillfolk", "elder")
    assert table["elder"].lifespan > table["human"].lifespan


def test_default_world_is_humans_only() -> None:
    with Simulation.create(small_config(9, peoples=False)) as sim:
        sim.step(12 * 30)
        assert {c.species for c in sim.world.people.characters} == {"human"}


def test_mixed_species_world_obeys_interbreeding_rules() -> None:
    with Simulation.create(small_config(10, species_mix=MIXED), commit_every=12) as sim:
        sim.step(12 * 120)
        chars = sim.world.people.characters
        species = Counter(c.species for c in chars)
        assert set(species) >= {"human", "elder", "hillfolk"}, species
        for c in chars:
            if c.spouse is not None:
                assert can_interbreed(c.species, chars[c.spouse].species), (c.id, c.spouse)
            for s in c.former_spouses:
                assert can_interbreed(c.species, chars[s].species)
            if c.mother is not None and c.father is not None:
                assert c.species in {chars[c.mother].species, chars[c.father].species}
                assert can_interbreed(chars[c.mother].species, chars[c.father].species)
        assert invariants.problems(sim.world) == []


def test_elders_live_longer_than_humans() -> None:
    with Simulation.create(small_config(11, species_mix=MIXED), commit_every=12) as sim:
        sim.step(12 * 150)
        t = sim.turn
        by: dict[str, list[int]] = {}
        for c in sim.world.people.characters:
            if c.death_turn is None and not c.in_court:
                continue  # left court: no longer simulated
            end = c.death_turn if c.death_turn is not None else t
            by.setdefault(c.species, []).append((end - c.birth_turn) // 12)
        human_max, elder_max = max(by["human"]), max(by["elder"])
        assert human_max < 95 < elder_max, (human_max, elder_max)
        old_deaths = [
            (c.death_turn - c.birth_turn) // 12
            for c in sim.world.people.characters
            if c.death_cause == "old_age" and c.species == "human"
        ]
        assert old_deaths and sum(old_deaths) / len(old_deaths) < 80


# ---- the Knowledge accessor --------------------------------------------------------------------


class LyingKnowledge(Knowledge):
    """Believes whatever the table says, ignoring any real world."""

    def __init__(self, table: dict[tuple[str, int | None, object], object]) -> None:
        self.table = table

    def believes(self, fact: Fact) -> Belief | None:
        key = (fact.kind, fact.subject, fact.arg)
        return Belief(self.table[key], 0.5, "rumour") if key in self.table else None


def _liar(**over: object) -> LyingKnowledge:
    t: dict[tuple[str, int | None, object], object] = {}
    for c in (1, 2):
        t.update({
            ("alive", c, None): True, ("age", c, None): 24, ("maturity", c, None): 16,
            ("can_wed", c, 3 - c): True, ("close_kin", c, 3 - c): False,
            ("traits", c, None): (), ("rank", c, None): 1, ("culture", c, None): "x",
        })  # fmt: skip
    t.update({(k, 1, None): v for k, v in over.items()})
    return LyingKnowledge(t)


def test_matchmaker_follows_beliefs_not_truth() -> None:
    k = _liar()
    assert scripted.marriage_score(k, 1, 2) is not None
    assert scripted.choose_spouse(k, 1, [2]) == 2
    # the same mind, told a different story, decides differently, with no world involved
    k.table[("close_kin", 1, 2)] = True
    assert scripted.marriage_score(k, 1, 2) is None
    assert scripted.choose_spouse(k, 1, [2]) is None
    k.table[("close_kin", 1, 2)] = False
    k.table[("alive", 2, None)] = False
    assert scripted.choose_spouse(k, 1, [2]) is None


def test_truth_knowledge_agrees_with_the_world() -> None:
    with Simulation.create(small_config(12)) as sim:
        sim.step(12 * 10)
        from livingworld.engine.events import TurnContext

        ctx = TurnContext(sim.world, sim.turn, "test", sim._sink)
        k = ctx.knowledge(0)
        for c in sim.world.people.characters[:40]:
            assert k.alive(c.id) == c.living
            assert k.sex(c.id) == c.sex and k.species(c.id) == c.species
            assert k.spouse(c.id) == c.spouse and k.house(c.id) == c.house


# ---- edge cases (events over many seeds) -------------------------------------------------------


def _log(seed: int, years: int, **cfg: object) -> tuple[list, Simulation]:
    cfg.setdefault("peoples", False)  # Step 2 expectations are about a humans-only world
    sim = Simulation.create(small_config(seed, **cfg), commit_every=12)
    sim.step(12 * years)
    sim.flush()
    return _events(sim), sim


@pytest.fixture(scope="module")
def big_log() -> list:
    events: list = []
    for seed in (21, 22, 23, 24):
        ev, sim = _log(seed, 200)
        assert invariants.problems(sim.world) == []
        sim.close()
        events.extend(ev)
    return events


def test_every_succession_path_occurs(big_log: list) -> None:
    reasons = Counter(e.details["reason"] for e in big_log if e.type == "title.passed")
    assert reasons["inheritance"] > 20
    assert reasons["genesis"] > 0
    assert reasons["partition"] + reasons["escheat"] + reasons["grant"] > 0
    types = Counter(e.type for e in big_log)
    assert types["regency.began"] > 0 and types["regency.ended"] > 0
    assert types["house.extinct"] > 0 and types["house.founded"] > 0
    assert types["claim.gained"] > 0


def test_regency_ward_is_a_minor_and_ended_properly(big_log: list) -> None:
    began = {e.details["ward"] for e in big_log if e.type == "regency.began"}
    ended = {e.details["ward"] for e in big_log if e.type == "regency.ended"}
    assert ended <= began
    reasons = {e.details["reason"] for e in big_log if e.type == "regency.ended"}
    assert reasons <= {"came_of_age", "ward_died", "regent_died"}


def test_title_passes_are_a_consistent_chain_of_living_people() -> None:
    for seed in (21, 22):
        ev, sim = _log(seed, 150)
        sim.close()
        known: set[int] = set()
        dead: set[int] = set()
        holder: dict[int, int | None] = {}
        for e in ev:
            if e.type in ("character.appeared", "character.born"):
                known.add(e.details["character"])
            elif e.type == "character.died":
                dead.add(e.details["character"])
            elif e.type == "title.passed":
                t, to = e.details["title"], e.details["to"]
                assert to in known and to not in dead, e.id
                assert e.details["from"] == holder.get(t), e.id
                holder[t] = to


def test_extinct_house_has_no_living_members() -> None:
    ev, sim = _log(25, 200)
    with sim:
        ps = sim.world.people
        extinct = {e.details["house"] for e in ev if e.type == "house.extinct"}
        assert extinct
        for hid in extinct:
            assert ps.houses[hid].members == [] and ps.houses[hid].extinct_turn is not None
        for h in ps.houses:
            if h.extinct_turn is None:
                assert h.members, f"house {h.id} has no members but is not extinct"


def test_crown_with_no_heir_is_never_left_empty() -> None:
    # a tiny starting population forces dynasties to fail often
    ev, sim = _log(26, 250, realm_count=6)
    with sim:
        assert invariants.problems(sim.world) == []
        assert Counter(e.type for e in ev)["house.extinct"] > 0


def test_partition_law_splits_holds_and_eldest_keeps_them_together() -> None:
    ev, sim = _log(27, 200, culture_laws=["partition", "partition", "partition"])
    with sim:
        assert any(e.type == "title.passed" and e.details["reason"] == "partition" for e in ev)
        assert invariants.problems(sim.world) == []
    ev, sim = _log(27, 200, culture_laws=["eldest", "eldest", "eldest"])
    with sim:
        assert not any(e.type == "title.passed" and e.details["reason"] == "partition" for e in ev)


# ---- rendering and chronicle ---------------------------------------------------------------------


def test_every_new_event_type_renders_cleanly() -> None:
    with LiveSession.create(31, **{"width": 96, "height": 64, "province_target": 40,
                                   "min_province_cells": 20, "realm_count": 4}) as s:  # fmt: skip
        seen: Counter[str] = Counter()
        bad: list[str] = []
        after = 0
        s.step(12 * 50)
        while True:
            page = s.events(after, 1000)
            for e in page.events:
                seen[e.type] += 1
                if "?" in e.text or re.search(
                    r"\b(character|house|title|realm|province) #\d+", e.text
                ):
                    bad.append(f"{e.type}: {e.text}")
            if page.next_after_id is None:
                break
            after = page.next_after_id
        assert not bad, bad[:5]
        for t in ("character.born", "character.died", "character.married", "title.passed",
                  "house.founded", "character.fell_ill"):  # fmt: skip
            assert seen[t] > 0, t


def test_chronicle_lines_link_to_real_events(tmp_path: Path) -> None:
    with Simulation.create(small_config(32), tmp_path / "w") as sim:
        sim.step(12 * 80)
        sim.save()
    with WorldReader.open(tmp_path / "w") as r:
        house = max(
            range(len(r._world.people.houses)),
            key=lambda h: len(r.chronicle(h).lines),
        )
        page = r.chronicle(house)
        assert page is not None and len(page.lines) > 5
        ids = [ln.event_id for ln in page.lines]
        assert ids == sorted(ids)
        ref = EntityRef(kind="house", id=house)
        actual = {e.id: e for e in r.events(0, 100000, actor=ref).events}
        for ln in page.lines:
            ev = actual[ln.event_id]
            assert ev.type not in ("opinion.formed", "title.liege_changed")
            assert not ev.type.startswith("calendar.") and ev.type != "crowd.year_tallied"
            assert ln.text == ev.text


# ---- house churn and demography ----------------------------------------------------------------


def test_offshoots_are_whole_lines_and_extinction_is_slow() -> None:
    ev, sim = _log(41, 200)
    with sim:
        founded = [e for e in ev if e.type == "house.founded" and e.details["origin"] == "offshoot"]
        assert founded
        assert all(len(e.details["members"]) >= 2 and e.caused_by for e in founded)
        raised = [e for e in ev if e.type == "house.raised"]
        assert len(raised) <= len(founded)
        per_century = len(founded) / 2
        assert per_century < 45, per_century
        for e in raised:
            if sim.world.people.titles[e.details["title"]].tier < 2:
                assert e.details["granter"] is not None


def test_marriage_age_and_causes_of_death() -> None:
    ev, sim = _log(42, 150)
    with sim:
        ps = sim.world.people
        ages = []
        first: set[int] = set()
        for e in ev:
            if e.type == "character.married":
                for k in ("character", "spouse"):
                    c = ps.characters[e.details[k]]
                    if c.id not in first and c.origin != "genesis":
                        first.add(c.id)
                        ages.append(c.age(e.turn))
        ages.sort()
        assert 18 <= ages[len(ages) // 2] <= 25
        causes = Counter(c.death_cause for c in ps.characters if c.death_cause)
        assert causes["mishap"] / sum(causes.values()) < 0.08
        assert not any(
            c.death_cause == "mishap" and c.age(c.death_turn) < 15 for c in ps.characters
        )
